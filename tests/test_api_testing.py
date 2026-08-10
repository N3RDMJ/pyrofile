from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from pyrofile_validator import (
    ApiAssertion,
    ApiExtraction,
    ApiRequest,
    ApiScenario,
    ApiTestOptions,
    ApiTestPlan,
    ApiTestStatus,
    ConfigError,
    load_builtin_api_test_plan,
    run_api_tests,
)


@contextmanager
def local_api_server() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/fhir+json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
            if self.path == "/metadata":
                self._send(200, {"resourceType": "CapabilityStatement", "fhirVersion": "4.0.1"})
            elif self.path == "/Patient/p1":
                self._send(
                    200,
                    {"resourceType": "Patient", "id": "p1", "gender": "female"},
                    {"ETag": 'W/"1"'},
                )
            elif self.path == "/Observation/o1":
                self._send(
                    200,
                    {
                        "resourceType": "Observation",
                        "id": "o1",
                        "status": "final",
                        "code": {
                            "coding": [
                                {
                                    "system": "https://terminology.example.test/codes",
                                    "code": "unknown",
                                }
                            ]
                        },
                    },
                )
            elif self.path.startswith("/Patient?identifier="):
                self._send(
                    200,
                    {
                        "resourceType": "Bundle",
                        "type": "searchset",
                        "total": 1,
                        "entry": [{"resource": {"resourceType": "Patient", "id": "p1"}}],
                    },
                )
            else:
                self._send(
                    404,
                    {
                        "resourceType": "OperationOutcome",
                        "issue": [{"severity": "error", "code": "not-found"}],
                    },
                )

        def do_POST(self) -> None:
            requests.append({"method": "POST", "path": self.path, "headers": dict(self.headers)})
            self._send(201, {"resourceType": "Patient", "id": "created"})

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_scenarios_extract_values_and_run_dependencies() -> None:
    plan = ApiTestPlan(
        name="fixture",
        scenarios=(
            ApiScenario(
                id="search",
                request=ApiRequest(path="/Patient", query={"identifier": "{identifier}"}),
                assertions=(ApiAssertion("status", 200), ApiAssertion("resource-type", "Bundle")),
                extracts=(ApiExtraction("patient_id", "entry.resource.id"),),
            ),
            ApiScenario(
                id="read",
                prerequisites=("search",),
                request=ApiRequest(path="/Patient/{patient_id}"),
                assertions=(ApiAssertion("status", 200), ApiAssertion("header", {"matches": "W/"}, name="ETag")),
                validate_response=True,
            ),
        ),
    )
    with local_api_server() as (base_url, requests):
        report = run_api_tests(
            base_url,
            plan,
            options=ApiTestOptions(
                inputs={"identifier": "sys|value"},
                auth=lambda: {"Authorization": "Bearer secret"},
            ),
        )

    assert report.status is ApiTestStatus.PASS
    assert report.passed == 2
    assert report.scenarios[0].extracted == {"patient_id": "p1"}
    assert report.scenarios[1].validation_report is not None
    serialized = json.dumps(report.to_dict())
    assert "secret" not in serialized
    assert "sys%7Cvalue" not in serialized
    assert [item["path"] for item in requests] == ["/Patient?identifier=sys%7Cvalue", "/Patient/p1"]


def test_missing_test_data_skips_and_never_passes() -> None:
    plan = ApiTestPlan(
        name="missing",
        scenarios=(ApiScenario("read", ApiRequest(path="/Patient/{patient_id}")),),
    )
    with local_api_server() as (base_url, requests):
        report = run_api_tests(base_url, plan)

    assert report.scenarios[0].status is ApiTestStatus.SKIP
    assert report.status is ApiTestStatus.SKIP
    assert "patient_id" in str(report.scenarios[0].skip_reason)
    assert report.passed == 0
    assert requests == []


def test_incomplete_response_validation_fails_api_scenario() -> None:
    plan = ApiTestPlan(
        name="incomplete-response",
        scenarios=(
            ApiScenario(
                id="read-observation",
                request=ApiRequest(path="/Observation/o1"),
                validate_response=True,
            ),
        ),
    )

    with local_api_server() as (base_url, _requests):
        report = run_api_tests(base_url, plan)

    assert report.status is ApiTestStatus.FAIL
    assert report.scenarios[0].validation_report is not None
    assert report.scenarios[0].validation_report.validation_complete is False


def test_mutation_needs_plan_marking_and_runtime_opt_in() -> None:
    with pytest.raises(ConfigError, match="mutating=true"):
        ApiScenario("unsafe", ApiRequest(method="POST", path="/Patient"))

    scenario = ApiScenario(
        "create",
        ApiRequest(method="POST", path="/Patient", body={"resourceType": "Patient"}),
        assertions=(ApiAssertion("status", 201),),
        mutating=True,
    )
    plan = ApiTestPlan("mutation", (scenario,))
    with local_api_server() as (base_url, requests):
        skipped = run_api_tests(base_url, plan)
        executed = run_api_tests(base_url, plan, options=ApiTestOptions(allow_mutation=True))

    assert skipped.scenarios[0].status is ApiTestStatus.SKIP
    assert executed.scenarios[0].status is ApiTestStatus.PASS
    assert [item["method"] for item in requests] == ["POST"]


def test_builtin_packs_are_versioned_and_isik_declares_inputs() -> None:
    base = load_builtin_api_test_plan("base-r4")
    isik = load_builtin_api_test_plan("isik")
    assert base.schema_version == "1"
    assert "metadata" in [scenario.id for scenario in base.scenarios]
    assert isik.required_inputs == ("patientIdentifierSystem", "patientIdentifierValue")
    assert isik.package_dependencies


def test_unknown_pack_schema_is_rejected() -> None:
    with pytest.raises(ConfigError, match="schemaVersion"):
        ApiTestPlan.from_dict({"schemaVersion": "2", "name": "future", "scenarios": []})

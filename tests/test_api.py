from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from pyrofile_validator import ApiScanOptions, ConfigError, Validator, scan_api
from pyrofile_validator.config import ValidatorConfig


@contextmanager
def fhir_server(
    responses: dict[
        str,
        tuple[int, dict[str, Any] | bytes] | list[tuple[int, dict[str, Any] | bytes]],
    ],
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append({"path": self.path, "headers": dict(self.headers)})
            response = responses.get(
                self.path,
                (404, {"resourceType": "OperationOutcome", "issue": []}),
            )
            if isinstance(response, list):
                status, payload = response.pop(0) if len(response) > 1 else response[0]
            else:
                status, payload = response
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/fhir+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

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


def capability_statement(*resource_types: str, fhir_version: str = "4.0.1") -> dict[str, Any]:
    return {
        "resourceType": "CapabilityStatement",
        "status": "active",
        "date": "2026-08-04",
        "kind": "instance",
        "fhirVersion": fhir_version,
        "format": ["json"],
        "rest": [
            {
                "mode": "server",
                "resource": [{"type": resource_type} for resource_type in resource_types],
            }
        ],
    }


def search_bundle(*resources: dict[str, Any], next_url: str | None = None) -> dict[str, Any]:
    bundle: dict[str, Any] = {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(resources),
    }
    if resources:
        bundle["entry"] = [{"resource": resource} for resource in resources]
    if next_url:
        bundle["link"] = [{"relation": "next", "url": next_url}]
    return bundle


def test_scan_api_fetches_and_validates_resources() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (
                200,
                search_bundle({"resourceType": "Patient", "id": "p1", "gender": "female"}),
            ),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",)),
        )

    assert report.status.value == "PASS"
    assert report.api_scan is not None
    assert report.api_scan.complete is True
    assert report.api_scan.pages_fetched == 1
    assert report.api_scan.resources_fetched == 1
    assert report.api_scan.stop_reason is None
    assert [request["path"] for request in requests] == ["/metadata", "/Patient"]
    assert report.to_dict()["apiScan"]["complete"] is True


def test_scan_api_discovers_resources_and_applies_request_options() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient", "Observation")),
            "/Patient?active=true&name=Alice+Smith": (
                200,
                search_bundle({"resourceType": "Patient", "id": "p1", "gender": "female"}),
            ),
            "/Observation": (
                200,
                search_bundle(
                    {
                        "resourceType": "Observation",
                        "id": "o1",
                        "status": "final",
                        "code": {"text": "Pulse"},
                    }
                ),
            ),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(
                search_params={"Patient": {"active": True, "name": "Alice Smith"}},
                headers={"X-Tenant": "acme"},
                auth=lambda: {"Authorization": "Bearer very-secret-token"},
                timeout_seconds=5,
            ),
        )

    assert report.status.value == "PASS"
    assert [request["path"] for request in requests] == [
        "/metadata",
        "/Patient?active=true&name=Alice+Smith",
        "/Observation",
    ]
    assert all(request["headers"]["X-Tenant"] == "acme" for request in requests)
    assert all(request["headers"]["Authorization"] == "Bearer very-secret-token" for request in requests)
    assert report.api_scan is not None
    assert report.api_scan.resource_types == ("Patient", "Observation")
    assert len(report.api_scan.requests) == 3
    serialized_scan = json.dumps(report.api_scan.to_dict())
    assert "very-secret-token" not in serialized_scan
    assert "Alice Smith" not in serialized_scan


def test_scan_api_rejects_an_incompatible_fhir_server() -> None:
    with fhir_server(
        {"/metadata": (200, capability_statement("Patient", fhir_version="5.0.0"))}
    ) as (base_url, requests):
        report = scan_api(base_url)

    assert report.status.value == "FAIL"
    assert [issue.code for issue in report.errors] == ["server.fhir-version"]
    assert report.api_scan is not None
    assert report.api_scan.complete is False
    assert report.api_scan.stop_reason == "incompatible-fhir-version"
    assert [request["path"] for request in requests] == ["/metadata"]


def test_scan_api_reports_when_the_page_limit_truncates_the_scan() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (
                200,
                search_bundle(
                    {"resourceType": "Patient", "id": "p1", "gender": "female"},
                    next_url="/Patient?page=2",
                ),
            ),
            "/Patient?page=2": (
                200,
                search_bundle({"resourceType": "Patient", "id": "p2", "gender": "male"}),
            ),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",), max_pages=1),
        )

    assert report.status.value == "FAIL"
    assert "server.pagination.limit" in [issue.code for issue in report.errors]
    assert report.api_scan is not None
    assert report.api_scan.complete is False
    assert report.api_scan.stop_reason == "max-pages"
    assert report.api_scan.pages_fetched == 1
    assert report.api_scan.resources_fetched == 1
    assert [request["path"] for request in requests] == ["/metadata", "/Patient"]


def test_scan_api_validates_only_up_to_the_resource_limit() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (
                200,
                search_bundle(
                    {"resourceType": "Patient", "id": "p1", "gender": "female"},
                    {"resourceType": "Patient", "id": "p2", "gender": "male"},
                ),
            ),
        }
    ) as (base_url, _):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",), max_resources=1),
        )

    assert report.status.value == "FAIL"
    assert "server.resource.limit" in [issue.code for issue in report.errors]
    assert report.api_scan is not None
    assert report.api_scan.complete is False
    assert report.api_scan.stop_reason == "max-resources"
    assert report.api_scan.resources_fetched == 1
    assert [resource.resource_id for resource in report.resources if resource.resource_id] == ["p1"]


def test_scan_api_retries_a_transient_http_failure() -> None:
    with fhir_server(
        {
            "/metadata": [
                (503, {"resourceType": "OperationOutcome", "issue": []}),
                (200, capability_statement("Patient")),
            ],
            "/Patient": (200, search_bundle()),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(
                resource_types=("Patient",),
                retry_attempts=2,
                retry_backoff_seconds=0,
            ),
        )

    assert report.status.value == "PASS"
    assert [request["path"] for request in requests] == ["/metadata", "/metadata", "/Patient"]
    assert report.api_scan is not None
    assert report.api_scan.requests[0].attempts == 2


def test_scan_api_returns_an_incomplete_report_for_http_errors() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (401, {"resourceType": "OperationOutcome", "issue": []}),
        }
    ) as (base_url, _):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",), retry_attempts=1),
        )

    assert report.status.value == "FAIL"
    assert [issue.code for issue in report.errors] == ["server.fetch"]
    assert report.api_scan is not None
    assert report.api_scan.complete is False
    assert report.api_scan.stop_reason == "http-error"
    assert report.api_scan.pages_fetched == 0
    assert report.api_scan.requests[-1].status_code == 401
    assert report.api_scan.requests[-1].error == "HTTP 401: Unauthorized"


def test_scan_api_stops_when_pagination_repeats_a_url() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (
                200,
                search_bundle(
                    {"resourceType": "Patient", "id": "p1", "gender": "female"},
                    next_url="/Patient",
                ),
            ),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",)),
        )

    assert report.status.value == "FAIL"
    assert "server.pagination.cycle" in [issue.code for issue in report.errors]
    assert report.api_scan is not None
    assert report.api_scan.stop_reason == "pagination-cycle"
    assert report.api_scan.pages_fetched == 1
    assert [request["path"] for request in requests] == ["/metadata", "/Patient"]


def test_scan_api_refuses_cross_origin_pagination() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (
                200,
                search_bundle(next_url="https://attacker.example/Patient?page=2"),
            ),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",)),
        )

    assert report.status.value == "FAIL"
    assert "server.pagination.cross-origin" in [issue.code for issue in report.errors]
    assert report.api_scan is not None
    assert report.api_scan.stop_reason == "cross-origin-next-link"
    assert [request["path"] for request in requests] == ["/metadata", "/Patient"]


def test_scan_api_reports_when_metadata_cannot_be_fetched() -> None:
    with fhir_server(
        {"/metadata": (500, {"resourceType": "OperationOutcome", "issue": []})}
    ) as (base_url, _):
        report = scan_api(
            base_url,
            options=ApiScanOptions(retry_attempts=1),
        )

    assert report.status.value == "FAIL"
    assert [issue.code for issue in report.errors] == ["server.fetch"]
    assert report.api_scan is not None
    assert report.api_scan.complete is False
    assert report.api_scan.stop_reason == "http-error"
    assert report.api_scan.requests[0].status_code == 500


def test_scan_api_reports_invalid_json_responses() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (200, b"not-json"),
        }
    ) as (base_url, _):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",)),
        )

    assert report.status.value == "FAIL"
    assert [issue.code for issue in report.errors] == ["server.response.invalid"]
    assert report.api_scan is not None
    assert report.api_scan.stop_reason == "invalid-response"
    assert report.api_scan.requests[-1].status_code == 200


def test_api_validation_options_reject_non_positive_safety_limits() -> None:
    with pytest.raises(ConfigError, match="max_pages must be greater than zero"):
        ApiScanOptions(max_pages=0)


def test_scan_api_rejects_non_http_base_urls() -> None:
    with pytest.raises(ConfigError, match="HTTP or HTTPS"):
        scan_api("file:///tmp/fhir")


def test_scan_api_reports_when_no_resource_types_are_available() -> None:
    with fhir_server({"/metadata": (200, capability_statement())}) as (base_url, _):
        report = scan_api(base_url)

    assert report.status.value == "FAIL"
    assert [issue.code for issue in report.errors] == ["server.capabilities.no-resources"]
    assert report.api_scan is not None
    assert report.api_scan.stop_reason == "no-resource-types"


def test_scan_api_does_not_fetch_another_page_after_reaching_the_resource_limit() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (
                200,
                search_bundle(
                    {"resourceType": "Patient", "id": "p1", "gender": "female"},
                    next_url="/Patient?page=2",
                ),
            ),
            "/Patient?page=2": (
                200,
                search_bundle({"resourceType": "Patient", "id": "p2", "gender": "male"}),
            ),
        }
    ) as (base_url, requests):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",), max_resources=1),
        )

    assert report.api_scan is not None
    assert report.api_scan.stop_reason == "max-resources"
    assert [request["path"] for request in requests] == ["/metadata", "/Patient"]


def test_validator_scan_server_uses_the_safe_api_scanner() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient", "Observation")),
            "/Patient": (200, search_bundle()),
        }
    ) as (base_url, requests):
        report = Validator(
            ValidatorConfig(scan_resource_types=["Patient"])
        ).scan_server(base_url)

    assert report.api_scan is not None
    assert report.api_scan.complete is True
    assert [request["path"] for request in requests] == ["/metadata", "/Patient"]


def test_scan_api_accepts_multiple_empty_search_results() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient", "Observation")),
            "/Patient": (200, search_bundle()),
            "/Observation": (200, search_bundle()),
        }
    ) as (base_url, _):
        report = scan_api(base_url)

    assert report.status.value == "PASS"
    assert report.api_scan is not None
    assert report.api_scan.resources_fetched == 0


def test_scan_api_requires_searchset_bundle_responses() -> None:
    with fhir_server(
        {
            "/metadata": (200, capability_statement("Patient")),
            "/Patient": (200, {"resourceType": "Patient", "id": "p1", "gender": "female"}),
        }
    ) as (base_url, _):
        report = scan_api(
            base_url,
            options=ApiScanOptions(resource_types=("Patient",)),
        )

    assert report.status.value == "FAIL"
    assert [issue.code for issue in report.errors] == ["server.response.invalid"]
    assert report.api_scan is not None
    assert report.api_scan.stop_reason == "invalid-response"


def test_legacy_scanner_config_key_is_rejected_with_migration_message() -> None:
    with pytest.raises(ConfigError, match="scanResourceTypes"):
        ValidatorConfig.load_dict({"serverValidationTargets": ["Patient"]})

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

from pyrofile_validator import FhirTerminologyService, Validator
from pyrofile_validator.config import TerminologyConfig, ValidatorConfig


@contextmanager
def terminology_server() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append({"path": self.path, "authorization": self.headers.get("Authorization")})
            if "$validate-code" in self.path:
                valid = "code=known" in self.path
                payload = {
                    "resourceType": "Parameters",
                    "parameter": [
                        {"name": "result", "valueBoolean": valid},
                        {"name": "version", "valueString": "2026"},
                    ],
                }
            elif self.path == "/metadata":
                payload = {"resourceType": "CapabilityStatement", "status": "active"}
            else:
                payload = {"resourceType": "Parameters", "parameter": []}
            body = json.dumps(payload).encode()
            self.send_response(200)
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


def test_remote_terminology_is_cached_redacted_and_version_isolated(tmp_path: Path) -> None:
    with terminology_server() as (endpoint, requests):
        service = FhirTerminologyService(
            endpoint,
            header_provider=lambda: {"Authorization": "Bearer secret"},
            cache_dir=tmp_path,
        )
        first = service.validate_code("http://codes.example", "known", version="1")
        cached = service.validate_code("http://codes.example", "known", version="1")
        other_version = service.validate_code("http://codes.example", "known", version="2")

    assert first.valid is True and first.cache_hit is False
    assert cached.valid is True and cached.cache_hit is True
    assert other_version.cache_hit is False
    assert len(requests) == 2
    assert all(item["authorization"] == "Bearer secret" for item in requests)
    assert "secret" not in json.dumps(service.evidence())
    assert service.evidence()["endpoint"] == endpoint


def test_local_and_strict_modes_have_different_unresolved_semantics() -> None:
    coding = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"system": "http://unknown.example/codes", "code": "x"}]},
    }
    local = Validator(ValidatorConfig(terminology=TerminologyConfig(mode="local"))).validate_resource(coding)
    strict = Validator(ValidatorConfig(terminology=TerminologyConfig(mode="strict"))).validate_resource(coding)

    assert "terminology.code-system" not in [issue.code for issue in local.errors]
    assert "terminology.code-system" in [issue.code for issue in strict.errors]
    assert local.terminology["unresolved"] == ["http://unknown.example/codes"]

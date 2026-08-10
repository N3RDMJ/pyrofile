from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Protocol, runtime_checkable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from pyrofile_validator.exceptions import ConfigError


HeaderProvider = Callable[[], Mapping[str, str]]


@dataclass(frozen=True)
class TerminologyResult:
    valid: bool | None
    message: str | None = None
    version: str | None = None
    response_hash: str | None = None
    cache_hit: bool = False
    error: str | None = None


@runtime_checkable
class TerminologyService(Protocol):
    def validate_code(
        self,
        system: str,
        code: str,
        *,
        value_set: str | None = None,
        version: str | None = None,
        display: str | None = None,
    ) -> TerminologyResult: ...

    def expand(self, value_set: str, *, version: str | None = None, filter_text: str | None = None) -> dict[str, Any]: ...

    def lookup(self, system: str, code: str, *, version: str | None = None) -> dict[str, Any]: ...

    def capabilities(self) -> dict[str, Any]: ...

    def evidence(self) -> dict[str, Any]: ...


class FhirTerminologyService:
    def __init__(
        self,
        endpoint: str,
        *,
        fhir_version: str = "4.0.1",
        headers: Mapping[str, str] | None = None,
        header_provider: HeaderProvider | None = None,
        bearer_token_env: str | None = None,
        timeout_seconds: float = 10.0,
        retry_attempts: int = 2,
        retry_backoff_seconds: float = 0.25,
        max_response_bytes: int = 5 * 1024 * 1024,
        cache_dir: str | Path = ".pyrofile/terminology-cache",
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: float = 30.0,
    ):
        parsed = urlsplit(endpoint)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ConfigError("terminology endpoint must be an absolute HTTP or HTTPS URL")
        if parsed.username or parsed.password:
            raise ConfigError("terminology endpoint must not contain credentials")
        self.endpoint = endpoint.rstrip("/")
        self.fhir_version = fhir_version
        self.headers = dict(headers or {})
        self.header_provider = header_provider
        self.bearer_token_env = bearer_token_env
        self.timeout_seconds = timeout_seconds
        self.retry_attempts = retry_attempts
        self.retry_backoff_seconds = retry_backoff_seconds
        self.max_response_bytes = max_response_bytes
        self.cache_dir = Path(cache_dir)
        self.circuit_failure_threshold = circuit_failure_threshold
        self.circuit_cooldown_seconds = circuit_cooldown_seconds
        self._consecutive_failures = 0
        self._circuit_opened_at: float | None = None
        self._events: list[dict[str, Any]] = []

    def validate_code(
        self,
        system: str,
        code: str,
        *,
        value_set: str | None = None,
        version: str | None = None,
        display: str | None = None,
    ) -> TerminologyResult:
        operation = "ValueSet/$validate-code" if value_set else "CodeSystem/$validate-code"
        params: dict[str, Any] = {"code": code}
        if system:
            params["system"] = system
        if value_set:
            params["url"] = value_set
        if version:
            params["systemVersion"] = version
        if display:
            params["display"] = display
        try:
            body, response_hash, cache_hit = self._request(operation, params, canonical=value_set or system, version=version)
        except RuntimeError as exc:
            return TerminologyResult(None, error=str(exc))
        values = _parameters(body)
        valid = values.get("result")
        return TerminologyResult(
            valid if isinstance(valid, bool) else None,
            message=values.get("message") if isinstance(values.get("message"), str) else None,
            version=_first_string(values, "version", "systemVersion", "valueSetVersion"),
            response_hash=response_hash,
            cache_hit=cache_hit,
        )

    def expand(self, value_set: str, *, version: str | None = None, filter_text: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"url": value_set}
        if version:
            params["valueSetVersion"] = version
        if filter_text:
            params["filter"] = filter_text
        body, _, _ = self._request("ValueSet/$expand", params, canonical=value_set, version=version)
        if not isinstance(body, dict) or body.get("resourceType") != "ValueSet":
            raise RuntimeError("Terminology $expand did not return a ValueSet")
        return body

    def lookup(self, system: str, code: str, *, version: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"system": system, "code": code}
        if version:
            params["version"] = version
        body, _, _ = self._request("CodeSystem/$lookup", params, canonical=system, version=version)
        if not isinstance(body, dict) or body.get("resourceType") != "Parameters":
            raise RuntimeError("Terminology $lookup did not return Parameters")
        return body

    def capabilities(self) -> dict[str, Any]:
        body, _, _ = self._request("metadata", {}, canonical="metadata", version=None)
        if not isinstance(body, dict) or body.get("resourceType") != "CapabilityStatement":
            raise RuntimeError("Terminology capability check did not return a CapabilityStatement")
        return body

    def evidence(self) -> dict[str, Any]:
        return {
            "endpoint": _endpoint_identity(self.endpoint),
            "fhirVersion": self.fhir_version,
            "requests": list(self._events),
            "circuitOpen": self._circuit_is_open(),
        }

    def start_run(self) -> None:
        self._events.clear()

    def _request(
        self,
        operation: str,
        params: Mapping[str, Any],
        *,
        canonical: str,
        version: str | None,
    ) -> tuple[Any, str, bool]:
        cache_key = _cache_key(self.endpoint, self.fhir_version, operation, canonical, version, params)
        cached = self._read_cache(cache_key)
        if cached is not None:
            response_hash = hashlib.sha256(_canonical_json(cached)).hexdigest()
            self._record(operation, canonical, version, response_hash, True, None)
            return cached, response_hash, True
        if self._circuit_is_open():
            error = "Terminology circuit breaker is open"
            self._record(operation, canonical, version, None, False, error)
            raise RuntimeError(error)
        url = urljoin(self.endpoint + "/", operation)
        if params:
            url = f"{url}?{urlencode(params, doseq=True)}"
        headers = {"Accept": "application/fhir+json, application/json", **self.headers}
        if self.header_provider:
            headers.update(self.header_provider())
        if self.bearer_token_env:
            token = os.environ.get(self.bearer_token_env)
            if not token:
                raise RuntimeError(
                    f"Terminology bearer token environment variable {self.bearer_token_env!r} is not set"
                )
            headers["Authorization"] = f"Bearer {token}"
        last_error = "Terminology request failed"
        for attempt in range(1, self.retry_attempts + 1):
            request = Request(url, headers=headers)  # noqa: S310 - endpoint is explicitly configured.
            try:
                with urlopen(request, timeout=self.timeout_seconds) as response:  # noqa: S310
                    body_bytes = _read_bounded(response, self.max_response_bytes)
                body = json.loads(body_bytes.decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("FHIR terminology response must be a JSON object")
                if body.get("resourceType") == "OperationOutcome" and _has_error(body):
                    raise ValueError(_operation_outcome_message(body))
                response_hash = hashlib.sha256(body_bytes).hexdigest()
                self._write_cache(cache_key, body)
                self._consecutive_failures = 0
                self._circuit_opened_at = None
                self._record(operation, canonical, version, response_hash, False, None)
                return body, response_hash, False
            except HTTPError as exc:
                last_error = f"Terminology HTTP {exc.code}: {exc.reason}"
                if exc.code not in {429, 502, 503, 504}:
                    break
            except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                last_error = f"Terminology request failed: {exc}"
            if attempt < self.retry_attempts:
                sleep(self.retry_backoff_seconds * 2 ** (attempt - 1))
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.circuit_failure_threshold:
            self._circuit_opened_at = monotonic()
        self._record(operation, canonical, version, None, False, last_error)
        raise RuntimeError(last_error)

    def _circuit_is_open(self) -> bool:
        if self._circuit_opened_at is None:
            return False
        if monotonic() - self._circuit_opened_at >= self.circuit_cooldown_seconds:
            self._circuit_opened_at = None
            self._consecutive_failures = 0
            return False
        return True

    def _read_cache(self, key: str) -> Any | None:
        path = self.cache_dir / f"{key}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        except (OSError, json.JSONDecodeError):
            return None

    def _write_cache(self, key: str, body: Any) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target = self.cache_dir / f"{key}.json"
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=self.cache_dir, prefix=f"{key}.", suffix=".tmp", encoding="utf-8", delete=False) as handle:
                temporary_path = Path(handle.name)
                json.dump(body, handle, separators=(",", ":"), sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, target)
            temporary_path = None
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def _record(
        self,
        operation: str,
        canonical: str,
        version: str | None,
        response_hash: str | None,
        cache_hit: bool,
        error: str | None,
    ) -> None:
        self._events.append(
            {
                "operation": operation,
                "canonical": canonical,
                "version": version,
                "responseHash": response_hash,
                "cacheHit": cache_hit,
                "error": error,
            }
        )


def _parameters(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or body.get("resourceType") != "Parameters":
        return {}
    values: dict[str, Any] = {}
    for parameter in body.get("parameter", []):
        if not isinstance(parameter, dict) or not isinstance(parameter.get("name"), str):
            continue
        value = next((item for key, item in parameter.items() if key.startswith("value")), None)
        values[parameter["name"]] = value
    return values


def _first_string(values: Mapping[str, Any], *keys: str) -> str | None:
    return next((values[key] for key in keys if isinstance(values.get(key), str)), None)


def _read_bounded(response: Any, limit: int) -> bytes:
    declared = response.headers.get("Content-Length") if response.headers else None
    if declared and declared.isdigit() and int(declared) > limit:
        raise ValueError(f"Terminology response exceeded the {limit}-byte limit")
    body = response.read(limit + 1)
    if not isinstance(body, bytes) or len(body) > limit:
        raise ValueError(f"Terminology response exceeded the {limit}-byte limit")
    return body


def _has_error(outcome: Mapping[str, Any]) -> bool:
    return any(
        isinstance(issue, Mapping) and issue.get("severity") in {"fatal", "error"}
        for issue in outcome.get("issue", [])
    )


def _operation_outcome_message(outcome: Mapping[str, Any]) -> str:
    messages = []
    for issue in outcome.get("issue", []):
        if not isinstance(issue, Mapping):
            continue
        diagnostics = issue.get("diagnostics")
        details = issue.get("details")
        text = details.get("text") if isinstance(details, Mapping) else None
        if isinstance(diagnostics, str) or isinstance(text, str):
            messages.append(str(diagnostics or text))
    return "; ".join(messages) or "Terminology server returned an error OperationOutcome"


def _cache_key(
    endpoint: str,
    fhir_version: str,
    operation: str,
    canonical: str,
    version: str | None,
    params: Mapping[str, Any],
) -> str:
    key = {
        "endpoint": _endpoint_identity(endpoint),
        "fhirVersion": fhir_version,
        "operation": operation,
        "canonical": canonical,
        "version": version,
        "parameters": dict(params),
    }
    return hashlib.sha256(_canonical_json(key)).hexdigest()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _endpoint_identity(endpoint: str) -> str:
    parsed = urlsplit(endpoint)
    hostname = parsed.hostname or ""
    if ":" in hostname:
        hostname = f"[{hostname}]"
    netloc = f"{hostname}:{parsed.port}" if parsed.port else hostname
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path.rstrip("/"), "", ""))

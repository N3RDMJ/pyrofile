from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from time import monotonic, sleep
from typing import Any, TypeAlias
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from pyrofile_validator.config import ValidatorConfig
from pyrofile_validator.core.engine import Validator
from pyrofile_validator.core.fhirpath import evaluate, select
from pyrofile_validator.exceptions import ConfigError
from pyrofile_validator.models import Status, ValidationReport


HeaderProvider: TypeAlias = Callable[[], Mapping[str, str]]
_MUTATING_METHODS = frozenset({"DELETE", "PATCH", "POST", "PUT"})
_SECRET_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization", "set-cookie", "x-api-key"})
_TEMPLATE_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.-]*)\}")


class ApiTestStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    SKIP = "SKIP"


@dataclass(frozen=True)
class ApiRequest:
    method: str = "GET"
    path: str = "/metadata"
    query: Mapping[str, Any] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    body: Any | None = None

    def __post_init__(self) -> None:
        method = self.method.upper()
        if not method or not method.isalpha():
            raise ConfigError("API test request method must be an HTTP method")
        object.__setattr__(self, "method", method)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ApiRequest":
        return cls(
            method=str(data.get("method", "GET")),
            path=str(data.get("path", "/metadata")),
            query=data.get("query", {}) if isinstance(data.get("query", {}), Mapping) else {},
            headers={str(key): str(value) for key, value in _mapping(data.get("headers")).items()},
            body=data.get("body"),
        )

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "method": self.method,
            "path": self.path,
            "query": dict(self.query),
            "headers": dict(self.headers),
        }
        if self.body is not None:
            result["body"] = self.body
        return result


@dataclass(frozen=True)
class ApiAssertion:
    kind: str
    expected: Any = True
    expression: str | None = None
    name: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ApiAssertion":
        kind = data.get("type", data.get("kind"))
        if not isinstance(kind, str) or not kind:
            raise ConfigError("API test assertions require a string 'type'")
        return cls(
            kind=kind,
            expected=data.get("expected", data.get("value", True)),
            expression=data.get("expression") if isinstance(data.get("expression"), str) else None,
            name=data.get("name") if isinstance(data.get("name"), str) else None,
        )

    def to_dict(self) -> dict[str, Any]:
        result = {"type": self.kind, "expected": self.expected}
        if self.expression is not None:
            result["expression"] = self.expression
        if self.name is not None:
            result["name"] = self.name
        return result


@dataclass(frozen=True)
class ApiExtraction:
    name: str
    expression: str
    source: str = "body"
    required: bool = True

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ApiExtraction":
        name = data.get("name")
        expression = data.get("expression", data.get("path"))
        if not isinstance(name, str) or not isinstance(expression, str):
            raise ConfigError("API test extractions require string 'name' and 'expression'")
        return cls(
            name=name,
            expression=expression,
            source=str(data.get("source", "body")),
            required=bool(data.get("required", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "expression": self.expression,
            "source": self.source,
            "required": self.required,
        }


@dataclass(frozen=True)
class ApiSkipCondition:
    input_name: str
    reason: str
    when_missing: bool = True

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ApiSkipCondition":
        input_name = data.get("inputMissing", data.get("input"))
        if not isinstance(input_name, str):
            raise ConfigError("API test skip conditions require 'inputMissing'")
        return cls(
            input_name=input_name,
            reason=str(data.get("reason", f"Required input {input_name!r} was not provided")),
            when_missing=bool(data.get("whenMissing", True)),
        )


@dataclass(frozen=True)
class ApiScenario:
    id: str
    request: ApiRequest
    assertions: tuple[ApiAssertion, ...] = ()
    name: str | None = None
    prerequisites: tuple[str, ...] = ()
    extracts: tuple[ApiExtraction, ...] = ()
    skip_conditions: tuple[ApiSkipCondition, ...] = ()
    mutating: bool = False
    validate_response: bool = False
    profiles: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise ConfigError("API test scenarios require a non-empty id")
        if self.request.method in _MUTATING_METHODS and not self.mutating:
            raise ConfigError(
                f"Scenario {self.id!r} uses {self.request.method} and must declare mutating=true"
            )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ApiScenario":
        scenario_id = data.get("id")
        if not isinstance(scenario_id, str):
            raise ConfigError("API test scenarios require a string id")
        request = data.get("request")
        if not isinstance(request, Mapping):
            raise ConfigError(f"API test scenario {scenario_id!r} requires a request")
        skip_raw = data.get("skipIf", data.get("skipConditions", []))
        skip_items = [skip_raw] if isinstance(skip_raw, Mapping) else skip_raw
        return cls(
            id=scenario_id,
            name=data.get("name") if isinstance(data.get("name"), str) else None,
            request=ApiRequest.from_dict(request),
            assertions=tuple(ApiAssertion.from_dict(item) for item in _mapping_sequence(data.get("assertions"))),
            prerequisites=tuple(str(item) for item in _string_sequence(data.get("prerequisites"))),
            extracts=tuple(ApiExtraction.from_dict(item) for item in _mapping_sequence(data.get("extract", data.get("extracts")))),
            skip_conditions=tuple(ApiSkipCondition.from_dict(item) for item in _mapping_sequence(skip_items)),
            mutating=bool(data.get("mutating", False)),
            validate_response=bool(data.get("validateResponse", False)),
            profiles=tuple(str(item) for item in _string_sequence(data.get("profiles"))),
        )

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "request": self.request.to_dict(),
            "assertions": [assertion.to_dict() for assertion in self.assertions],
            "prerequisites": list(self.prerequisites),
            "extract": [extraction.to_dict() for extraction in self.extracts],
            "mutating": self.mutating,
            "validateResponse": self.validate_response,
            "profiles": list(self.profiles),
        }
        if self.name:
            result["name"] = self.name
        return result


@dataclass(frozen=True)
class ApiTestPlan:
    name: str
    scenarios: tuple[ApiScenario, ...]
    schema_version: str = "1"
    description: str | None = None
    package_dependencies: tuple[str, ...] = ()
    required_inputs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != "1":
            raise ConfigError(
                f"Unsupported API test pack schemaVersion {self.schema_version!r}; expected '1'"
            )
        ids = [scenario.id for scenario in self.scenarios]
        if len(ids) != len(set(ids)):
            raise ConfigError("API test scenario ids must be unique")
        known: set[str] = set()
        for scenario in self.scenarios:
            unknown = set(scenario.prerequisites) - known
            if unknown:
                raise ConfigError(
                    f"Scenario {scenario.id!r} has prerequisites that are missing or out of order: "
                    f"{', '.join(sorted(unknown))}"
                )
            known.add(scenario.id)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ApiTestPlan":
        name = data.get("name")
        if not isinstance(name, str) or not name:
            raise ConfigError("API test packs require a non-empty name")
        return cls(
            name=name,
            description=data.get("description") if isinstance(data.get("description"), str) else None,
            schema_version=str(data.get("schemaVersion", "")),
            package_dependencies=tuple(str(item) for item in _string_sequence(data.get("packageDependencies"))),
            required_inputs=tuple(str(item) for item in _string_sequence(data.get("requiredInputs"))),
            scenarios=tuple(ApiScenario.from_dict(item) for item in _mapping_sequence(data.get("scenarios"))),
        )

    @classmethod
    def load(cls, path: str | Path) -> "ApiTestPlan":
        pack_path = Path(path)
        try:
            data = json.loads(pack_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Could not load API test pack {pack_path}: {exc}") from exc
        if not isinstance(data, Mapping):
            raise ConfigError(f"API test pack {pack_path} must contain a JSON object")
        return cls.from_dict(data)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schemaVersion": self.schema_version,
            "name": self.name,
            "packageDependencies": list(self.package_dependencies),
            "requiredInputs": list(self.required_inputs),
            "scenarios": [scenario.to_dict() for scenario in self.scenarios],
        }
        if self.description:
            result["description"] = self.description
        return result


@dataclass(frozen=True)
class ApiTestOptions:
    headers: Mapping[str, str] = field(default_factory=dict)
    auth: HeaderProvider | None = None
    inputs: Mapping[str, Any] = field(default_factory=dict)
    allow_mutation: bool = False
    timeout_seconds: float = 15.0
    max_response_bytes: int = 5 * 1024 * 1024
    retry_attempts: int = 2
    retry_backoff_seconds: float = 0.25
    record_bodies: bool = False

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ConfigError("timeout_seconds must be greater than zero")
        if self.max_response_bytes <= 0:
            raise ConfigError("max_response_bytes must be greater than zero")
        if self.retry_attempts <= 0:
            raise ConfigError("retry_attempts must be greater than zero")
        if self.retry_backoff_seconds < 0:
            raise ConfigError("retry_backoff_seconds cannot be negative")


@dataclass(frozen=True)
class ApiAssertionResult:
    kind: str
    status: ApiTestStatus
    message: str
    expected: Any = None
    actual: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.kind,
            "status": self.status.value,
            "message": self.message,
            "expected": _json_safe(self.expected),
            "actual": _json_safe(self.actual),
        }


@dataclass(frozen=True)
class ApiTestRequestRecord:
    method: str
    url: str
    request_headers: Mapping[str, str]
    status_code: int | None
    response_headers: Mapping[str, str]
    elapsed_seconds: float
    request_body_hash: str | None = None
    response_body_hash: str | None = None
    request_body: Any | None = None
    response_body: Any | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "method": self.method,
            "url": self.url,
            "requestHeaders": dict(self.request_headers),
            "statusCode": self.status_code,
            "responseHeaders": dict(self.response_headers),
            "elapsedSeconds": self.elapsed_seconds,
            "requestBodyHash": self.request_body_hash,
            "responseBodyHash": self.response_body_hash,
            "error": self.error,
        }
        if self.request_body is not None:
            result["requestBody"] = self.request_body
        if self.response_body is not None:
            result["responseBody"] = self.response_body
        return result


@dataclass(frozen=True)
class ApiScenarioResult:
    id: str
    status: ApiTestStatus
    name: str | None = None
    skip_reason: str | None = None
    request: ApiTestRequestRecord | None = None
    assertions: tuple[ApiAssertionResult, ...] = ()
    extracted: Mapping[str, Any] = field(default_factory=dict)
    validation_report: ValidationReport | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "status": self.status.value,
            "skipReason": self.skip_reason,
            "assertions": [assertion.to_dict() for assertion in self.assertions],
            "extracted": dict(self.extracted),
        }
        if self.request is not None:
            result["request"] = self.request.to_dict()
        if self.validation_report is not None:
            result["resourceValidation"] = self.validation_report.to_dict()
        return result


@dataclass(frozen=True)
class ApiTestReport:
    plan_name: str
    base_url: str
    scenarios: tuple[ApiScenarioResult, ...]
    schema_version: str = "1"
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    package_dependencies: tuple[str, ...] = ()
    run_id: str = field(default_factory=lambda: str(uuid4()))
    deterministic_hash: str = ""

    def __post_init__(self) -> None:
        if not self.deterministic_hash:
            stable = {
                "plan": self.plan_name,
                "baseUrl": _redacted_url(self.base_url),
                "packages": self.package_dependencies,
                "scenarios": [
                    {
                        "id": item.id,
                        "status": item.status.value,
                        "skipReason": item.skip_reason,
                        "responseHash": item.request.response_body_hash if item.request else None,
                        "assertions": [
                            {
                                "type": assertion.kind,
                                "status": assertion.status.value,
                                "expected": _json_safe(assertion.expected),
                                "actual": _json_safe(assertion.actual),
                            }
                            for assertion in item.assertions
                        ],
                    }
                    for item in self.scenarios
                ],
            }
            object.__setattr__(self, "deterministic_hash", hashlib.sha256(_canonical_json(stable)).hexdigest())

    @property
    def status(self) -> ApiTestStatus:
        if any(item.status is ApiTestStatus.FAIL for item in self.scenarios):
            return ApiTestStatus.FAIL
        if any(item.status is ApiTestStatus.PASS for item in self.scenarios):
            return ApiTestStatus.PASS
        return ApiTestStatus.SKIP

    @property
    def passed(self) -> int:
        return sum(item.status is ApiTestStatus.PASS for item in self.scenarios)

    @property
    def failed(self) -> int:
        return sum(item.status is ApiTestStatus.FAIL for item in self.scenarios)

    @property
    def skipped(self) -> int:
        return sum(item.status is ApiTestStatus.SKIP for item in self.scenarios)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "planName": self.plan_name,
            "runId": self.run_id,
            "baseUrl": _redacted_url(self.base_url),
            "timestamp": self.timestamp,
            "status": self.status.value,
            "deterministicHash": self.deterministic_hash,
            "counts": {"passed": self.passed, "failed": self.failed, "skipped": self.skipped},
            "packageDependencies": list(self.package_dependencies),
            "scenarios": [scenario.to_dict() for scenario in self.scenarios],
        }


@dataclass(frozen=True)
class _Response:
    status: int | None
    headers: Mapping[str, str]
    body_bytes: bytes
    body: Any | None
    record: ApiTestRequestRecord


def load_builtin_api_test_plan(name: str) -> ApiTestPlan:
    normalized = name.lower().replace("_", "-")
    aliases = {"base": "base-r4", "r4": "base-r4", "isik": "isik3-basismodul"}
    pack_name = aliases.get(normalized, normalized)
    path = Path(__file__).with_name("packs") / f"{pack_name}.json"
    if not path.is_file():
        raise ConfigError(f"Unknown built-in API test pack {name!r}")
    return ApiTestPlan.load(path)


def run_api_tests(
    base_url: str,
    plan: ApiTestPlan | Mapping[str, Any] | str | Path,
    *,
    config: ValidatorConfig | None = None,
    options: ApiTestOptions | None = None,
) -> ApiTestReport:
    _validate_base_url(base_url)
    resolved_plan = _coerce_plan(plan)
    resolved_options = options or ApiTestOptions()
    validator = Validator(config)
    variables: dict[str, Any] = dict(resolved_options.inputs)
    results: list[ApiScenarioResult] = []
    statuses: dict[str, ApiTestStatus] = {}

    for scenario in resolved_plan.scenarios:
        skip_reason = _skip_reason(scenario, statuses, variables, resolved_options)
        if skip_reason:
            result = ApiScenarioResult(scenario.id, ApiTestStatus.SKIP, scenario.name, skip_reason=skip_reason)
            results.append(result)
            statuses[scenario.id] = result.status
            continue
        missing_templates = _missing_templates(scenario.request, variables)
        if missing_templates:
            reason = f"Missing test data: {', '.join(sorted(missing_templates))}"
            result = ApiScenarioResult(scenario.id, ApiTestStatus.SKIP, scenario.name, skip_reason=reason)
            results.append(result)
            statuses[scenario.id] = result.status
            continue

        request = _render_request(scenario.request, variables)
        response = _execute(base_url, request, resolved_options)
        assertions = tuple(_render_assertion(assertion, variables) for assertion in scenario.assertions)
        assertion_results = tuple(_assert(assertion, response) for assertion in assertions)
        nested_report = _validate_response(validator, response, scenario) if scenario.validate_response else None
        if nested_report is not None:
            nested_status = (
                ApiTestStatus.PASS
                if nested_report.status in {Status.PASS, Status.WARN}
                else ApiTestStatus.FAIL
            )
            assertion_results += (
                ApiAssertionResult(
                    "resource-validation",
                    nested_status,
                    "Response resource validation passed" if nested_status is ApiTestStatus.PASS else "Response resource validation failed",
                    expected="PASS",
                    actual=nested_report.status.value,
                ),
            )
        extracted, extraction_failures = _extract_values(scenario.extracts, response)
        assertion_results += tuple(extraction_failures)
        variables.update(extracted)
        failed = response.record.error is not None or any(
            assertion.status is ApiTestStatus.FAIL for assertion in assertion_results
        )
        result = ApiScenarioResult(
            scenario.id,
            ApiTestStatus.FAIL if failed else ApiTestStatus.PASS,
            scenario.name,
            request=response.record,
            assertions=assertion_results,
            extracted=extracted,
            validation_report=nested_report,
        )
        results.append(result)
        statuses[scenario.id] = result.status

    return ApiTestReport(
        plan_name=resolved_plan.name,
        base_url=base_url,
        scenarios=tuple(results),
        package_dependencies=resolved_plan.package_dependencies,
    )


def _coerce_plan(plan: ApiTestPlan | Mapping[str, Any] | str | Path) -> ApiTestPlan:
    if isinstance(plan, ApiTestPlan):
        return plan
    if isinstance(plan, Mapping):
        return ApiTestPlan.from_dict(plan)
    path = Path(plan)
    return ApiTestPlan.load(path) if path.is_file() else load_builtin_api_test_plan(str(plan))


def _skip_reason(
    scenario: ApiScenario,
    statuses: Mapping[str, ApiTestStatus],
    variables: Mapping[str, Any],
    options: ApiTestOptions,
) -> str | None:
    if scenario.mutating and not options.allow_mutation:
        return "Mutating scenario skipped because allow_mutation is false"
    failed = [item for item in scenario.prerequisites if statuses.get(item) is not ApiTestStatus.PASS]
    if failed:
        return f"Prerequisite scenarios did not pass: {', '.join(failed)}"
    for condition in scenario.skip_conditions:
        missing = condition.input_name not in variables or variables[condition.input_name] in (None, "")
        if condition.when_missing and missing:
            return condition.reason
        if not condition.when_missing and not missing:
            return condition.reason
    return None


def _missing_templates(request: ApiRequest, variables: Mapping[str, Any]) -> set[str]:
    serialized = json.dumps(request.to_dict(), sort_keys=True)
    return {match.group(1) for match in _TEMPLATE_RE.finditer(serialized) if match.group(1) not in variables}


def _render_request(request: ApiRequest, variables: Mapping[str, Any]) -> ApiRequest:
    rendered = _render(request.to_dict(), variables)
    assert isinstance(rendered, Mapping)
    return ApiRequest.from_dict(rendered)


def _render_assertion(assertion: ApiAssertion, variables: Mapping[str, Any]) -> ApiAssertion:
    expected = _render(assertion.expected, variables)
    expression = _render(assertion.expression, variables) if assertion.expression is not None else None
    name = _render(assertion.name, variables) if assertion.name is not None else None
    return ApiAssertion(assertion.kind, expected, expression, name)


def _render(value: Any, variables: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        exact = _TEMPLATE_RE.fullmatch(value)
        if exact:
            return variables[exact.group(1)]
        return _TEMPLATE_RE.sub(lambda match: str(variables[match.group(1)]), value)
    if isinstance(value, list):
        return [_render(item, variables) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _render(item, variables) for key, item in value.items()}
    return value


def _execute(base_url: str, request: ApiRequest, options: ApiTestOptions) -> _Response:
    base = base_url.rstrip("/") + "/"
    url = urljoin(base, request.path.lstrip("/"))
    if _origin(url) != _origin(base):
        raise ConfigError("API test requests must stay on the configured server origin")
    if request.query:
        query = urlencode(request.query, doseq=True)
        url = f"{url}{'&' if '?' in url else '?'}{query}"
    headers = {"Accept": "application/fhir+json, application/json", **options.headers, **request.headers}
    if options.auth is not None:
        headers.update(options.auth())
    body_bytes: bytes | None = None
    if request.body is not None:
        body_bytes = json.dumps(request.body, separators=(",", ":"), sort_keys=True).encode("utf-8")
        headers.setdefault("Content-Type", "application/fhir+json")
    started = monotonic()
    attempts = 0
    status: int | None = None
    response_headers: dict[str, str] = {}
    response_bytes = b""
    error: str | None = None
    while attempts < options.retry_attempts:
        attempts += 1
        http_request = Request(url, data=body_bytes, headers=headers, method=request.method)  # noqa: S310
        try:
            with urlopen(http_request, timeout=options.timeout_seconds) as http_response:  # noqa: S310
                status = http_response.status
                response_headers = dict(http_response.headers.items())
                response_bytes = _read_bounded(http_response, options.max_response_bytes)
            break
        except HTTPError as exc:
            status = exc.code
            response_headers = dict(exc.headers.items()) if exc.headers else {}
            try:
                response_bytes = _read_bounded(exc, options.max_response_bytes)
            except ConfigError as size_error:
                error = str(size_error)
            if exc.code not in {429, 502, 503, 504} or attempts >= options.retry_attempts:
                break
        except ConfigError as exc:
            error = str(exc)
            break
        except (URLError, TimeoutError, OSError) as exc:
            if attempts >= options.retry_attempts:
                reason = exc.reason if isinstance(exc, URLError) else str(exc)
                error = f"Network error: {reason}"
                break
        sleep(options.retry_backoff_seconds * 2 ** (attempts - 1))
    parsed_body: Any | None = None
    if response_bytes:
        try:
            parsed_body = json.loads(response_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            parsed_body = None
    record = ApiTestRequestRecord(
        method=request.method,
        url=_redacted_url(url),
        request_headers=_redacted_headers(headers),
        status_code=status,
        response_headers=_redacted_headers(response_headers),
        elapsed_seconds=round(monotonic() - started, 6),
        request_body_hash=_hash(body_bytes),
        response_body_hash=_hash(response_bytes),
        request_body=request.body if options.record_bodies else None,
        response_body=parsed_body if options.record_bodies else None,
        error=error,
    )
    return _Response(status, response_headers, response_bytes, parsed_body, record)


def _read_bounded(response: Any, limit: int) -> bytes:
    declared = response.headers.get("Content-Length") if response.headers else None
    if declared and declared.isdigit() and int(declared) > limit:
        raise ConfigError(f"Response exceeded the {limit}-byte limit")
    body = response.read(limit + 1)
    if not isinstance(body, bytes):
        raise ConfigError("HTTP response did not return bytes")
    if len(body) > limit:
        raise ConfigError(f"Response exceeded the {limit}-byte limit")
    return body


def _assert(assertion: ApiAssertion, response: _Response) -> ApiAssertionResult:
    kind = assertion.kind.lower().replace("_", "-")
    actual: Any
    if kind == "status":
        actual = response.status
        passed = actual in assertion.expected if isinstance(assertion.expected, Sequence) and not isinstance(assertion.expected, str) else actual == assertion.expected
    elif kind == "content-type":
        actual = _header(response.headers, "Content-Type").split(";", 1)[0].strip().lower()
        expected = assertion.expected
        passed = actual in expected if isinstance(expected, Sequence) and not isinstance(expected, str) else actual == str(expected).lower()
    elif kind == "resource-type":
        actual = response.body.get("resourceType") if isinstance(response.body, Mapping) else None
        passed = actual == assertion.expected
    elif kind == "resource-profile":
        meta = response.body.get("meta", {}) if isinstance(response.body, Mapping) else {}
        actual = meta.get("profile", []) if isinstance(meta, Mapping) else []
        passed = assertion.expected in actual
    elif kind == "header":
        if not assertion.name:
            return _assertion_failure(assertion, None, "Header assertion requires name")
        actual = _header(response.headers, assertion.name)
        passed = _matches_expected(actual, assertion.expected)
    elif kind in {"operation-outcome-errors", "operationoutcome-errors"}:
        actual = _operation_outcome_errors(response.body)
        passed = bool(actual) is bool(assertion.expected)
    elif kind in {"paging-link", "paging-links"}:
        relation = assertion.name or str(assertion.expected)
        actual = _paging_relations(response.body)
        passed = relation in actual
    elif kind in {"returned-identifier", "identifier"}:
        actual = _returned_identifiers(response.body)
        passed = str(assertion.expected) in actual
    elif kind == "fhirpath":
        if not assertion.expression:
            return _assertion_failure(assertion, None, "FHIRPath assertion requires expression")
        if not isinstance(response.body, Mapping):
            return _assertion_failure(assertion, None, "Response is not a FHIR JSON object")
        try:
            actual = evaluate(dict(response.body), assertion.expression)
            passed = _fhirpath_matches(actual, assertion.expected)
        except Exception as exc:  # noqa: BLE001 - evaluator errors are assertion failures.
            return _assertion_failure(assertion, None, f"FHIRPath evaluation failed: {exc}")
    else:
        return _assertion_failure(assertion, None, f"Unsupported assertion type {assertion.kind!r}")
    status = ApiTestStatus.PASS if passed else ApiTestStatus.FAIL
    message = f"{assertion.kind} assertion {'passed' if passed else 'failed'}"
    return ApiAssertionResult(assertion.kind, status, message, assertion.expected, actual)


def _assertion_failure(assertion: ApiAssertion, actual: Any, message: str) -> ApiAssertionResult:
    return ApiAssertionResult(assertion.kind, ApiTestStatus.FAIL, message, assertion.expected, actual)


def _matches_expected(actual: str, expected: Any) -> bool:
    if isinstance(expected, Mapping) and "matches" in expected:
        return re.search(str(expected["matches"]), actual) is not None
    if isinstance(expected, Sequence) and not isinstance(expected, str):
        return actual in expected
    return actual == str(expected)


def _fhirpath_matches(actual: Any, expected: Any) -> bool:
    if expected is True:
        return bool(actual) and actual != [False]
    if expected is False:
        return not actual or actual == [False]
    if isinstance(actual, list) and len(actual) == 1:
        return bool(actual[0] == expected)
    return bool(actual == expected)


def _extract_values(
    definitions: Sequence[ApiExtraction], response: _Response
) -> tuple[dict[str, Any], list[ApiAssertionResult]]:
    extracted: dict[str, Any] = {}
    failures: list[ApiAssertionResult] = []
    for definition in definitions:
        value: Any = None
        if definition.source == "header":
            value = _header(response.headers, definition.expression) or None
        elif isinstance(response.body, Mapping):
            try:
                result = select(dict(response.body), definition.expression)
                value = result[0] if isinstance(result, list) and result else result
            except Exception as exc:  # noqa: BLE001 - extraction failure is represented in the report.
                if definition.required:
                    failures.append(
                        ApiAssertionResult(
                            "extraction",
                            ApiTestStatus.FAIL,
                            f"Could not extract {definition.name!r}: {exc}",
                            expected=definition.expression,
                        )
                    )
                continue
        if value in (None, "", []):
            if definition.required:
                failures.append(
                    ApiAssertionResult(
                        "extraction",
                        ApiTestStatus.FAIL,
                        f"Required extraction {definition.name!r} produced no value",
                        expected=definition.expression,
                    )
                )
        else:
            extracted[definition.name] = value
    return extracted, failures


def _validate_response(validator: Validator, response: _Response, scenario: ApiScenario) -> ValidationReport | None:
    if not isinstance(response.body, dict) or not isinstance(response.body.get("resourceType"), str):
        return None
    resource = dict(response.body)
    if scenario.profiles:
        meta = resource.setdefault("meta", {})
        if isinstance(meta, dict):
            meta["profile"] = list(dict.fromkeys([*meta.get("profile", []), *scenario.profiles]))
    return validator.validate_resource(resource, input_source=f"api-test:{scenario.id}")


def _operation_outcome_errors(body: Any) -> list[Any]:
    if not isinstance(body, Mapping) or body.get("resourceType") != "OperationOutcome":
        return []
    return [
        issue
        for issue in body.get("issue", [])
        if isinstance(issue, Mapping) and issue.get("severity") in {"error", "fatal"}
    ]


def _paging_relations(body: Any) -> set[str]:
    if not isinstance(body, Mapping):
        return set()
    return {
        str(link["relation"])
        for link in body.get("link", [])
        if isinstance(link, Mapping) and isinstance(link.get("relation"), str)
    }


def _returned_identifiers(body: Any) -> set[str]:
    resources: list[Any]
    if isinstance(body, Mapping) and body.get("resourceType") == "Bundle":
        resources = [entry.get("resource") for entry in body.get("entry", []) if isinstance(entry, Mapping)]
    else:
        resources = [body]
    identifiers: set[str] = set()
    for resource in resources:
        if not isinstance(resource, Mapping):
            continue
        for identifier in resource.get("identifier", []):
            if not isinstance(identifier, Mapping) or not isinstance(identifier.get("value"), str):
                continue
            value = identifier["value"]
            identifiers.add(value)
            if isinstance(identifier.get("system"), str):
                identifiers.add(f"{identifier['system']}|{value}")
    return identifiers


def _header(headers: Mapping[str, str], name: str) -> str:
    lowered = name.lower()
    return next((str(value) for key, value in headers.items() if key.lower() == lowered), "")


def _redacted_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {
        key: "<redacted>" if key.lower() in _SECRET_HEADERS else str(value)
        for key, value in sorted(headers.items(), key=lambda item: item[0].lower())
    }


def _redacted_url(url: str) -> str:
    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    if ":" in hostname:
        hostname = f"[{hostname}]"
    netloc = f"{hostname}:{parsed.port}" if parsed.port else hostname
    query = "<redacted>" if parsed.query else ""
    return parsed._replace(netloc=netloc, query=query, fragment="").geturl()


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parsed = urlsplit(url)
    default_port = 443 if parsed.scheme.lower() == "https" else 80 if parsed.scheme.lower() == "http" else None
    return parsed.scheme.lower(), parsed.hostname.lower() if parsed.hostname else None, parsed.port or default_port


def _validate_base_url(base_url: str) -> None:
    parsed = urlsplit(base_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ConfigError("base_url must be an absolute HTTP or HTTPS URL")
    if parsed.username or parsed.password:
        raise ConfigError("base_url must not contain credentials; use headers or auth instead")
    if parsed.query or parsed.fragment:
        raise ConfigError("base_url must not contain a query string or fragment")


def _hash(value: bytes | None) -> str | None:
    return hashlib.sha256(value).hexdigest() if value is not None else None


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _json_safe(value: Any) -> Any:
    if isinstance(value, set):
        return sorted(_json_safe(item) for item in value)
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _mapping_sequence(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _string_sequence(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, str)]

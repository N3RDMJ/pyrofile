from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from time import monotonic, sleep
from typing import Any, TypeAlias
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from pyrofile_validator.config import ValidatorConfig
from pyrofile_validator.core.engine import Validator
from pyrofile_validator.exceptions import ConfigError
from pyrofile_validator.models import (
    ApiScanStopReason,
    ApiScanSummary,
    RequestDiagnostic,
    Severity,
    Status,
    ValidationIssue,
    ValidationReport,
)


SearchScalar: TypeAlias = str | int | bool
SearchValue: TypeAlias = SearchScalar | Sequence[SearchScalar]
HeaderProvider: TypeAlias = Callable[[], Mapping[str, str]]


class _RequestFailure(Exception):
    def __init__(
        self,
        diagnostic: RequestDiagnostic,
        stop_reason: ApiScanStopReason = ApiScanStopReason.HTTP_ERROR,
    ):
        super().__init__(diagnostic.error)
        self.diagnostic = diagnostic
        self.stop_reason = stop_reason

    @property
    def issue_code(self) -> str:
        return "server.response.invalid" if self.stop_reason is ApiScanStopReason.INVALID_RESPONSE else "server.fetch"


@dataclass(frozen=True)
class ApiScanOptions:
    resource_types: tuple[str, ...] | None = None
    search_params: Mapping[str, Mapping[str, SearchValue]] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    auth: HeaderProvider | None = None
    timeout_seconds: float = 15.0
    max_pages: int = 20
    max_resources: int = 1_000
    retry_attempts: int = 3
    retry_backoff_seconds: float = 0.25

    def __post_init__(self) -> None:
        if self.resource_types is not None and not self.resource_types:
            raise ConfigError("resource_types must contain at least one FHIR resource type")
        if self.timeout_seconds <= 0:
            raise ConfigError("timeout_seconds must be greater than zero")
        if self.max_pages <= 0:
            raise ConfigError("max_pages must be greater than zero")
        if self.max_resources <= 0:
            raise ConfigError("max_resources must be greater than zero")
        if self.retry_attempts <= 0:
            raise ConfigError("retry_attempts must be greater than zero")
        if self.retry_backoff_seconds < 0:
            raise ConfigError("retry_backoff_seconds cannot be negative")


def _redacted_url(url: str) -> str:
    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    if ":" in hostname:
        hostname = f"[{hostname}]"
    netloc = f"{hostname}:{parsed.port}" if parsed.port else hostname
    query = "<redacted>" if parsed.query else ""
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))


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


def _get_json(url: str, options: ApiScanOptions) -> tuple[dict[str, Any], RequestDiagnostic]:
    started = monotonic()
    attempts = 0
    while True:
        attempts += 1
        headers = {"Accept": "application/fhir+json, application/json", **options.headers}
        if options.auth is not None:
            headers.update(options.auth())
        request = Request(url, headers=headers)  # noqa: S310 - scan_api permits only HTTP(S) same-origin URLs.
        try:
            with urlopen(request, timeout=options.timeout_seconds) as response:  # noqa: S310
                status_code = response.status
                payload = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            if exc.code not in {429, 502, 503, 504} or attempts >= options.retry_attempts:
                raise _RequestFailure(
                    RequestDiagnostic(
                        url=_redacted_url(url),
                        status_code=exc.code,
                        attempts=attempts,
                        elapsed_seconds=round(monotonic() - started, 6),
                        error=f"HTTP {exc.code}: {exc.reason}",
                    )
                ) from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise _RequestFailure(
                RequestDiagnostic(
                    url=_redacted_url(url),
                    status_code=status_code,
                    attempts=attempts,
                    elapsed_seconds=round(monotonic() - started, 6),
                    error=f"Invalid JSON response: {exc}",
                ),
                ApiScanStopReason.INVALID_RESPONSE,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            if attempts >= options.retry_attempts:
                reason = exc.reason if isinstance(exc, URLError) else str(exc)
                raise _RequestFailure(
                    RequestDiagnostic(
                        url=_redacted_url(url),
                        status_code=None,
                        attempts=attempts,
                        elapsed_seconds=round(monotonic() - started, 6),
                        error=f"Network error: {reason}",
                    )
                ) from exc
        sleep(options.retry_backoff_seconds * 2 ** (attempts - 1))
    if not isinstance(payload, dict):
        raise _RequestFailure(
            RequestDiagnostic(
                url=_redacted_url(url),
                status_code=status_code,
                attempts=attempts,
                elapsed_seconds=round(monotonic() - started, 6),
                error="FHIR response must be a JSON object",
            ),
            ApiScanStopReason.INVALID_RESPONSE,
        )
    return payload, RequestDiagnostic(
        url=_redacted_url(url),
        status_code=status_code,
        attempts=attempts,
        elapsed_seconds=round(monotonic() - started, 6),
    )


def _capability_resource_types(capability_statement: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        resource["type"]
        for rest in capability_statement.get("rest", [])
        if isinstance(rest, dict) and rest.get("mode") == "server"
        for resource in rest.get("resource", [])
        if isinstance(resource, dict) and isinstance(resource.get("type"), str)
    )


def _next_link(bundle: dict[str, Any], current_url: str) -> str | None:
    for link in bundle.get("link", []):
        if not isinstance(link, dict) or link.get("relation") != "next":
            continue
        url = link.get("url")
        if isinstance(url, str):
            return urljoin(current_url, url)
    return None


def _search_value(value: SearchValue) -> SearchValue:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, Sequence) and not isinstance(value, str):
        return tuple(str(item).lower() if isinstance(item, bool) else item for item in value)
    return value


def _search_url(base_url: str, resource_type: str, options: ApiScanOptions) -> str:
    params = options.search_params.get(resource_type, {})
    normalized = {name: _search_value(value) for name, value in params.items()}
    query = urlencode(normalized, doseq=True)
    url = f"{base_url}/{resource_type}"
    return f"{url}?{query}" if query else url


def _failure_report(
    validator: Validator,
    base_url: str,
    capability_statement: dict[str, Any],
    capability_request: RequestDiagnostic,
    issue: ValidationIssue,
    stop_reason: ApiScanStopReason,
) -> ValidationReport:
    report = validator._report([issue], [], base_url, [capability_statement], {})
    report.api_scan = ApiScanSummary(
        complete=False,
        pages_fetched=0,
        resources_fetched=0,
        stop_reason=stop_reason,
        requests=(capability_request,),
    )
    return report


def _request_failure_report(
    validator: Validator,
    base_url: str,
    failure: _RequestFailure,
) -> ValidationReport:
    diagnostic = failure.diagnostic
    report = validator._report(
        [
            ValidationIssue(
                Severity.ERROR,
                failure.issue_code,
                f"Could not fetch {diagnostic.url}: {failure}",
                path=diagnostic.url,
                diagnostics=diagnostic.error,
                source="server",
            )
        ],
        [],
        base_url,
        [],
        {},
    )
    report.api_scan = ApiScanSummary(
        complete=False,
        pages_fetched=0,
        resources_fetched=0,
        stop_reason=failure.stop_reason,
        requests=(diagnostic,),
    )
    return report


def _add_scan_error(report: ValidationReport, issue: ValidationIssue) -> None:
    report.issues.append(issue)
    report.issues.sort(key=lambda item: item.fingerprint())
    report.status = Status.FAIL


def _bounded_payload(
    payload: dict[str, Any],
    remaining_resources: int,
) -> tuple[dict[str, Any], int, bool]:
    entries = payload.get("entry", [])
    if not isinstance(entries, list):
        return payload, 0, False
    selected: list[Any] = []
    resource_count = 0
    truncated = False
    for entry in entries:
        is_resource = isinstance(entry, dict) and isinstance(entry.get("resource"), dict)
        if is_resource and resource_count >= remaining_resources:
            truncated = True
            continue
        selected.append(entry)
        if is_resource:
            resource_count += 1
    if not truncated:
        return payload, resource_count, False
    return {**payload, "entry": selected}, resource_count, True


def _scan_api_with_validator(
    base_url: str,
    *,
    validator: Validator,
    options: ApiScanOptions,
) -> ValidationReport:
    _validate_base_url(base_url)
    normalized_url = base_url.rstrip("/")
    base_origin = _origin(normalized_url)
    try:
        capability_statement, capability_request = _get_json(f"{normalized_url}/metadata", options)
    except _RequestFailure as exc:
        return _request_failure_report(validator, base_url, exc)
    fhir_version = capability_statement.get("fhirVersion")
    if capability_statement.get("resourceType") != "CapabilityStatement":
        return _failure_report(
            validator,
            base_url,
            capability_statement,
            capability_request,
            ValidationIssue(
                Severity.ERROR,
                "server.capability-statement",
                "The metadata endpoint did not return a FHIR CapabilityStatement",
                path=f"{normalized_url}/metadata",
                source="server",
            ),
            ApiScanStopReason.INVALID_CAPABILITY_STATEMENT,
        )
    if not isinstance(fhir_version, str) or not fhir_version.startswith("4.0"):
        return _failure_report(
            validator,
            base_url,
            capability_statement,
            capability_request,
            ValidationIssue(
                Severity.ERROR,
                "server.fhir-version",
                f"FHIR R4 is required, but the server declares {fhir_version or 'no FHIR version'}",
                path=f"{normalized_url}/metadata",
                diagnostics=f"CapabilityStatement.fhirVersion={fhir_version!r}",
                source="server",
            ),
            ApiScanStopReason.INCOMPATIBLE_FHIR_VERSION,
        )
    resource_types = options.resource_types or _capability_resource_types(capability_statement)
    if not resource_types:
        return _failure_report(
            validator,
            base_url,
            capability_statement,
            capability_request,
            ValidationIssue(
                Severity.ERROR,
                "server.capabilities.no-resources",
                "The CapabilityStatement does not advertise any server resource types",
                path=f"{normalized_url}/metadata",
                source="server",
            ),
            ApiScanStopReason.NO_RESOURCE_TYPES,
        )
    responses: list[tuple[dict[str, Any], RequestDiagnostic]] = []
    stop_reason: ApiScanStopReason | None = None
    stop_url: str | None = None
    resources_fetched = 0
    request_diagnostics: list[RequestDiagnostic] = [capability_request]
    request_failure: _RequestFailure | None = None
    for resource_index, resource_type in enumerate(resource_types):
        page_url: str | None = _search_url(normalized_url, resource_type, options)
        seen_page_urls: set[str] = set()
        while page_url is not None:
            if _origin(page_url) != base_origin:
                stop_reason = ApiScanStopReason.CROSS_ORIGIN_NEXT_LINK
                stop_url = page_url
                break
            if page_url in seen_page_urls:
                stop_reason = ApiScanStopReason.PAGINATION_CYCLE
                stop_url = page_url
                break
            if len(responses) >= options.max_pages:
                stop_reason = ApiScanStopReason.MAX_PAGES
                stop_url = page_url
                break
            seen_page_urls.add(page_url)
            try:
                payload, diagnostic = _get_json(page_url, options)
            except _RequestFailure as exc:
                request_diagnostics.append(exc.diagnostic)
                request_failure = exc
                stop_reason = exc.stop_reason
                stop_url = page_url
                break
            if payload.get("resourceType") != "Bundle" or payload.get("type") != "searchset":
                invalid_diagnostic = RequestDiagnostic(
                    url=diagnostic.url,
                    status_code=diagnostic.status_code,
                    attempts=diagnostic.attempts,
                    elapsed_seconds=diagnostic.elapsed_seconds,
                    error="FHIR search response must be a Bundle with type 'searchset'",
                )
                request_diagnostics.append(invalid_diagnostic)
                request_failure = _RequestFailure(
                    invalid_diagnostic,
                    ApiScanStopReason.INVALID_RESPONSE,
                )
                stop_reason = ApiScanStopReason.INVALID_RESPONSE
                stop_url = page_url
                break
            request_diagnostics.append(diagnostic)
            payload, added_resources, truncated = _bounded_payload(
                payload,
                options.max_resources - resources_fetched,
            )
            resources_fetched += added_resources
            responses.append((payload, diagnostic))
            if truncated:
                stop_reason = ApiScanStopReason.MAX_RESOURCES
                stop_url = page_url
                break
            next_page_url = _next_link(payload, page_url)
            has_more_resource_types = resource_index + 1 < len(resource_types)
            if resources_fetched >= options.max_resources and (next_page_url or has_more_resource_types):
                stop_reason = ApiScanStopReason.MAX_RESOURCES
                stop_url = next_page_url or _search_url(normalized_url, resource_types[resource_index + 1], options)
                break
            page_url = next_page_url
        if stop_reason is not None:
            break
    payloads = [payload for payload, _ in responses]

    if len(payloads) == 1:
        report = validator.validate_resource(payloads[0], input_source=base_url)
    elif payloads:
        combined_entries = [
            entry
            for payload in payloads
            for entry in payload.get("entry", [])
            if isinstance(entry, dict)
        ]
        combined: dict[str, Any] = {
            "resourceType": "Bundle",
            "type": "collection",
        }
        if combined_entries:
            combined["entry"] = combined_entries
        report = validator.validate_resource(combined, input_source=base_url)
    else:
        report = validator._report([], [], base_url, [capability_statement], {})

    if stop_reason is ApiScanStopReason.MAX_PAGES:
        _add_scan_error(
            report,
            ValidationIssue(
                Severity.ERROR,
                "server.pagination.limit",
                f"API scan stopped after reaching the {options.max_pages}-page safety limit",
                path=_redacted_url(stop_url or base_url),
                source="server",
            ),
        )
    elif stop_reason is ApiScanStopReason.MAX_RESOURCES:
        _add_scan_error(
            report,
            ValidationIssue(
                Severity.ERROR,
                "server.resource.limit",
                f"API scan stopped after reaching the {options.max_resources}-resource safety limit",
                path=_redacted_url(stop_url or base_url),
                source="server",
            ),
        )
    elif stop_reason is ApiScanStopReason.HTTP_ERROR and request_failure is not None:
        _add_scan_error(
            report,
            ValidationIssue(
                Severity.ERROR,
                "server.fetch",
                f"Could not fetch {_redacted_url(stop_url or base_url)}: {request_failure}",
                path=_redacted_url(stop_url or base_url),
                diagnostics=request_failure.diagnostic.error,
                source="server",
            ),
        )
    elif stop_reason is ApiScanStopReason.INVALID_RESPONSE and request_failure is not None:
        _add_scan_error(
            report,
            ValidationIssue(
                Severity.ERROR,
                request_failure.issue_code,
                f"Could not read {_redacted_url(stop_url or base_url)}: {request_failure}",
                path=_redacted_url(stop_url or base_url),
                diagnostics=request_failure.diagnostic.error,
                source="server",
            ),
        )
    elif stop_reason is ApiScanStopReason.PAGINATION_CYCLE:
        _add_scan_error(
            report,
            ValidationIssue(
                Severity.ERROR,
                "server.pagination.cycle",
                "API scan stopped because a pagination URL repeated",
                path=_redacted_url(stop_url or base_url),
                source="server",
            ),
        )
    elif stop_reason is ApiScanStopReason.CROSS_ORIGIN_NEXT_LINK:
        _add_scan_error(
            report,
            ValidationIssue(
                Severity.ERROR,
                "server.pagination.cross-origin",
                "API scan refused a cross-origin pagination URL",
                path=_redacted_url(stop_url or base_url),
                source="server",
            ),
        )

    report.api_scan = ApiScanSummary(
        complete=stop_reason is None,
        pages_fetched=len(payloads),
        resources_fetched=resources_fetched,
        stop_reason=stop_reason,
        resource_types=resource_types,
        requests=tuple(request_diagnostics),
    )
    return report


def scan_api(
    base_url: str,
    *,
    config: ValidatorConfig | None = None,
    options: ApiScanOptions | None = None,
) -> ValidationReport:
    resolved_options = options or ApiScanOptions(
        resource_types=tuple(config.scan_resource_types) if config and config.scan_resource_types else None
    )
    return _scan_api_with_validator(
        base_url,
        validator=Validator(config),
        options=resolved_options,
    )

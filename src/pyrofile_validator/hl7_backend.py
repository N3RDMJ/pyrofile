from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Any, cast
from urllib.request import Request, urlopen

from pyrofile_validator.config import ValidatorConfig
from pyrofile_validator.exceptions import BackendError
from pyrofile_validator.models import Severity, ValidationIssue, ValidationReport


HL7_VALIDATOR_VERSION = "6.10.0"
HL7_VALIDATOR_URL = (
    "https://github.com/hapifhir/org.hl7.fhir.core/releases/download/"
    f"{HL7_VALIDATOR_VERSION}/validator_cli.jar"
)
HL7_VALIDATOR_SHA256 = "fc663ae55dd31bbfde19788dddfb49cacbeebc3c64498fa7b7779df90000434b"


def default_tool_cache() -> Path:
    configured = os.environ.get("PYROFILE_TOOL_CACHE")
    if configured:
        return Path(configured)
    cache_root = os.environ.get("XDG_CACHE_HOME")
    return Path(cache_root) / "pyrofile" / "tools" if cache_root else Path.home() / ".cache" / "pyrofile" / "tools"


@dataclass(frozen=True)
class Hl7BackendManager:
    cache_dir: Path = default_tool_cache()
    java_path: str = "java"

    @property
    def install_dir(self) -> Path:
        return self.cache_dir / "hl7-validator" / HL7_VALIDATOR_VERSION

    @property
    def jar_path(self) -> Path:
        return self.install_dir / "validator_cli.jar"

    def install(self, *, timeout_seconds: float = 300.0) -> dict[str, Any]:
        self.install_dir.mkdir(parents=True, exist_ok=True)
        request = Request(HL7_VALIDATOR_URL, headers={"User-Agent": "pyrofile-backend-installer"})  # noqa: S310
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.install_dir, prefix="validator_cli.", suffix=".tmp", delete=False) as temporary:
                temporary_path = Path(temporary.name)
                digest = hashlib.sha256()
                with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310 - fixed official release URL.
                    while chunk := response.read(1024 * 1024):
                        digest.update(chunk)
                        temporary.write(chunk)
                temporary.flush()
                os.fsync(temporary.fileno())
            actual = digest.hexdigest()
            if actual != HL7_VALIDATOR_SHA256:
                raise BackendError(
                    f"HL7 Validator checksum mismatch: expected {HL7_VALIDATOR_SHA256}, got {actual}"
                )
            os.replace(temporary_path, self.jar_path)
            temporary_path = None
        except (OSError, TimeoutError) as exc:
            raise BackendError(f"Could not install HL7 Validator {HL7_VALIDATOR_VERSION}: {exc}") from exc
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        return self.status()

    def status(self) -> dict[str, Any]:
        installed = self.jar_path.is_file()
        checksum = _sha256(self.jar_path) if installed else None
        return {
            "backend": "hl7",
            "version": HL7_VALIDATOR_VERSION,
            "installed": installed,
            "jarPath": str(self.jar_path),
            "jarChecksum": checksum,
            "checksumValid": checksum == HL7_VALIDATOR_SHA256 if checksum else False,
            "downloadUrl": HL7_VALIDATOR_URL,
        }

    def doctor(self) -> dict[str, Any]:
        status = self.status()
        java = _java_version(self.java_path)
        java_compatible = _java_major(java) >= 17 if java else False
        checks = {
            "jarInstalled": bool(status["installed"]),
            "jarChecksum": bool(status["checksumValid"]),
            "javaAvailable": java is not None,
            "javaCompatible": java_compatible,
        }
        return {**status, "javaPath": self.java_path, "javaVersion": java, "healthy": all(checks.values()), "checks": checks}


class Hl7ValidatorBackend:
    def __init__(self, config: ValidatorConfig):
        self.config = config
        cache = Path(config.hl7_tool_cache_dir) if config.hl7_tool_cache_dir else default_tool_cache()
        self.manager = Hl7BackendManager(cache, config.hl7_java_path)

    def validate_resource(
        self,
        validator: Any,
        resource: dict[str, Any],
        input_source: str,
    ) -> ValidationReport:
        status = self.manager.status()
        if not status["installed"]:
            raise BackendError(
                "HL7 backend is selected but validator_cli.jar is not installed. "
                "Run 'pyrofile backend install'."
            )
        if not status["checksumValid"]:
            raise BackendError(
                f"Installed HL7 Validator checksum is invalid at {self.manager.jar_path}. "
                "Run 'pyrofile backend install' to replace it."
            )
        java_version = _java_version(self.config.hl7_java_path)
        if java_version is None:
            raise BackendError(
                f"HL7 backend requires a working Java runtime at {self.config.hl7_java_path!r}. "
                "Install Java 17+ or set hl7JavaPath."
            )
        if _java_major(java_version) < 17:
            raise BackendError(
                f"HL7 backend requires Java 17 or newer, but found {java_version}. "
                "Install a compatible runtime or set hl7JavaPath."
            )

        with tempfile.TemporaryDirectory(prefix="pyrofile-hl7-") as temporary_dir:
            work = Path(temporary_dir)
            resource_path = work / "resource.json"
            outcome_path = work / "outcome.json"
            resource_path.write_text(json.dumps(resource, separators=(",", ":"), sort_keys=True), encoding="utf-8")
            args = self._arguments(resource_path, outcome_path, resource)
            started = monotonic()
            try:
                completed = subprocess.run(
                    args,
                    capture_output=True,
                    check=False,
                    timeout=self.config.hl7_timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                raise BackendError(
                    f"HL7 Validator timed out after {self.config.hl7_timeout_seconds:g} seconds"
                ) from exc
            except OSError as exc:
                raise BackendError(f"Could not start HL7 Validator: {exc}") from exc
            duration = round(monotonic() - started, 6)
            if len(completed.stdout) + len(completed.stderr) > self.config.hl7_max_output_bytes:
                raise BackendError(
                    f"HL7 Validator output exceeded the {self.config.hl7_max_output_bytes}-byte limit"
                )
            if not outcome_path.is_file():
                diagnostic = completed.stderr.decode("utf-8", errors="replace")[-1000:]
                raise BackendError(
                    f"HL7 Validator did not produce an OperationOutcome (exit {completed.returncode}): {diagnostic}"
                )
            try:
                outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise BackendError(f"HL7 Validator produced malformed JSON output: {exc}") from exc
        if not isinstance(outcome, dict) or outcome.get("resourceType") != "OperationOutcome":
            raise BackendError("HL7 Validator output is not a FHIR OperationOutcome")
        resource_type = (
            resource.get("resourceType") if isinstance(resource.get("resourceType"), str) else None
        )
        resource_id = resource.get("id") if isinstance(resource.get("id"), str) else None
        issues = [
            replace(
                issue,
                resource_type=issue.resource_type or resource_type,
                resource_id=issue.resource_id or resource_id,
            )
            for issue in _map_operation_outcome(outcome)
        ]
        report = cast(ValidationReport, validator._report(issues, [resource], input_source, [resource], {}))
        report.backend = {
            "name": "hl7",
            "version": HL7_VALIDATOR_VERSION,
            "jarChecksum": status["jarChecksum"],
            "javaVersion": java_version,
            "arguments": _sanitize_arguments(args, work),
            "durationSeconds": duration,
            "packages": [f"{package.name}#{package.version}" for package in self.config.packages],
            "terminology": {
                "mode": self.config.terminology.mode,
                "endpoint": self.config.terminology.endpoint_identity(),
            },
            "exitCode": completed.returncode,
        }
        return report

    def _arguments(self, resource_path: Path, outcome_path: Path, resource: dict[str, Any]) -> list[str]:
        args = [
            self.config.hl7_java_path,
            "-jar",
            str(self.manager.jar_path),
            str(resource_path),
            "-version",
            "4.0.1",
            "-output",
            str(outcome_path),
        ]
        resource_type = resource.get("resourceType")
        profiles = list(self.config.profiles.get(resource_type, [])) if isinstance(resource_type, str) else []
        meta = resource.get("meta", {})
        if isinstance(meta, dict):
            profiles.extend(item for item in meta.get("profile", []) if isinstance(item, str))
        for profile in dict.fromkeys(profiles):
            args.extend(["-profile", profile])
        for package in self.config.packages:
            args.extend(["-ig", f"{package.name}#{package.version}"])
        for package_path in self.config.local_package_paths:
            args.extend(["-ig", package_path])
        endpoint = self.config.terminology.endpoint
        if endpoint:
            args.extend(["-tx", endpoint])
        elif self.config.terminology.mode == "off":
            args.extend(["-tx", "n/a"])
        return args


def _map_operation_outcome(outcome: dict[str, Any]) -> list[ValidationIssue]:
    mapped: list[ValidationIssue] = []
    severity_map = {
        "fatal": Severity.ERROR,
        "error": Severity.ERROR,
        "warning": Severity.WARNING,
        "information": Severity.INFORMATION,
        "success": Severity.INFORMATION,
    }
    for issue in outcome.get("issue", []):
        if not isinstance(issue, dict):
            continue
        details = issue.get("details", {})
        details_text = details.get("text") if isinstance(details, dict) else None
        diagnostics = issue.get("diagnostics") if isinstance(issue.get("diagnostics"), str) else None
        expressions = issue.get("expression", [])
        locations = issue.get("location", [])
        paths = expressions if isinstance(expressions, list) and expressions else locations
        path = next((item for item in paths if isinstance(item, str)), None) if isinstance(paths, list) else None
        raw_code = issue.get("code")
        code = raw_code if isinstance(raw_code, str) else "processing"
        message = details_text or diagnostics or f"HL7 Validator issue: {code}"
        mapped.append(
            ValidationIssue(
                severity_map.get(str(issue.get("severity")), Severity.WARNING),
                code,
                message,
                path=path,
                diagnostics=diagnostics,
                source="hl7",
            )
        )
    return mapped


def _java_version(java_path: str) -> str | None:
    executable = shutil.which(java_path) if not Path(java_path).is_absolute() else java_path
    if not executable:
        return None
    try:
        result = subprocess.run([str(executable), "-version"], capture_output=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = b"\n".join(part for part in (result.stderr, result.stdout) if part).decode(
        "utf-8", errors="replace"
    ).splitlines()
    if result.returncode != 0:
        return None
    version_line = next(
        (line.strip() for line in output if re.search(r"(?:openjdk|java)\s+version\s+[\"']", line, re.IGNORECASE)),
        None,
    )
    return version_line


def _java_major(version_output: str) -> int:
    match = re.search(r'(?:version\s+)?["\']?(\d+)(?:\.(\d+))?', version_output)
    if not match:
        return 0
    first = int(match.group(1))
    second = int(match.group(2)) if match.group(2) else None
    return second if first == 1 and second is not None else first


def _sanitize_arguments(args: list[str], temporary_dir: Path) -> list[str]:
    sanitized: list[str] = []
    for argument in args:
        value = argument.replace(str(temporary_dir), "<temporary>")
        if re.match(r"https?://", value) and "?" in value:
            value = value.split("?", 1)[0] + "?<redacted>"
        sanitized.append(value)
    return sanitized


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

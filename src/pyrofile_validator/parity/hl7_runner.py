from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Mapping
from importlib.metadata import version as distribution_version
from pathlib import Path
from typing import Any

from pyrofile_validator import __version__
from pyrofile_validator.config import ValidatorConfig
from pyrofile_validator.core.engine import Validator
from pyrofile_validator.exceptions import PackageError
from pyrofile_validator.models import Severity


def load_hl7_manifest(test_cases_dir: Path) -> list[dict[str, Any]]:
    manifest_path = test_cases_dir / "validator" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    test_cases = manifest.get("test-cases") if isinstance(manifest, dict) else None
    if not isinstance(test_cases, list) or not all(isinstance(case, dict) for case in test_cases):
        raise ValueError(f"Invalid HL7 validator manifest: {manifest_path}")
    return test_cases


SKIP_MODULES = frozenset({
    "tx", "tx-advanced", "questionnaire", "xhtml", "cdshooks", "shc",
    "json5", "dsig", "cda", "xver", "security", "scoring", "api",
    "versions", "logical", "sd", "fmt", "matchetype", "package-versioning",
    "measure",
})


def _build_validator_for_case(
    case: dict[str, Any],
    validator_dir: Path,
    package_cache: Path,
    *,
    allow_example_urls: bool = True,
    core_vs_path: str | None = None,
    remote_profiles: list[str] | None = None,
) -> Validator:
    config_data: dict[str, Any] = {"packageCacheDir": str(package_cache), "allow_example_urls": allow_example_urls}
    if case.get("wrong-displays") == "warning":
        config_data["severityPolicy"] = {"terminology.display": "warning"}
    local_paths: list[str] = []

    if core_vs_path:
        local_paths.append(core_vs_path)

    profiles_list = case.get("profiles")
    if isinstance(profiles_list, list):
        for pf in profiles_list:
            if isinstance(pf, str):
                pf_path = validator_dir / pf
                if pf_path.exists():
                    local_paths.append(str(pf_path))

    supporting = case.get("supporting")
    if isinstance(supporting, list):
        for sf in supporting:
            if isinstance(sf, str):
                sf_path = validator_dir / sf
                if sf_path.exists():
                    local_paths.append(str(sf_path))

    packages = case.get("packages")
    npm_packages: list[dict[str, str]] = []
    if isinstance(packages, list):
        for pkg in packages:
            if not isinstance(pkg, str):
                continue
            local_pkg_path = validator_dir / pkg
            if local_pkg_path.exists():
                local_paths.append(str(local_pkg_path))
            elif "#" in pkg:
                npm_packages.append({"name": pkg.rsplit("#", 1)[0], "version": pkg.rsplit("#", 1)[1]})
            else:
                npm_packages.append({"name": pkg, "version": "latest"})
    if npm_packages:
        config_data["packages"] = npm_packages

    if local_paths:
        config_data["localPackagePaths"] = list(dict.fromkeys(local_paths))
    if remote_profiles:
        config_data["remotePackageSources"] = remote_profiles

    config = ValidatorConfig.load_dict(config_data)
    return Validator(config)


def run_hl7_test_cases(
    test_cases_dir: Path,
    package_cache: Path | None = None,
) -> dict[str, Any]:
    cases = load_hl7_manifest(test_cases_dir)
    validator_dir = test_cases_dir / "validator"
    cache = package_cache or Path(".pyrofile/packages")
    cache.mkdir(parents=True, exist_ok=True)

    passed = 0
    failed = 0
    skipped = 0
    fp_list: list[dict[str, str]] = []
    fn_list: list[dict[str, str]] = []
    error_list: list[dict[str, str]] = []
    case_results: list[dict[str, Any]] = []

    core_vs_path = cache / "hl7.fhir.r4.core-4.0.1.tgz"
    default_config: dict[str, Any] = {"packageCacheDir": str(cache)}
    if core_vs_path.exists():
        default_config["localPackagePaths"] = [str(core_vs_path)]
    default_validator = Validator(ValidatorConfig.load_dict(default_config))

    for case in cases:
        module = case.get("module", "unknown")
        if case.get("version") not in ("4.0", "4.0.1"):
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason="unsupported-fhir-version"))
            continue
        if module in SKIP_MODULES:
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason=f"unsupported-module:{module}"))
            continue

        f = case.get("file", "")
        if not f.endswith(".json"):
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason="unsupported-format"))
            continue

        java_key = case.get("java", "")
        if not isinstance(java_key, str) or not java_key:
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason="missing-oracle-outcome"))
            continue

        resource_path = validator_dir / f
        outcome_path = validator_dir / "outcomes" / java_key
        if not resource_path.exists() or not outcome_path.exists():
            skipped += 1
            reason = "missing-resource-file" if not resource_path.exists() else "missing-oracle-file"
            case_results.append(_case_result(case, "skipped", reason=reason))
            continue

        try:
            resource = json.loads(resource_path.read_text(encoding="utf-8"))
        except Exception:
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason="invalid-resource-json"))
            continue

        if not isinstance(resource, dict) or "resourceType" not in resource:
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason="not-a-fhir-resource"))
            continue

        try:
            outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
        except Exception:
            skipped += 1
            case_results.append(_case_result(case, "skipped", reason="invalid-oracle-json"))
            continue

        hapi_issues = outcome.get("issue", [])
        hapi_has_error = any(i.get("severity") in ("error", "fatal") for i in hapi_issues)
        hapi_status = "FAIL" if hapi_has_error else "PASS"

        validate_contains = case.get("validateContains")

        allow_example_urls = case.get("examples", True) is not False
        remote_profiles = _declared_profiles(resource) if case.get("fetch-canonicals") is True else []
        needs_custom = (
            any(k in case for k in ("profiles", "supporting", "packages"))
            or not allow_example_urls
            or bool(remote_profiles)
        )

        try:
            if needs_custom:
                validator = _build_validator_for_case(
                    case,
                    validator_dir,
                    cache,
                    allow_example_urls=allow_example_urls,
                    core_vs_path=str(core_vs_path) if core_vs_path.exists() else None,
                    remote_profiles=remote_profiles,
                )
            else:
                validator = default_validator

            report = validator.validate_resource(resource)
            issues = report.issues
            if validate_contains == "IGNORE":
                main_type = resource.get("resourceType", "")
                issues = [i for i in issues if i.path and i.path.startswith(main_type)]
            pyf_has_error = any(i.severity is Severity.ERROR for i in issues)
            pyf_incomplete = not report.validation_complete
            pyf_status = "FAIL" if pyf_has_error else "INCOMPLETE" if pyf_incomplete else "PASS"
        except PackageError as exc:
            skipped += 1
            case_results.append(
                _case_result(
                    case,
                    "skipped",
                    reason=f"required-package-unavailable:{exc}",
                    oracle_status=hapi_status,
                    oracle_issues=_normalized_oracle_issues(hapi_issues),
                )
            )
            continue
        except Exception as exc:
            error_list.append({"name": case["name"], "module": module, "error": str(exc)})
            failed += 1
            case_results.append(
                _case_result(
                    case,
                    "evaluated",
                    matched=False,
                    native_status="ERROR",
                    oracle_status=hapi_status,
                    reason="native-execution-error",
                    oracle_issues=_normalized_oracle_issues(hapi_issues),
                )
            )
            continue

        if pyf_status == hapi_status:
            passed += 1
        else:
            failed += 1
            entry = {"name": case["name"], "module": module, "expected": hapi_status, "got": pyf_status}
            if pyf_status == "FAIL":
                pyf_errs = [i for i in report.issues if i.severity is Severity.ERROR]
                entry["issues"] = "; ".join(f"[{i.code}] {i.message[:80]}" for i in pyf_errs[:3])
                fp_list.append(entry)
            else:
                hapi_errs = [i for i in hapi_issues if i.get("severity") in ("error", "fatal")]
                entry["issues"] = "; ".join(i.get("details", {}).get("text", "")[:80] for i in hapi_errs[:2])
                fn_list.append(entry)
        case_results.append(
            _case_result(
                case,
                "evaluated",
                matched=pyf_status == hapi_status,
                native_status=pyf_status,
                oracle_status=hapi_status,
                native_issues=_normalized_native_issues(report.issues),
                oracle_issues=_normalized_oracle_issues(hapi_issues),
            )
        )

    total = passed + failed
    agreement = round(passed / total * 100, 1) if total else 0.0

    return {
        "validatorIdentity": _validator_identity(),
        "total": total,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "errors": len(error_list),
        "manifestCases": len(cases),
        "selectedCaseAgreementPct": agreement,
        "falsePositives": fp_list,
        "falseNegatives": fn_list,
        "errorDetails": error_list,
        "coverageMatrix": _coverage_matrix(case_results),
        "cases": case_results,
    }


def _validator_identity() -> dict[str, Any]:
    return {
        "version": __version__,
        "sourceHash": _validator_source_hash(),
        "python": platform.python_version(),
        "dependencies": {"fhirpathpy": distribution_version("fhirpathpy")},
    }


def _validator_source_hash() -> str:
    package_root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    included_suffixes = {".py", ".json", ".sha256"}
    for path in sorted(
        candidate
        for candidate in package_root.rglob("*")
        if candidate.is_file() and candidate.suffix in included_suffixes
    ):
        digest.update(path.relative_to(package_root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _declared_profiles(resource: dict[str, Any]) -> list[str]:
    profiles: list[str] = []
    candidates = [resource]
    if resource.get("resourceType") == "Bundle":
        candidates.extend(
            entry["resource"]
            for entry in resource.get("entry", [])
            if isinstance(entry, dict) and isinstance(entry.get("resource"), dict)
        )
    for candidate in candidates:
        meta = candidate.get("meta")
        declared = meta.get("profile", []) if isinstance(meta, dict) else []
        profiles.extend(
            profile
            for profile in declared
            if isinstance(profile, str) and profile.startswith(("http://", "https://"))
        )
    return list(dict.fromkeys(profiles))


def format_hl7_report(report: dict[str, Any]) -> str:
    lines = [
        "=" * 60,
        "HL7 FHIR-TEST-CASES PARITY REPORT",
        "=" * 60,
        f"Total evaluated: {report['total']}",
        f"Matches:         {report['passed']}",
        f"Mismatches:      {report['failed']}",
        f"Skipped:         {report['skipped']}",
        f"Errors:          {report['errors']}",
        f"Manifest cases:  {report['manifestCases']}",
        f"Selected-case pass/fail agreement: {report['selectedCaseAgreementPct']}%",
    ]
    if report["falsePositives"]:
        lines.append("")
        lines.append(f"FALSE POSITIVES ({len(report['falsePositives'])}):")
        for fp in report["falsePositives"]:
            lines.append(f"  FP {fp['name']} [{fp['module']}]: {fp.get('issues', '')[:100]}")
    if report["falseNegatives"]:
        lines.append("")
        lines.append(f"FALSE NEGATIVES ({len(report['falseNegatives'])}):")
        for fn in report["falseNegatives"]:
            lines.append(f"  FN {fn['name']} [{fn['module']}]: {fn.get('issues', '')[:100]}")
    if report["errorDetails"]:
        lines.append("")
        lines.append(f"ERRORS ({len(report['errorDetails'])}):")
        for err in report["errorDetails"]:
            lines.append(f"  ERR {err['name']}: {err['error'][:100]}")
    lines.append("=" * 60)
    return "\n".join(lines)


def write_coverage_matrix(
    report: Mapping[str, Any],
    json_path: str | Path,
    markdown_path: str | Path,
) -> None:
    matrix = report.get("coverageMatrix", {})
    Path(json_path).write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    rows = matrix.get("rows", []) if isinstance(matrix, Mapping) else []
    lines = [
        "# HL7 validator coverage matrix",
        "",
        "Agreement is reported only for evaluated selected cases; skipped manifest cases remain visible with a reason.",
        "",
        "| Case | Module | Format | Feature | Backend | Evaluation | Status | Match | Reason |",
        "|---|---|---|---|---|---|---|---:|---|",
    ]
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        lines.append(
            "| {case} | {module} | {format} | {feature} | {backend} | {evaluation} | {status} | {matched} | {reason} |".format(
                case=_markdown(row.get("caseId")),
                module=_markdown(row.get("module")),
                format=_markdown(row.get("format")),
                feature=_markdown(row.get("feature")),
                backend=_markdown(row.get("backend")),
                evaluation=_markdown(row.get("evaluation")),
                status=_markdown(row.get("status")),
                matched=_markdown(row.get("matched")),
                reason=_markdown(row.get("reason")),
            )
        )
    Path(markdown_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def previously_passing_regressions(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> list[str]:
    before_cases = {
        str(item.get("caseId")): item
        for item in before.get("cases", [])
        if isinstance(item, Mapping) and item.get("evaluation") == "evaluated" and item.get("matched") is True
    }
    after_cases = {
        str(item.get("caseId")): item
        for item in after.get("cases", [])
        if isinstance(item, Mapping)
    }
    return sorted(
        case_id
        for case_id in before_cases
        if case_id not in after_cases
        or after_cases[case_id].get("evaluation") != "evaluated"
        or after_cases[case_id].get("matched") is not True
    )


def _case_result(
    case: Mapping[str, Any],
    evaluation: str,
    *,
    matched: bool | None = None,
    native_status: str | None = None,
    oracle_status: str | None = None,
    reason: str | None = None,
    native_issues: list[dict[str, Any]] | None = None,
    oracle_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    filename = str(case.get("file", ""))
    native_normalized = native_issues or []
    oracle_normalized = oracle_issues or []
    comparison = {
        "passFail": matched,
        "severity": _issue_field_agreement(native_normalized, oracle_normalized, "severity"),
        "category": _issue_field_agreement(native_normalized, oracle_normalized, "category"),
        "location": _issue_field_agreement(native_normalized, oracle_normalized, "location"),
    }
    return {
        "caseId": str(case.get("name", filename or "unnamed")),
        "module": str(case.get("module", "unknown")),
        "format": Path(filename).suffix.lstrip(".").lower() or "unknown",
        "feature": _feature(case),
        "evaluation": evaluation,
        "reason": reason,
        "matched": matched,
        "nativeStatus": native_status,
        "oracleStatus": oracle_status,
        "comparison": comparison,
        "nativeIssues": native_normalized,
        "oracleIssues": oracle_normalized,
    }


def _feature(case: Mapping[str, Any]) -> str:
    if case.get("profiles"):
        return "profiles"
    if case.get("packages"):
        return "packages"
    if case.get("validateContains"):
        return "contained-resources"
    return str(case.get("module", "structure"))


def _normalized_native_issues(issues: list[Any]) -> list[dict[str, Any]]:
    return sorted(
        (
            {
                "severity": issue.severity.value,
                "category": issue.code.split(".", 1)[0],
                "code": issue.code,
                "location": issue.path,
            }
            for issue in issues
        ),
        key=lambda item: (str(item["severity"]), str(item["category"]), str(item["location"])),
    )


def _normalized_oracle_issues(issues: Any) -> list[dict[str, Any]]:
    if not isinstance(issues, list):
        return []
    normalized: list[dict[str, Any]] = []
    for issue in issues:
        if not isinstance(issue, Mapping):
            continue
        locations = issue.get("expression") or issue.get("location") or []
        location = locations[0] if isinstance(locations, list) and locations else None
        code = str(issue.get("code", "unknown"))
        normalized.append(
            {
                "severity": "error" if issue.get("severity") == "fatal" else str(issue.get("severity", "unknown")),
                "category": code.split(".", 1)[0],
                "code": code,
                "location": location,
            }
        )
    return sorted(normalized, key=lambda item: (str(item["severity"]), str(item["category"]), str(item["location"])))


def _coverage_matrix(case_results: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in case_results:
        for backend, status in (("native", case.get("nativeStatus")), ("hl7", case.get("oracleStatus"))):
            rows.append(
                {
                    "caseId": case["caseId"],
                    "module": case["module"],
                    "format": case["format"],
                    "feature": case["feature"],
                    "backend": backend,
                    "evaluation": case["evaluation"],
                    "status": status,
                    "matched": case["matched"],
                    "reason": case["reason"],
                }
            )
    dimensions: dict[str, dict[str, dict[str, int]]] = {}
    for dimension in ("module", "format", "feature", "backend"):
        summary: dict[str, dict[str, int]] = {}
        for row in rows:
            value = str(row[dimension])
            counts = summary.setdefault(
                value,
                {"evaluated": 0, "skipped": 0, "matched": 0, "mismatched": 0, "errors": 0},
            )
            counts[str(row["evaluation"])] += 1
            if row["evaluation"] == "evaluated":
                counts["matched" if row["matched"] else "mismatched"] += 1
                if row["status"] == "ERROR":
                    counts["errors"] += 1
        dimensions[dimension] = dict(sorted(summary.items()))
    return {"schemaVersion": "1", "dimensions": dimensions, "rows": rows}


def _issue_field_agreement(
    native: list[dict[str, Any]], oracle: list[dict[str, Any]], field: str
) -> bool | None:
    if not native and not oracle:
        return True
    if not native or not oracle:
        return False
    return sorted(str(issue.get(field) or "") for issue in native) == sorted(
        str(issue.get(field) or "") for issue in oracle
    )


def _markdown(value: Any) -> str:
    return "" if value is None else str(value).replace("|", "\\|").replace("\n", " ")

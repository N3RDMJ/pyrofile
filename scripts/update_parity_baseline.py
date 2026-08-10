"""Reduce a full parity report to the reviewable regression baseline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--test-cases-commit", required=True)
    parser.add_argument("--output", type=Path, default=Path("docs/parity-baseline.json"))
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = []
    for item in report.get("cases", []):
        cases.append(
            {
                key: item.get(key)
                for key in (
                    "caseId",
                    "module",
                    "format",
                    "feature",
                    "evaluation",
                    "reason",
                    "matched",
                    "nativeStatus",
                    "oracleStatus",
                )
            }
        )
    baseline = {
        "schemaVersion": "pyrofile.parity-baseline.v1",
        "validatorIdentity": report.get("validatorIdentity", {}),
        "inputs": {
            "fhirTestCasesCommit": args.test_cases_commit,
            "corePackage": "hl7.fhir.r4.core#4.0.1",
            "corePackageSha256": "ebd7731df7d36b5b7d39d5fb6c9d77b44bb7fe5742f1a2e87f164738c3289d44",
        },
        "summary": {
            key: report.get(key)
            for key in (
                "manifestCases",
                "total",
                "passed",
                "failed",
                "skipped",
                "errors",
                "selectedCaseAgreementPct",
            )
        },
        "cases": cases,
    }
    args.output.write_text(
        json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyrofile_validator.parity.runner import evaluate_case, load_corpus, run_parity
from pyrofile_validator.parity.hl7_runner import run_hl7_test_cases

CORPUS_DIR = Path(__file__).parent / "corpus" / "cases"


def test_corpus_loads_all_cases():
    cases = load_corpus(CORPUS_DIR)
    assert len(cases) >= 24


def test_all_cases_match_expected_status():
    cases = load_corpus(CORPUS_DIR)
    failures = []
    for case in cases:
        result = evaluate_case(case)
        if not result.status_match:
            failures.append(f"{case.id}: expected {case.expected_status}, got {result.pyrofile_status}")
    assert not failures, "Cases with wrong status:\n" + "\n".join(failures)


def test_parity_report_100_percent():
    report = run_parity(CORPUS_DIR)
    assert report["selectedCaseAgreementPct"] == 100.0
    assert report["falsePositives"] == 0
    assert report["falseNegatives"] == 0


def test_no_false_negatives():
    report = run_parity(CORPUS_DIR)
    assert report["falseNegativeDetails"] == []


def test_no_false_positives():
    report = run_parity(CORPUS_DIR)
    assert report["falsePositiveDetails"] == []


def test_hl7_manifest_wrong_display_warning_does_not_fail_case(tmp_path: Path) -> None:
    validator_dir = tmp_path / "validator"
    outcome_dir = validator_dir / "outcomes" / "java"
    outcome_dir.mkdir(parents=True)
    manifest = {
        "test-cases": [
            {
                "name": "wrong-display-warning",
                "file": "observation.json",
                "version": "4.0",
                "module": "profile",
                "supporting": ["codesystem.json"],
                "wrong-displays": "warning",
                "java": "java/outcome.json",
            }
        ]
    }
    observation = {
        "resourceType": "Observation",
        "status": "final",
        "code": {
            "coding": [
                {
                    "system": "http://example.test/CodeSystem/example",
                    "code": "answer",
                    "display": "Wrong display",
                }
            ]
        },
    }
    code_system = {
        "resourceType": "CodeSystem",
        "url": "http://example.test/CodeSystem/example",
        "content": "complete",
        "concept": [{"code": "answer", "display": "Correct display"}],
    }
    (validator_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (validator_dir / "observation.json").write_text(json.dumps(observation), encoding="utf-8")
    (validator_dir / "codesystem.json").write_text(json.dumps(code_system), encoding="utf-8")
    (outcome_dir / "outcome.json").write_text(
        json.dumps({"resourceType": "OperationOutcome", "issue": []}),
        encoding="utf-8",
    )

    report = run_hl7_test_cases(tmp_path, tmp_path / "package-cache")

    assert report["failed"] == 0
    assert report["passed"] == 1


def test_hl7_manifest_fetches_declared_canonical_profiles(tmp_path: Path, monkeypatch) -> None:
    validator_dir = tmp_path / "validator"
    outcome_dir = validator_dir / "outcomes" / "java"
    outcome_dir.mkdir(parents=True)
    profile_url = "http://profiles.example.test/StructureDefinition/required-patient"
    manifest = {
        "test-cases": [
            {
                "name": "canonical-profile",
                "file": "patient.json",
                "version": "4.0",
                "module": "profile",
                "fetch-canonicals": True,
                "java": "java/outcome.json",
            }
        ]
    }
    patient = {
        "resourceType": "Patient",
        "meta": {"profile": [profile_url]},
        "name": [{"text": "No identifier"}],
    }
    profile = {
        "resourceType": "StructureDefinition",
        "url": profile_url,
        "type": "Patient",
        "kind": "resource",
        "derivation": "constraint",
        "differential": {
            "element": [
                {"id": "Patient", "path": "Patient"},
                {
                    "id": "Patient.identifier",
                    "path": "Patient.identifier",
                    "min": 1,
                    "max": "*",
                    "type": [{"code": "Identifier"}],
                },
            ]
        },
    }
    (validator_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (validator_dir / "patient.json").write_text(json.dumps(patient), encoding="utf-8")
    (outcome_dir / "outcome.json").write_text(
        json.dumps(
            {
                "resourceType": "OperationOutcome",
                "issue": [{"severity": "error", "code": "required"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "pyrofile_validator.profiles.package._read_url",
        lambda source, timeout, attempts=3: json.dumps(profile).encode(),
    )

    report = run_hl7_test_cases(tmp_path, tmp_path / "package-cache")

    assert report["failed"] == 0
    assert report["passed"] == 1


@pytest.mark.parametrize(
    "case_id",
    [c.id for c in load_corpus(CORPUS_DIR)],
    ids=[c.id for c in load_corpus(CORPUS_DIR)],
)
def test_individual_case(case_id: str):
    cases = load_corpus(CORPUS_DIR)
    case = next(c for c in cases if c.id == case_id)
    result = evaluate_case(case)
    assert result.status_match, (
        f"{case_id}: expected {case.expected_status}, got {result.pyrofile_status}"
    )

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyrofile_validator import BackendError, Validator
from pyrofile_validator.config import ValidatorConfig
from pyrofile_validator.hl7_backend import HL7_VALIDATOR_SHA256, Hl7BackendManager, _java_version


def test_hl7_backend_does_not_download_or_fallback_when_missing(tmp_path: Path) -> None:
    validator = Validator(
        ValidatorConfig(backend="hl7", hl7_tool_cache_dir=str(tmp_path)),
    )
    with pytest.raises(BackendError, match="backend install"):
        validator.validate_resource({"resourceType": "Patient"})
    assert list(tmp_path.rglob("*")) == []


def test_hl7_backend_maps_operation_outcome_and_records_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = Hl7BackendManager(tmp_path)
    manager.install_dir.mkdir(parents=True)
    manager.jar_path.write_bytes(b"fixture")
    monkeypatch.setattr("pyrofile_validator.hl7_backend._sha256", lambda path: HL7_VALIDATOR_SHA256)
    monkeypatch.setattr("pyrofile_validator.hl7_backend._java_version", lambda java: 'openjdk version "17"')

    def fake_run(args: list[str], **kwargs: object) -> SimpleNamespace:
        output_path = Path(args[args.index("-output") + 1])
        output_path.write_text(
            json.dumps(
                {
                    "resourceType": "OperationOutcome",
                    "issue": [
                        {
                            "severity": "error",
                            "code": "invalid",
                            "details": {"text": "bad patient"},
                            "diagnostics": "original diagnostic",
                            "expression": ["Patient.name"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(stdout=b"", stderr=b"", returncode=1)

    monkeypatch.setattr("pyrofile_validator.hl7_backend.subprocess.run", fake_run)
    report = Validator(
        ValidatorConfig(backend="hl7", hl7_tool_cache_dir=str(tmp_path))
    ).validate_resource({"resourceType": "Patient"})

    assert report.status.value == "FAIL"
    assert report.errors[0].code == "invalid"
    assert report.errors[0].path == "Patient.name"
    assert report.errors[0].diagnostics == "original diagnostic"
    assert report.errors[0].source == "hl7"
    assert report.backend["name"] == "hl7"
    assert report.backend["jarChecksum"] == HL7_VALIDATOR_SHA256
    assert "<temporary>" in " ".join(report.backend["arguments"])


def test_manager_reports_checksum_failure(tmp_path: Path) -> None:
    manager = Hl7BackendManager(tmp_path)
    manager.install_dir.mkdir(parents=True)
    manager.jar_path.write_bytes(b"wrong")
    status = manager.status()
    assert status["installed"] is True
    assert status["jarChecksum"] == hashlib.sha256(b"wrong").hexdigest()
    assert status["checksumValid"] is False


def test_java_version_ignores_java_tool_options_banner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pyrofile_validator.hl7_backend.shutil.which", lambda java: java)
    monkeypatch.setattr(
        "pyrofile_validator.hl7_backend.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=b"",
            stderr=(
                b"Picked up JAVA_TOOL_OPTIONS: -Dfile.encoding=UTF-8\n"
                b'openjdk version "21.0.7" 2025-04-15 LTS\n'
            ),
        ),
    )

    assert _java_version("java") == 'openjdk version "21.0.7" 2025-04-15 LTS'

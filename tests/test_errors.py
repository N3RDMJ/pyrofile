from __future__ import annotations

import json
import tarfile
from pathlib import Path

import pytest

from pyrofile_validator import Validator
from pyrofile_validator.cli import main
from pyrofile_validator.config import PackageConfig, ValidatorConfig
from pyrofile_validator.conformance import run_conformance_cases
from pyrofile_validator.evidence.store import EvidenceStore
from pyrofile_validator.exceptions import ConformanceError, ConfigError, EvidenceError, PackageError
from pyrofile_validator.profiles.package import PackageManifest, PackageResolver, ResolvedPackage


def test_config_load_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    with pytest.raises(ConfigError, match="Config file not found"):
        ValidatorConfig.load(missing)


def test_config_load_invalid_json(tmp_path: Path) -> None:
    config = tmp_path / "bad.json"
    config.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid JSON in config file"):
        ValidatorConfig.load(config)


def test_config_load_non_object(tmp_path: Path) -> None:
    config = tmp_path / "array.json"
    config.write_text("[]", encoding="utf-8")
    with pytest.raises(ConfigError, match="must contain a JSON object"):
        ValidatorConfig.load(config)


def test_evidence_load_missing_report(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="Evidence report not found"):
        EvidenceStore.load_report(tmp_path / "missing")


def test_evidence_load_invalid_json(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    report.write_text("{bad", encoding="utf-8")
    with pytest.raises(EvidenceError, match="Invalid JSON in evidence report"):
        EvidenceStore.load_report(report)


def test_package_copy_missing_local_source(tmp_path: Path) -> None:
    config = tmp_path / "pyrofile.json"
    config.write_text(
        json.dumps(
            {
                "packageCacheDir": str(tmp_path / "cache"),
                "packages": [{"name": "example.missing", "version": "1.0.0", "source": str(tmp_path / "missing.tgz")}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PackageError, match="Package source not found"):
        PackageResolver(json.loads(config.read_text(encoding="utf-8"))["packageCacheDir"]).resolve_all(
            ValidatorConfig.load(config).packages
        )


def test_validator_fails_closed_when_configured_root_package_is_missing(tmp_path: Path) -> None:
    config = ValidatorConfig.load_dict(
        {
            "packageCacheDir": str(tmp_path / "cache"),
            "packages": [
                {
                    "name": "example.required",
                    "version": "1.0.0",
                    "source": str(tmp_path / "missing.tgz"),
                }
            ],
        }
    )

    with pytest.raises(PackageError, match="Package source not found"):
        Validator(config)


def test_validator_fails_closed_for_corrupt_configured_package(tmp_path: Path) -> None:
    archive = tmp_path / "corrupt.tgz"
    archive.write_bytes(b"not a FHIR package")
    config = ValidatorConfig(
        packages=[PackageConfig("example.required", "1.0.0", source=str(archive))],
        package_cache_dir=str(tmp_path / "cache"),
    )

    with pytest.raises(PackageError, match="valid package.json"):
        Validator(config)


def test_missing_local_definition_source_fails_closed(tmp_path: Path) -> None:
    config = ValidatorConfig(local_package_paths=[str(tmp_path / "missing")])

    with pytest.raises(PackageError, match="Definition source not found"):
        Validator(config)


def test_r5_local_package_cannot_add_resource_types(tmp_path: Path) -> None:
    package_dir = tmp_path / "r5-package"
    package_dir.mkdir()
    (package_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "example.r5",
                "version": "1.0.0",
                "fhirVersions": ["5.0.0"],
            }
        ),
        encoding="utf-8",
    )
    (package_dir / "StructureDefinition-Citation.json").write_text(
        json.dumps(
            {
                "resourceType": "StructureDefinition",
                "url": "http://hl7.org/fhir/StructureDefinition/Citation",
                "type": "Citation",
                "kind": "resource",
                "derivation": "specialization",
                "snapshot": {
                    "element": [
                        {"path": "Citation"},
                        {
                            "path": "Citation.status",
                            "min": 1,
                            "max": "1",
                            "type": [{"code": "code"}],
                        },
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    archive = tmp_path / "example.r5.tgz"
    with tarfile.open(archive, "w:gz") as package:
        for source in package_dir.iterdir():
            package.add(source, arcname=f"package/{source.name}")

    with pytest.raises(PackageError, match="targets FHIR 5.0.0"):
        Validator(ValidatorConfig(local_package_paths=[str(archive)]))


def test_official_non_r4_structure_definition_cannot_bypass_version_guard(
    tmp_path: Path,
) -> None:
    citation = tmp_path / "StructureDefinition-Citation.json"
    citation.write_text(
        json.dumps(
            {
                "resourceType": "StructureDefinition",
                "url": "http://hl7.org/fhir/StructureDefinition/Citation",
                "type": "Citation",
                "kind": "resource",
                "derivation": "specialization",
                "snapshot": {"element": [{"path": "Citation"}]},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(PackageError, match="official non-R4 resource type Citation"):
        Validator(ValidatorConfig(local_package_paths=[str(citation)]))


def test_non_fhir_package_metadata_does_not_invalidate_r4_definitions(
    tmp_path: Path,
) -> None:
    package_dir = tmp_path / "package"
    (package_dir / "openapi").mkdir(parents=True)
    (package_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "example.r4",
                "version": "1.0.0",
                "fhirVersions": ["4.0.1"],
            }
        ),
        encoding="utf-8",
    )
    (package_dir / "StructureDefinition-patient.json").write_text(
        json.dumps(
            {
                "resourceType": "StructureDefinition",
                "url": "http://example.test/StructureDefinition/patient",
                "type": "Patient",
                "kind": "resource",
                "derivation": "constraint",
                "differential": {"element": [{"path": "Patient.name", "min": 1}]},
            }
        ),
        encoding="utf-8",
    )
    (package_dir / "openapi" / "server.openapi.json").write_text(
        json.dumps({"openapi": "3.0.0"}), encoding="utf-8-sig"
    )
    (package_dir / "._codesystem.json").write_bytes(b"not json metadata")

    validator = Validator(ValidatorConfig(local_package_paths=[str(package_dir)]))

    assert validator.loaded_structure_definitions == 1


def test_missing_transitive_package_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resolver = PackageResolver(tmp_path / "cache")

    def resolve(package):
        if package.name == "example.root":
            return ResolvedPackage(
                name="example.root",
                version="1.0.0",
                source="fixture",
                path=str(tmp_path / "root.tgz"),
                cached=True,
                manifest=PackageManifest(
                    name="example.root",
                    version="1.0.0",
                    dependencies={"example.required": "2.0.0"},
                ),
            )
        raise PackageError("required dependency unavailable")

    monkeypatch.setattr(resolver, "resolve", resolve)

    with pytest.raises(PackageError, match="required dependency unavailable"):
        resolver.resolve_with_dependencies(
            [ValidatorConfig.load_dict({"packages": [{"name": "example.root", "version": "1.0.0"}]}).packages[0]]
        )


def test_conflicting_transitive_versions_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver = PackageResolver(tmp_path / "cache")
    manifests = {
        ("root.a", "1.0.0"): PackageManifest(
            "root.a", "1.0.0", ("4.0.1",), {"shared.dep": "1.0.0"}
        ),
        ("root.b", "1.0.0"): PackageManifest(
            "root.b", "1.0.0", ("4.0.1",), {"shared.dep": "2.0.0"}
        ),
        ("shared.dep", "1.0.0"): PackageManifest("shared.dep", "1.0.0", ("4.0.1",)),
        ("shared.dep", "2.0.0"): PackageManifest("shared.dep", "2.0.0", ("4.0.1",)),
    }

    def resolve(package: PackageConfig) -> ResolvedPackage:
        manifest = manifests[(package.name, package.version)]
        return ResolvedPackage(
            package.name,
            package.version,
            "fixture",
            "fixture",
            True,
            manifest,
            requested_version=package.version,
        )

    monkeypatch.setattr(resolver, "resolve", resolve)

    with pytest.raises(PackageError, match="conflicting versions"):
        resolver.resolve_with_dependencies(
            [PackageConfig("root.a", "1.0.0"), PackageConfig("root.b", "1.0.0")]
        )


def test_examples_dependency_is_not_silently_discarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver = PackageResolver(tmp_path / "cache")
    requested: list[str] = []

    def resolve(package: PackageConfig) -> ResolvedPackage:
        requested.append(package.name)
        dependencies = (
            {"hl7.fhir.r4.examples": "4.0.1"} if package.name == "example.root" else {}
        )
        return ResolvedPackage(
            package.name,
            package.version,
            "fixture",
            "fixture",
            True,
            PackageManifest(package.name, package.version, ("4.0.1",), dependencies),
            requested_version=package.version,
        )

    monkeypatch.setattr(resolver, "resolve", resolve)

    resolver.resolve_with_dependencies([PackageConfig("example.root", "1.0.0")])

    assert requested == ["example.root", "hl7.fhir.r4.examples"]


def test_latest_package_records_actual_manifest_version_and_checksum(tmp_path: Path) -> None:
    manifest = tmp_path / "package.json"
    manifest.write_text(
        json.dumps(
            {
                "name": "example.latest",
                "version": "1.2.3",
                "fhirVersions": ["4.0.1"],
            }
        ),
        encoding="utf-8",
    )
    archive = tmp_path / "example.latest.tgz"
    with tarfile.open(archive, "w:gz") as package:
        package.add(manifest, arcname="package/package.json")
    package_config = ValidatorConfig.load_dict(
        {
            "packages": [
                {"name": "example.latest", "version": "latest", "source": str(archive)}
            ]
        }
    ).packages[0]

    resolved = PackageResolver(tmp_path / "cache").resolve(package_config)

    assert resolved.version == "1.2.3"
    assert resolved.requested_version == "latest"
    assert resolved.sha256
    assert resolved.to_dict()["fhirVersions"] == ["4.0.1"]


def test_conformance_invalid_case_json(tmp_path: Path) -> None:
    case = tmp_path / "case.json"
    case.write_text("{bad", encoding="utf-8")
    with pytest.raises(ConformanceError, match="Invalid JSON in conformance case"):
        run_conformance_cases(case)


def test_conformance_missing_fixture(tmp_path: Path) -> None:
    case = tmp_path / "case.json"
    case.write_text(json.dumps({"fixturePath": "missing.json", "expected": "PASS"}), encoding="utf-8")
    with pytest.raises(ConformanceError, match="Conformance fixture not found"):
        run_conformance_cases(case)


def test_cli_reports_config_error(tmp_path: Path, capsys) -> None:
    config = tmp_path / "bad.json"
    config.write_text("{bad", encoding="utf-8")
    assert main(["validate-config", "-c", str(config)]) == 2
    assert "Invalid JSON in config file" in capsys.readouterr().out


def test_cli_reports_evidence_error(tmp_path: Path, capsys) -> None:
    assert main(["compare", str(tmp_path / "before"), str(tmp_path / "after")]) == 2
    assert "Evidence report not found" in capsys.readouterr().out

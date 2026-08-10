from __future__ import annotations

import importlib.metadata
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile


def test_pyproject_declares_package_metadata() -> None:
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "pyrofile-validator"' in pyproject
    assert "pyrofile_validator.__version__" in pyproject
    assert "fhir.resources" not in pyproject
    assert (root / "LICENSE").is_file()
    assert (root / "src" / "pyrofile_validator" / "py.typed").is_file()


def test_installed_distribution_exposes_entry_point() -> None:
    entry_points = importlib.metadata.entry_points(group="console_scripts")
    scripts = {entry.name: entry.value for entry in entry_points if entry.name == "pyrofile"}
    assert scripts["pyrofile"] == "pyrofile_validator.cli:main"


def test_wheel_builds_from_source_tree(tmp_path: Path) -> None:
    if shutil.which("python") is None:
        return
    root = Path(__file__).resolve().parents[1]
    dist_dir = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(dist_dir), str(root)],
        check=True,
        capture_output=True,
        text=True,
    )
    wheels = list(dist_dir.glob("pyrofile_validator-*.whl"))
    sdist = list(dist_dir.glob("pyrofile_validator-*.tar.gz"))
    assert wheels
    assert sdist
    with ZipFile(wheels[0]) as wheel:
        assert "pyrofile_validator/packs/r4-core-4.0.1.json" in wheel.namelist()

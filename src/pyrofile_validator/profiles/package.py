from __future__ import annotations

import json
import hashlib
import shutil
import tarfile
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from pyrofile_validator.config import PackageConfig
from pyrofile_validator.core.definitions import R4_RESOURCES
from pyrofile_validator.exceptions import PackageError
from pyrofile_validator.observability import get_logger

logger = get_logger("package")

R4_FHIR_VERSIONS = frozenset({"4.0", "4.0.0", "4.0.1", "R4"})


@dataclass(frozen=True)
class PackageManifest:
    name: str
    version: str
    fhir_versions: tuple[str, ...] = ()
    dependencies: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolvedPackage:
    name: str
    version: str
    source: str
    path: str
    cached: bool
    manifest: PackageManifest | None = None
    requested_version: str | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "version": self.version,
            "requestedVersion": self.requested_version or self.version,
            "source": self.source,
            "path": self.path,
            "cached": self.cached,
            "sha256": self.sha256,
        }
        if self.manifest:
            data["dependencies"] = self.manifest.dependencies
            data["fhirVersions"] = list(self.manifest.fhir_versions)
        return data


def parse_package_manifest(tgz_path: Path) -> PackageManifest | None:
    try:
        with tarfile.open(tgz_path, "r:gz") as archive:
            for member in archive.getmembers():
                if member.name in ("package/package.json", "package.json") and member.isfile():
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        continue
                    return _package_manifest(json.loads(extracted.read().decode("utf-8-sig")))
    except (tarfile.TarError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        pass
    return None


def validate_definition_sources(
    paths: Iterable[str], remote_sources: Iterable[str] = ()
) -> None:
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            raise PackageError(f"Definition source not found: {path}")
        if path.is_file() and path.suffix == ".tgz":
            _validate_package_archive(path, str(path))
        elif path.is_file():
            _validate_definition_file(path)
        elif path.is_dir():
            manifest_path = next(
                (
                    candidate
                    for candidate in (path / "package" / "package.json", path / "package.json")
                    if candidate.is_file()
                ),
                None,
            )
            if manifest_path is not None:
                manifest = _read_manifest_file(manifest_path)
                _ensure_r4_manifest(manifest, str(path))
            for candidate in sorted(path.rglob("*.json")):
                if candidate.name == "package.json":
                    continue
                _validate_definition_file(candidate, require_resource=False)
        else:
            raise PackageError(f"Unsupported definition source: {path}")

    for source in remote_sources:
        payload = _read_url(source, timeout=30)
        if payload is None:
            raise PackageError(f"Could not download required definition source {source}")
        try:
            resource = json.loads(payload.decode("utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            resource = None
        if isinstance(resource, dict) and isinstance(resource.get("resourceType"), str):
            _validate_definition_resource(resource, source)
            continue
        with tempfile.NamedTemporaryFile(suffix=".tgz") as temporary:
            temporary.write(payload)
            temporary.flush()
            _validate_package_archive(Path(temporary.name), source)


def _package_manifest(data: Any) -> PackageManifest | None:
    if not isinstance(data, dict):
        return None
    fhir_versions = data.get("fhirVersions", data.get("fhir-version-list", []))
    if isinstance(fhir_versions, str):
        fhir_versions = [fhir_versions]
    dependencies = data.get("dependencies", {})
    return PackageManifest(
        name=data.get("name", "") if isinstance(data.get("name"), str) else "",
        version=data.get("version", "") if isinstance(data.get("version"), str) else "",
        fhir_versions=(
            tuple(item for item in fhir_versions if isinstance(item, str))
            if isinstance(fhir_versions, list)
            else ()
        ),
        dependencies=(
            {
                str(name): str(version)
                for name, version in dependencies.items()
                if isinstance(name, str) and isinstance(version, str)
            }
            if isinstance(dependencies, dict)
            else {}
        ),
    )


def _read_manifest_file(path: Path) -> PackageManifest:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        raise PackageError(f"Invalid FHIR package manifest {path}: {exc}") from exc
    manifest = _package_manifest(data)
    if manifest is None:
        raise PackageError(f"Invalid FHIR package manifest {path}")
    return manifest


def _ensure_r4_manifest(manifest: PackageManifest, source: str) -> None:
    if not manifest.name or not manifest.version:
        raise PackageError(f"FHIR package {source} requires manifest name and version")
    if not manifest.fhir_versions:
        raise PackageError(f"FHIR package {source} requires fhirVersions identifying R4/4.0.1")
    unsupported = sorted(set(manifest.fhir_versions) - R4_FHIR_VERSIONS)
    if unsupported:
        raise PackageError(
            f"Package {source} targets FHIR {', '.join(unsupported)}, not R4/4.0.1"
        )


def _validate_package_archive(path: Path, source: str) -> None:
    manifest = parse_package_manifest(path)
    if manifest is None:
        raise PackageError(f"Definition source {source} does not contain a valid package.json")
    _ensure_r4_manifest(manifest, source)
    try:
        with tarfile.open(path, "r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile() or not member.name.endswith(".json"):
                    continue
                if member.name in {"package/package.json", "package.json"}:
                    continue
                if Path(member.name).name.startswith("._"):
                    continue
                extracted = archive.extractfile(member)
                if extracted is None:
                    continue
                try:
                    resource = json.loads(extracted.read().decode("utf-8-sig"))
                except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
                    raise PackageError(
                        f"Invalid JSON definition {member.name} in {source}: {exc}"
                    ) from exc
                if isinstance(resource, dict) and isinstance(resource.get("resourceType"), str):
                    _validate_definition_resource(resource, f"{source}:{member.name}")
    except (tarfile.TarError, OSError) as exc:
        raise PackageError(f"Invalid FHIR package archive {source}: {exc}") from exc


def _validate_definition_file(path: Path, *, require_resource: bool = True) -> None:
    if path.name.startswith("._"):
        return
    try:
        resource = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        raise PackageError(f"Invalid JSON definition source {path}: {exc}") from exc
    if not isinstance(resource, dict) or not isinstance(resource.get("resourceType"), str):
        if require_resource:
            raise PackageError(f"Definition source {path} is not a FHIR resource")
        return
    _validate_definition_resource(resource, str(path))


def _validate_definition_resource(resource: dict[str, Any], source: str) -> None:
    if resource.get("resourceType") != "StructureDefinition":
        return
    fhir_version = resource.get("fhirVersion")
    if isinstance(fhir_version, str) and fhir_version not in R4_FHIR_VERSIONS:
        raise PackageError(
            f"StructureDefinition source {source} targets FHIR {fhir_version}, not R4/4.0.1"
        )
    type_name = resource.get("type")
    canonical = resource.get("url")
    if (
        resource.get("kind") == "resource"
        and isinstance(type_name, str)
        and type_name not in R4_RESOURCES
        and isinstance(canonical, str)
        and canonical.startswith("http://hl7.org/fhir/StructureDefinition/")
    ):
        raise PackageError(
            f"StructureDefinition source {source} declares official non-R4 resource type {type_name}"
        )


class PackageResolver:
    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)

    def resolve_all(self, packages: Iterable[PackageConfig]) -> list[ResolvedPackage]:
        return [self.resolve(package) for package in packages]

    def resolve_with_dependencies(self, packages: Iterable[PackageConfig]) -> list[ResolvedPackage]:
        resolved_map: dict[str, ResolvedPackage] = {}
        queue = list(packages)
        while queue:
            package = queue.pop(0)
            if package.name in resolved_map:
                resolved = resolved_map[package.name]
                if package.version != "latest" and resolved.version != package.version:
                    raise PackageError(
                        f"Package {package.name} has conflicting versions "
                        f"{resolved.version!r} and {package.version!r}"
                    )
                continue
            resolved = self.resolve(package)
            resolved_map[package.name] = resolved
            if resolved.manifest:
                for dep_name, dep_version in resolved.manifest.dependencies.items():
                    queue.append(
                        PackageConfig(name=dep_name, version=dep_version, registry=package.registry)
                    )
        return _topological_sort(resolved_map)

    def resolve(self, package: PackageConfig) -> ResolvedPackage:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target = self.cache_dir / f"{package.name}-{package.version}.tgz"
        if target.exists():
            manifest = parse_package_manifest(target)
            return _resolved_package(package, target, True, manifest)
        source = package.source or _package_url(package)
        _copy_source(source, target)
        manifest = parse_package_manifest(target)
        return _resolved_package(package, target, False, manifest)


def _resolved_package(
    package: PackageConfig,
    target: Path,
    cached: bool,
    manifest: PackageManifest | None,
) -> ResolvedPackage:
    if manifest is None:
        raise PackageError(
            f"Package {package.name}#{package.version} does not contain a valid package.json"
        )
    if manifest.name and manifest.name.casefold() != package.name.casefold():
        raise PackageError(
            f"Package manifest name {manifest.name!r} does not match requested package {package.name!r}"
        )
    if package.version != "latest" and manifest.version and manifest.version != package.version:
        raise PackageError(
            f"Package {package.name} manifest version {manifest.version!r} does not match requested "
            f"version {package.version!r}"
        )
    _ensure_r4_manifest(manifest, f"{package.name}#{package.version}")
    actual_version = manifest.version or package.version
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return ResolvedPackage(
        name=package.name,
        version=actual_version,
        source=package.source or _package_url(package),
        path=str(target),
        cached=cached,
        manifest=manifest,
        requested_version=package.version,
        sha256=digest,
    )


def iter_package_resources(paths: Iterable[str], remote_sources: Iterable[str] = (), resource_types: set[str] | None = None) -> Iterable[dict[str, Any]]:
    for raw in paths:
        path = Path(raw)
        if path.suffix == ".tgz":
            yield from _iter_tgz(path, resource_types)
        elif path.is_file():
            yield from _iter_file(path, resource_types)
        elif path.is_dir():
            for file_path in sorted(path.rglob("*.json")):
                yield from _iter_file(file_path, resource_types)
    for source in remote_sources:
        payload = _read_url(source, timeout=30)
        if payload is None:
            raise PackageError(f"Could not download required definition source {source}")
        try:
            remote_resource = json.loads(payload.decode("utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            remote_resource = None
        if isinstance(remote_resource, dict) and isinstance(remote_resource.get("resourceType"), str):
            _validate_definition_resource(remote_resource, source)
            if _resource_type_matches(remote_resource, resource_types):
                yield remote_resource
            continue
        with tempfile.NamedTemporaryFile(suffix=".tgz") as tmp:
            tmp.write(payload)
            tmp.flush()
            _validate_package_archive(Path(tmp.name), source)
            yield from _iter_tgz(Path(tmp.name), resource_types)


def iter_structure_definitions(paths: Iterable[str], remote_sources: Iterable[str] = ()) -> Iterable[dict[str, Any]]:
    yield from iter_package_resources(paths, remote_sources, {"StructureDefinition"})


def _iter_file(path: Path, resource_types: set[str] | None = None) -> Iterable[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return
    if _resource_type_matches(data, resource_types):
        yield data


def _iter_tgz(path: Path, resource_types: set[str] | None = None) -> Iterable[dict[str, Any]]:
    try:
        archive = tarfile.open(path, "r:gz")
    except (tarfile.TarError, OSError):
        return
    with archive:
        for member in archive.getmembers():
            if not member.isfile() or not member.name.endswith(".json"):
                continue
            if Path(member.name).name.startswith("._"):
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            try:
                data = json.loads(extracted.read().decode("utf-8-sig"))
            except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                continue
            if _resource_type_matches(data, resource_types):
                yield data


def _topological_sort(resolved_map: dict[str, ResolvedPackage]) -> list[ResolvedPackage]:
    visited: set[str] = set()
    order: list[str] = []

    def visit(name: str) -> None:
        if name in visited or name not in resolved_map:
            return
        visited.add(name)
        pkg = resolved_map[name]
        if pkg.manifest:
            for dep_name in pkg.manifest.dependencies:
                visit(dep_name)
        order.append(name)

    for name in resolved_map:
        visit(name)
    return [resolved_map[name] for name in order]


def _package_url(package: PackageConfig) -> str:
    registry = package.registry.rstrip("/")
    return f"{registry}/{package.name}/{package.version}"


def _copy_source(source: str, target: Path) -> None:
    source_path = Path(source)
    if source_path.is_file():
        try:
            shutil.copyfile(source_path, target)
        except OSError as exc:
            raise PackageError(f"Could not copy package source {source_path} to {target}: {exc}") from exc
        return
    parsed = urlparse(source)
    if parsed.scheme in {"http", "https"}:
        payload = _read_url(source, timeout=60)
        if payload is None:
            raise PackageError(f"Could not download package source {source}")
        target.write_bytes(payload)
        return
    if parsed.scheme == "file":
        source_path = Path(parsed.path)
        if not source_path.is_file():
            raise PackageError(f"Package source file not found: {source_path}") from None
        try:
            shutil.copyfile(source_path, target)
        except OSError as exc:
            raise PackageError(f"Could not copy package source {source_path} to {target}: {exc}") from exc
        return
    if not parsed.scheme or (len(parsed.scheme) == 1 and source[1:3] in {":\\", ":/"}):
        raise PackageError(f"Package source not found: {source}")
    payload = _read_url(source, timeout=60)
    if payload is None:
        raise PackageError(f"Could not download package source {source}")
    target.write_bytes(payload)


def _read_url(source: str, timeout: int, attempts: int = 3) -> bytes | None:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            request = Request(
                source,
                headers={"Accept": "application/fhir+json, application/json, application/octet-stream"},
            )
            with urlopen(request, timeout=timeout) as response:  # noqa: S310 - caller-provided package/profile source.
                payload = response.read()
                return payload if isinstance(payload, bytes) else bytes(payload)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = exc
            if attempt < attempts - 1:
                logger.warning(
                    "package download retry",
                    extra={
                        "source": source,
                        "attempt": attempt + 1,
                        "max_attempts": attempts,
                        "error_type": type(exc).__name__,
                        "error_message": str(exc),
                    },
                )
                time.sleep(0.2 * (attempt + 1))
    if last_error is not None:
        return None
    return None


def _resource_type_matches(data: Any, resource_types: set[str] | None) -> bool:
    if not isinstance(data, dict):
        return False
    return resource_types is None or data.get("resourceType") in resource_types

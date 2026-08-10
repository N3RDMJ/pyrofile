from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from typing import Any, cast


@dataclass(frozen=True)
class ElementDef:
    types: tuple[str, ...]
    min: int = 0
    max: str = "1"
    required_binding: str | None = None
    extensible_binding: str | None = None
    target_types: tuple[str, ...] = ()
    modifier: bool = False
    choices: tuple[str, ...] = ()
    children: dict[str, "ElementDef"] | None = None


@dataclass(frozen=True)
class ResourceDef:
    required: tuple[str, ...] = ()
    elements: dict[str, ElementDef] = field(default_factory=dict)


COMMON_ELEMENTS: dict[str, ElementDef] = {
    "id": ElementDef(("id",)),
    "meta": ElementDef(("Meta",)),
    "implicitRules": ElementDef(("uri",)),
    "language": ElementDef(("code",)),
    "text": ElementDef(("Narrative",)),
    "contained": ElementDef(("Resource",), max="*"),
    "extension": ElementDef(("Extension",), max="*"),
    "modifierExtension": ElementDef(("Extension",), max="*", modifier=True),
}


_PYTHON_TYPES: dict[str, tuple[type, ...]] = {
    "boolean": (bool,),
    "integer": (int,),
    "positiveInt": (int,),
    "unsignedInt": (int,),
    "decimal": (int, float),
    "string": (str,),
    "markdown": (str,),
    "code": (str,),
    "id": (str,),
    "uri": (str,),
    "url": (str,),
    "canonical": (str,),
    "oid": (str,),
    "uuid": (str,),
    "date": (str,),
    "dateTime": (str,),
    "instant": (str,),
    "time": (str,),
    "base64Binary": (str,),
    "xhtml": (str,),
}


@lru_cache(maxsize=1)
def _core_snapshot() -> dict[str, Any]:
    resource = files("pyrofile_validator").joinpath("packs", "r4-core-4.0.1.json")
    loaded = cast(dict[str, Any], json.loads(resource.read_text(encoding="utf-8")))
    if loaded.get("schemaVersion") != "pyrofile.r4-core-snapshot.v1":
        raise RuntimeError("Unsupported bundled FHIR R4 core snapshot")
    package = loaded.get("package", {})
    if package.get("name") != "hl7.fhir.r4.core" or package.get("version") != "4.0.1":
        raise RuntimeError("Bundled core definitions are not hl7.fhir.r4.core#4.0.1")
    return loaded


def _element_from_dict(data: dict[str, Any]) -> ElementDef:
    children_data = data.get("children")
    children = (
        {name: _element_from_dict(child) for name, child in children_data.items()}
        if isinstance(children_data, dict)
        else None
    )
    return ElementDef(
        types=tuple(str(item) for item in data.get("types", [])),
        min=int(data.get("min", 0)),
        max=str(data.get("max", "1")),
        required_binding=data.get("requiredBinding") if isinstance(data.get("requiredBinding"), str) else None,
        extensible_binding=(
            data.get("extensibleBinding") if isinstance(data.get("extensibleBinding"), str) else None
        ),
        target_types=tuple(str(item) for item in data.get("targetTypes", [])),
        modifier=bool(data.get("modifier", False)),
        choices=tuple(str(item) for item in data.get("choices", [])),
        children=children,
    )


def _resource_from_dict(data: dict[str, Any]) -> ResourceDef:
    raw_elements = data.get("elements", {})
    elements = {
        name: _element_from_dict(element)
        for name, element in raw_elements.items()
        if isinstance(element, dict)
    }
    return ResourceDef(
        required=tuple(str(item) for item in data.get("required", [])),
        elements=elements,
    )


def _complex_python_types(element: ElementDef) -> tuple[type, ...]:
    if element.max == "*":
        return (list,)
    result: list[type] = []
    for code in element.types:
        result.extend(_PYTHON_TYPES.get(code, (dict,)))
    return tuple(dict.fromkeys(result))


_SNAPSHOT = _core_snapshot()
_SNAPSHOT_RESOURCE = files("pyrofile_validator").joinpath("packs", "r4-core-4.0.1.json")
R4_CORE_PACKAGE: dict[str, Any] = {
    **_SNAPSHOT["package"],
    "snapshotSha256": hashlib.sha256(_SNAPSHOT_RESOURCE.read_bytes()).hexdigest(),
}
R4_RESOURCES: dict[str, ResourceDef] = {
    name: _resource_from_dict(resource)
    for name, resource in _SNAPSHOT["resources"].items()
}
COMPLEX_TYPE_ELEMENTS: dict[str, dict[str, ElementDef]] = {
    name: {
        field_name: _element_from_dict(element)
        for field_name, element in elements.items()
    }
    for name, elements in _SNAPSHOT["complexTypes"].items()
}
COMPLEX_TYPE_FIELDS: dict[str, dict[str, tuple[type, ...]]] = {
    name: {
        field_name: _complex_python_types(element)
        for field_name, element in elements.items()
    }
    for name, elements in COMPLEX_TYPE_ELEMENTS.items()
}
VALUE_SETS: dict[str, set[str]] = {
    name: set(str(code) for code in codes)
    for name, codes in _SNAPSHOT["valueSets"].items()
}


def r4_resource_def(resource_type: str) -> ResourceDef | None:
    return R4_RESOURCES.get(resource_type)


def r4_all_resource_types() -> frozenset[str]:
    return frozenset(R4_RESOURCES)

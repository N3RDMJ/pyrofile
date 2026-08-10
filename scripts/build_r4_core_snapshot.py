"""Build Pyrofile's compact, offline FHIR R4 core definition snapshot.

The input must be the official ``hl7.fhir.r4.core#4.0.1`` NPM package with
the checksum recorded below. The generated JSON is committed so normal
validation never needs network access.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from pyrofile_validator.config import TerminologyConfig
from pyrofile_validator.core.definitions import ElementDef, ResourceDef
from pyrofile_validator.profiles.specification import SpecificationDefinitions
from pyrofile_validator.terminology.resolver import TerminologyResolver


CORE_PACKAGE = "hl7.fhir.r4.core"
CORE_VERSION = "4.0.1"
CORE_SOURCE = "https://packages.fhir.org/hl7.fhir.r4.core/4.0.1"
CORE_SHA256 = "ebd7731df7d36b5b7d39d5fb6c9d77b44bb7fe5742f1a2e87f164738c3289d44"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path, help="official hl7.fhir.r4.core#4.0.1 .tgz")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("src/pyrofile_validator/packs/r4-core-4.0.1.json"),
    )
    args = parser.parse_args()

    digest = hashlib.sha256(args.package.read_bytes()).hexdigest()
    if digest != CORE_SHA256:
        parser.error(f"unexpected core package SHA-256: {digest}")

    definitions = SpecificationDefinitions.load([str(args.package)], [])
    for resource_type in sorted(definitions._resource_structure_definitions):
        definitions.resource_def_for(resource_type)

    bindings: set[str] = set()
    for resource in definitions.resources.values():
        _collect_bindings(resource.elements, bindings)
    for elements in definitions.complex_type_elements.values():
        _collect_bindings(elements, bindings)

    terminology = TerminologyResolver(TerminologyConfig(mode="local"), [str(args.package)])
    value_sets: dict[str, list[str]] = {}
    for binding in sorted(bindings):
        canonical = binding.partition("|")[0]
        expanded = terminology._expanded_value_set(binding)
        if expanded is None:
            expanded = terminology._expanded_value_set(canonical)
        if expanded is not None:
            value_sets[binding] = sorted(expanded)
            value_sets.setdefault(canonical, sorted(expanded))

    payload = {
        "schemaVersion": "pyrofile.r4-core-snapshot.v1",
        "package": {
            "name": CORE_PACKAGE,
            "version": CORE_VERSION,
            "fhirVersion": CORE_VERSION,
            "source": CORE_SOURCE,
            "sha256": CORE_SHA256,
            "license": "CC0-1.0",
        },
        "resources": {
            name: _resource_to_dict(resource)
            for name, resource in sorted(definitions.resources.items())
        },
        "complexTypes": {
            name: {field: _element_to_dict(element) for field, element in sorted(elements.items())}
            for name, elements in sorted(definitions.complex_type_elements.items())
        },
        "valueSets": value_sets,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


def _collect_bindings(elements: dict[str, ElementDef], bindings: set[str]) -> None:
    for element in elements.values():
        if element.required_binding:
            bindings.add(element.required_binding)
        if element.extensible_binding:
            bindings.add(element.extensible_binding)
        if element.children:
            _collect_bindings(element.children, bindings)


def _resource_to_dict(resource: ResourceDef) -> dict[str, Any]:
    return {
        "required": list(resource.required),
        "elements": {
            name: _element_to_dict(element)
            for name, element in sorted(resource.elements.items())
        },
    }


def _element_to_dict(element: ElementDef) -> dict[str, Any]:
    data: dict[str, Any] = {"types": list(element.types)}
    if element.min:
        data["min"] = element.min
    if element.max != "1":
        data["max"] = element.max
    if element.required_binding:
        data["requiredBinding"] = element.required_binding
    if element.extensible_binding:
        data["extensibleBinding"] = element.extensible_binding
    if element.target_types:
        data["targetTypes"] = list(element.target_types)
    if element.modifier:
        data["modifier"] = True
    if element.choices:
        data["choices"] = list(element.choices)
    if element.children:
        data["children"] = {
            name: _element_to_dict(child)
            for name, child in sorted(element.children.items())
        }
    return data


if __name__ == "__main__":
    raise SystemExit(main())

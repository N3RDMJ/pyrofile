from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyrofile_validator import Validator
from pyrofile_validator.config import ValidatorConfig
from pyrofile_validator.exceptions import ConfigError
from pyrofile_validator.models import Status
from pyrofile_validator.profiles.loader import ProfileRegistry


def test_builtin_definitions_are_exact_r4_not_r4b() -> None:
    validator = Validator()

    citation = validator.validate_resource({"resourceType": "Citation", "status": "active"})
    patient = validator.validate_resource({"resourceType": "Patient", "gender": "female"})

    assert citation.status is Status.FAIL
    assert "resourceType.unknown" in {issue.code for issue in citation.errors}
    assert patient.definition_source["corePackage"]["name"] == "hl7.fhir.r4.core"
    assert patient.definition_source["corePackage"]["version"] == "4.0.1"
    assert patient.definition_source["corePackage"]["sha256"]


def test_public_validator_api_rejects_unsupported_fhir_version() -> None:
    with pytest.raises(ConfigError, match="Only FHIR R4/4.0.1"):
        Validator(ValidatorConfig(fhir_version="R5"))


def test_unresolved_terminology_is_explicitly_incomplete() -> None:
    report = Validator().validate_resource(
        {
            "resourceType": "Observation",
            "status": "final",
            "code": {
                "coding": [
                    {"system": "https://terminology.example.test/codes", "code": "unknown"}
                ]
            },
        }
    )

    assert report.status is Status.INCOMPLETE
    assert report.validation_complete is False
    assert report.to_dict()["validationComplete"] is False
    assert "terminology.unresolved" in {issue.code for issue in report.issues}
    assert report.resources[0].status is Status.INCOMPLETE
    assert report.to_dict()["summary"]["statusByResourceType"]["Observation"] == {
        "PASS": 0,
        "WARN": 0,
        "INCOMPLETE": 1,
        "FAIL": 0,
    }


def test_validator_configuration_cannot_change_after_initialization() -> None:
    original = ValidatorConfig()
    validator = Validator(original)

    original.fhir_version = "R5"
    assert validator.validate_resource({"resourceType": "Patient"}).fhir_version == "4.0.1"

    validator.config.fhir_version = "R5"
    with pytest.raises(ConfigError, match="changed after initialization"):
        validator.validate_resource({"resourceType": "Patient"})


def test_profile_registry_resolves_exact_canonical_version(tmp_path: Path) -> None:
    definitions = [
        {
            "resourceType": "StructureDefinition",
            "url": "http://example.test/Profile",
            "version": version,
            "type": "Patient",
            "kind": "resource",
            "derivation": "constraint",
            "differential": {
                "element": [
                    {"id": "Patient", "path": "Patient"},
                    {"id": "Patient.gender", "path": "Patient.gender", "min": minimum, "max": "1", "type": [{"code": "code"}]},
                ]
            },
        }
        for version, minimum in (("1", 0), ("2", 1))
    ]
    for definition in definitions:
        package = tmp_path / f"profile-{definition['version']}.json"
        package.write_text(json.dumps(definition), encoding="utf-8")
    registry = ProfileRegistry()
    registry.load_paths([str(tmp_path)])

    assert registry.get("http://example.test/Profile|1") is not None
    assert registry.get("http://example.test/Profile|1").version == "1"  # type: ignore[union-attr]
    assert registry.get("http://example.test/Profile|2").version == "2"  # type: ignore[union-attr]


def test_narrative_rejects_active_content_and_malformed_xhtml() -> None:
    validator = Validator()
    active = validator.validate_resource(
        {
            "resourceType": "Patient",
            "text": {
                "status": "generated",
                "div": '<div xmlns="http://www.w3.org/1999/xhtml"><script>alert(1)</script></div>',
            },
        }
    )
    malformed = validator.validate_resource(
        {
            "resourceType": "Patient",
            "text": {"status": "generated", "div": '<div xmlns="http://www.w3.org/1999/xhtml">broken'},
        }
    )
    assert "narrative.xhtml.element" in [issue.code for issue in active.errors]
    assert "narrative.xhtml.invalid" in [issue.code for issue in malformed.errors]


def test_narrative_allows_safe_inline_styles_but_rejects_event_handlers() -> None:
    validator = Validator()
    safe = validator.validate_resource(
        {
            "resourceType": "Patient",
            "text": {
                "status": "generated",
                "div": (
                    '<div xmlns="http://www.w3.org/1999/xhtml">'
                    '<span style="font-weight: bold">Safe narrative</span></div>'
                ),
            },
        }
    )
    unsafe = validator.validate_resource(
        {
            "resourceType": "Patient",
            "text": {
                "status": "generated",
                "div": (
                    '<div xmlns="http://www.w3.org/1999/xhtml">'
                    '<span onclick="alert(1)">Unsafe narrative</span></div>'
                ),
            },
        }
    )

    assert "narrative.xhtml.attribute" not in [issue.code for issue in safe.errors]
    assert "narrative.xhtml.attribute" in [issue.code for issue in unsafe.errors]


def test_questionnaire_response_is_checked_against_bundle_questionnaire() -> None:
    bundle = {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {
                "fullUrl": "http://example.test/Questionnaire/q1",
                "resource": {
                    "resourceType": "Questionnaire",
                    "id": "q1",
                    "url": "http://example.test/forms/intake",
                    "status": "active",
                    "item": [{"linkId": "name", "type": "string", "required": True}],
                },
            },
            {
                "fullUrl": "http://example.test/QuestionnaireResponse/r1",
                "resource": {
                    "resourceType": "QuestionnaireResponse",
                    "id": "r1",
                    "status": "completed",
                    "questionnaire": "http://example.test/forms/intake",
                    "item": [{"linkId": "name", "answer": [{"valueInteger": 3}]}],
                },
            },
        ],
    }
    report = Validator().validate_resource(bundle)
    assert "questionnaire.answer.type" in [issue.code for issue in report.errors]


def test_external_reference_resolver_is_same_origin_and_request_bounded() -> None:
    calls: list[str] = []

    def resolve(reference: str) -> dict[str, str]:
        calls.append(reference)
        return {"resourceType": "Patient", "id": "p1"}

    validator = Validator(
        external_reference_resolver=resolve,
        reference_origin="https://fhir.example.test/base",
        max_external_references=1,
    )
    report = validator.validate_resource(
        {
            "resourceType": "Observation",
            "status": "final",
            "code": {"text": "test"},
            "subject": {"reference": "https://fhir.example.test/Patient/p1"},
            "performer": [{"reference": "https://other.example/Practitioner/p1"}],
        }
    )
    assert calls == ["https://fhir.example.test/Patient/p1"]
    assert "reference.external.cross-origin" in [issue.code for issue in report.warnings]


def test_loaded_resource_definition_takes_precedence_over_builtin_fallback(tmp_path: Path) -> None:
    structure_definition = {
        "resourceType": "StructureDefinition",
        "url": "http://hl7.org/fhir/StructureDefinition/MedicationStatement",
        "type": "MedicationStatement",
        "kind": "resource",
        "derivation": "specialization",
        "snapshot": {
            "element": [
                {"id": "MedicationStatement", "path": "MedicationStatement"},
                {
                    "id": "MedicationStatement.dosage",
                    "path": "MedicationStatement.dosage",
                    "min": 0,
                    "max": "*",
                    "type": [{"code": "Dosage"}],
                },
            ]
        },
    }
    dosage_definition = {
        "resourceType": "StructureDefinition",
        "url": "http://hl7.org/fhir/StructureDefinition/Dosage",
        "type": "Dosage",
        "kind": "complex-type",
        "derivation": "specialization",
        "snapshot": {
            "element": [
                {"id": "Dosage", "path": "Dosage"},
                {
                    "id": "Dosage.text",
                    "path": "Dosage.text",
                    "min": 0,
                    "max": "1",
                    "type": [{"code": "string"}],
                },
            ]
        },
    }
    for index, definition in enumerate((structure_definition, dosage_definition)):
        (tmp_path / f"definition-{index}.json").write_text(json.dumps(definition), encoding="utf-8")

    validator = Validator(ValidatorConfig(local_package_paths=[str(tmp_path)]))
    report = validator.validate_resource(
        {"resourceType": "MedicationStatement", "dosage": [{"text": "Take once daily"}]}
    )

    assert not any(issue.code == "element.unknown" for issue in report.errors)


def test_element_has_value_invariant_accepts_content_and_rejects_empty_elements(tmp_path: Path) -> None:
    profile_url = "http://example.test/StructureDefinition/patient-element-content"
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
                    "id": "Patient.name",
                    "path": "Patient.name",
                    "min": 0,
                    "max": "*",
                    "type": [{"code": "HumanName"}],
                    "constraint": [
                        {
                            "key": "ele-1",
                            "severity": "error",
                            "expression": "hasValue() or (children().count() > id.count())",
                        }
                    ],
                },
            ]
        },
    }
    profile_path = tmp_path / "patient-element-content.json"
    profile_path.write_text(json.dumps(profile), encoding="utf-8")
    validator = Validator(
        ValidatorConfig(local_package_paths=[str(profile_path)], profiles={"Patient": [profile_url]})
    )

    valid = validator.validate_resource(
        {"resourceType": "Patient", "meta": {"profile": [profile_url]}, "name": [{"family": "Smith"}]}
    )
    invalid = validator.validate_resource(
        {"resourceType": "Patient", "meta": {"profile": [profile_url]}, "name": [{}]}
    )

    assert not any("invariant" in issue.code for issue in valid.errors)
    assert any(issue.code == "profile.element.invariant.ele-1" for issue in invalid.errors)


def test_fhirpath_resource_variable_is_available_to_profile_invariants(tmp_path: Path) -> None:
    profile_url = "http://example.test/StructureDefinition/bundle-request-rules"
    profile = {
        "resourceType": "StructureDefinition",
        "url": profile_url,
        "type": "Bundle",
        "kind": "resource",
        "derivation": "constraint",
        "differential": {
            "element": [
                {
                    "id": "Bundle",
                    "path": "Bundle",
                    "constraint": [
                        {
                            "key": "bdl-3",
                            "severity": "error",
                            "expression": (
                                "entry.all(request.exists() = (%resource.type = 'batch' or "
                                "%resource.type = 'transaction' or %resource.type = 'history'))"
                            ),
                        },
                        {
                            "key": "bdl-10",
                            "severity": "error",
                            "expression": "type = 'document' implies (timestamp.hasValue())",
                        },
                    ],
                }
            ]
        },
    }
    profile_path = tmp_path / "bundle-request-rules.json"
    profile_path.write_text(json.dumps(profile), encoding="utf-8")
    validator = Validator(
        ValidatorConfig(local_package_paths=[str(profile_path)], profiles={"Bundle": [profile_url]})
    )

    valid = validator.validate_resource(
        {
            "resourceType": "Bundle",
            "type": "collection",
            "meta": {"profile": [profile_url]},
            "entry": [{"resource": {"resourceType": "Patient"}}],
        }
    )
    invalid = validator.validate_resource(
        {
            "resourceType": "Bundle",
            "type": "batch",
            "meta": {"profile": [profile_url]},
            "entry": [{"resource": {"resourceType": "Patient"}}],
        }
    )
    invalid_document = validator.validate_resource(
        {
            "resourceType": "Bundle",
            "type": "document",
            "meta": {"profile": [profile_url]},
            "entry": [{"resource": {"resourceType": "Composition", "status": "final"}}],
        }
    )

    assert not any(issue.code.endswith("bdl-3") for issue in valid.errors)
    assert not any(issue.code.endswith("bdl-10") for issue in valid.errors)
    assert any(issue.code == "profile.invariant.bdl-3" for issue in invalid.errors)
    assert any(issue.code == "profile.invariant.bdl-10" for issue in invalid_document.errors)


def test_required_binding_validates_codes_carried_by_quantity_values(tmp_path: Path) -> None:
    profile_url = "http://example.test/StructureDefinition/observation-age"
    value_set_url = "http://example.test/ValueSet/age-units"
    profile = {
        "resourceType": "StructureDefinition",
        "url": profile_url,
        "type": "Observation",
        "kind": "resource",
        "derivation": "constraint",
        "differential": {
            "element": [
                {"id": "Observation", "path": "Observation"},
                {
                    "id": "Observation.value[x]",
                    "path": "Observation.value[x]",
                    "min": 1,
                    "max": "1",
                    "type": [{"code": "Quantity"}],
                    "binding": {"strength": "required", "valueSet": value_set_url},
                },
            ]
        },
    }
    value_set = {
        "resourceType": "ValueSet",
        "url": value_set_url,
        "expansion": {
            "contains": [
                {"system": "http://unitsofmeasure.org", "code": "a", "display": "year"}
            ]
        },
    }
    for name, resource in (("profile", profile), ("value-set", value_set)):
        (tmp_path / f"{name}.json").write_text(json.dumps(resource), encoding="utf-8")
    validator = Validator(
        ValidatorConfig(local_package_paths=[str(tmp_path)], profiles={"Observation": [profile_url]})
    )
    base = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"text": "Age"},
        "meta": {"profile": [profile_url]},
    }

    valid = validator.validate_resource(
        {**base, "valueQuantity": {"system": "http://unitsofmeasure.org", "code": "a", "value": 18}}
    )
    invalid = validator.validate_resource(
        {**base, "valueQuantity": {"system": "http://unitsofmeasure.org", "code": "m", "value": 18}}
    )

    assert not any("binding.required" in issue.code for issue in valid.errors)
    assert any("binding.required" in issue.code for issue in invalid.errors)


def test_structure_definition_fhir_type_extension_uses_logical_code_context(tmp_path: Path) -> None:
    extension_url = "http://hl7.org/fhir/StructureDefinition/structuredefinition-fhir-type"
    extension_definition = {
        "resourceType": "StructureDefinition",
        "url": extension_url,
        "type": "Extension",
        "kind": "complex-type",
        "derivation": "constraint",
        "context": [{"type": "element", "expression": "ElementDefinition.type.code"}],
        "differential": {
            "element": [
                {"id": "Extension", "path": "Extension", "min": 0, "max": "1"},
                {"id": "Extension.extension", "path": "Extension.extension", "max": "0"},
                {"id": "Extension.url", "path": "Extension.url", "fixedUri": extension_url},
                {
                    "id": "Extension.value[x]",
                    "path": "Extension.value[x]",
                    "min": 1,
                    "max": "1",
                    "type": [{"code": "url"}],
                },
            ]
        },
    }
    extension_path = tmp_path / "structuredefinition-fhir-type.json"
    extension_path.write_text(json.dumps(extension_definition), encoding="utf-8")
    validator = Validator(ValidatorConfig(local_package_paths=[str(extension_path)]))
    structure_definition = {
        "resourceType": "StructureDefinition",
        "url": "http://example.test/StructureDefinition/patient",
        "name": "PatientProfile",
        "status": "draft",
        "kind": "resource",
        "abstract": False,
        "type": "Patient",
        "baseDefinition": "http://hl7.org/fhir/StructureDefinition/Patient",
        "derivation": "constraint",
        "snapshot": {
            "element": [
                {
                    "id": "Patient.id",
                    "path": "Patient.id",
                    "type": [
                        {
                            "extension": [{"url": extension_url, "valueUrl": "id"}],
                            "code": "http://hl7.org/fhirpath/System.String",
                        }
                    ],
                }
            ]
        },
    }

    report = validator.validate_resource(structure_definition)

    assert not any(issue.code == "extension.context" for issue in report.errors)


def test_snomed_body_temperature_code_requires_the_magic_loinc_code(tmp_path: Path) -> None:
    body_temperature_url = "http://hl7.org/fhir/StructureDefinition/bodytemp"
    profile = {
        "resourceType": "StructureDefinition",
        "url": body_temperature_url,
        "type": "Observation",
        "kind": "resource",
        "derivation": "constraint",
        "differential": {
            "element": [
                {"id": "Observation", "path": "Observation"},
                {
                    "id": "Observation.code.coding",
                    "path": "Observation.code.coding",
                    "slicing": {
                        "discriminator": [{"type": "value", "path": "code"}],
                        "rules": "open",
                    },
                },
                {
                    "id": "Observation.code.coding:BodyTempCode",
                    "path": "Observation.code.coding",
                    "sliceName": "BodyTempCode",
                    "min": 1,
                    "max": "1",
                },
                {
                    "id": "Observation.code.coding:BodyTempCode.code",
                    "path": "Observation.code.coding.code",
                    "min": 1,
                    "max": "1",
                    "fixedCode": "8310-5",
                    "type": [{"code": "code"}],
                },
            ]
        },
    }
    profile_path = tmp_path / "body-temperature.json"
    profile_path.write_text(json.dumps(profile), encoding="utf-8")
    validator = Validator(ValidatorConfig(local_package_paths=[str(profile_path)]))
    base = {
        "resourceType": "Observation",
        "status": "final",
        "code": {
            "coding": [
                {"system": "http://snomed.info/sct", "code": "276885007"},
            ]
        },
    }

    invalid = validator.validate_resource(base)
    valid = validator.validate_resource(
        {
            **base,
            "code": {
                "coding": [
                    *base["code"]["coding"],
                    {"system": "http://loinc.org", "code": "8310-5"},
                ]
            },
        }
    )

    assert any(issue.code == "profile.vitalsigns.magic" for issue in invalid.errors)
    assert not any(issue.code == "profile.vitalsigns.magic" for issue in valid.errors)


def test_known_loinc_displays_are_checked_without_a_remote_terminology_server() -> None:
    validator = Validator()
    base = {
        "resourceType": "Observation",
        "status": "final",
        "code": {
            "coding": [
                {
                    "system": "http://loinc.org",
                    "code": "88123-5",
                    "display": (
                        "Within the past 12 months the food we bought just didn't last "
                        "and we didn't have money to get more"
                    ),
                }
            ]
        },
    }

    valid = validator.validate_resource(base)
    valid_inhaled_oxygen = validator.validate_resource(
        {
            "resourceType": "Observation",
            "status": "final",
            "code": {
                "coding": [
                    {
                        "system": "http://loinc.org",
                        "code": "3150-0",
                        "display": "Inhaled oxygen concentration",
                    }
                ]
            },
        }
    )
    invalid = validator.validate_resource(
        {
            **base,
            "code": {
                "coding": [
                    {
                        **base["code"]["coding"][0],
                        "display": (
                            "Within the past 12 months the food we bought just didn't last "
                            "and we didn't have money to get more [U.S. FSS]"
                        ),
                    }
                ]
            },
        }
    )

    assert not any(issue.code == "terminology.display" for issue in valid.errors)
    assert not any(issue.code == "terminology.display" for issue in valid_inhaled_oxygen.errors)
    assert any(issue.code == "terminology.display" for issue in invalid.errors)


def test_fhirpath_resolve_and_contained_reference_invariants(tmp_path: Path) -> None:
    bundle_profile_url = "http://example.test/StructureDefinition/bundle-device-resolves"
    patient_profile_url = "http://example.test/StructureDefinition/patient-contained-referenced"
    dom_3 = (
        "contained.where((('#'+id in (%resource.descendants().reference | "
        "%resource.descendants().as(canonical) | %resource.descendants().as(uri) | "
        "%resource.descendants().as(url))) or descendants().where(reference = '#').exists() "
        "or descendants().where(as(canonical) = '#').exists() or "
        "descendants().where(as(canonical) = '#').exists()).not()).trace('unmatched', id).empty()"
    )
    profiles = [
        {
            "resourceType": "StructureDefinition",
            "url": bundle_profile_url,
            "type": "Bundle",
            "kind": "resource",
            "derivation": "constraint",
            "differential": {
                "element": [
                    {
                        "id": "Bundle",
                        "path": "Bundle",
                        "constraint": [
                            {
                                "key": "bundle-observation-device-exists",
                                "severity": "error",
                                "expression": (
                                    "entry.resource.ofType(Observation).all(device.resolve().exists())"
                                ),
                            }
                        ],
                    }
                ]
            },
        },
        {
            "resourceType": "StructureDefinition",
            "url": patient_profile_url,
            "type": "Patient",
            "kind": "resource",
            "derivation": "constraint",
            "differential": {
                "element": [
                    {
                        "id": "Patient",
                        "path": "Patient",
                        "constraint": [{"key": "dom-3", "severity": "error", "expression": dom_3}],
                    }
                ]
            },
        },
    ]
    for index, profile in enumerate(profiles):
        (tmp_path / f"profile-{index}.json").write_text(json.dumps(profile), encoding="utf-8")
    validator = Validator(
        ValidatorConfig(
            local_package_paths=[str(tmp_path)],
            profiles={"Bundle": [bundle_profile_url], "Patient": [patient_profile_url]},
        )
    )
    observation = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"text": "Device-backed result"},
        "contained": [{"resourceType": "Device", "id": "device"}],
        "device": {"reference": "#device"},
    }
    valid_bundle = validator.validate_resource(
        {
            "resourceType": "Bundle",
            "type": "collection",
            "meta": {"profile": [bundle_profile_url]},
            "entry": [{"resource": observation}],
        }
    )
    invalid_bundle = validator.validate_resource(
        {
            "resourceType": "Bundle",
            "type": "collection",
            "meta": {"profile": [bundle_profile_url]},
            "entry": [{"resource": {**observation, "device": {"reference": "#missing"}}}],
        }
    )
    valid_patient = validator.validate_resource(
        {
            "resourceType": "Patient",
            "meta": {"profile": [patient_profile_url]},
            "contained": [{"resourceType": "Organization", "id": "org"}],
            "managingOrganization": {"reference": "#org"},
        }
    )
    invalid_patient = validator.validate_resource(
        {
            "resourceType": "Patient",
            "meta": {"profile": [patient_profile_url]},
            "contained": [{"resourceType": "Organization", "id": "org"}],
        }
    )

    assert not any("bundle-observation-device-exists" in issue.code for issue in valid_bundle.errors)
    assert any("bundle-observation-device-exists" in issue.code for issue in invalid_bundle.errors)
    assert not any(issue.code.endswith("dom-3") for issue in valid_patient.errors)
    assert any(issue.code == "profile.invariant.dom-3" for issue in invalid_patient.errors)

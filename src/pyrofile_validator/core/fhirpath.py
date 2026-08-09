from __future__ import annotations

from functools import lru_cache
import re
from typing import Any, Callable

from pyrofile_validator.core.util import get_path, has_path

_CHOICE_SUFFIXES = (
    "Quantity", "CodeableConcept", "String", "Boolean", "Integer", "DateTime",
    "Date", "Time", "Instant", "Period", "Range", "Ratio", "SampledData",
    "Age", "Duration", "Timing", "Annotation", "Attachment", "Identifier",
    "Reference", "Coding", "HumanName", "Address", "ContactPoint", "Money",
    "Count", "Distance", "Signature", "Dosage", "Decimal", "Uri", "Url",
    "Canonical", "Uuid", "Id", "Oid", "Markdown", "Base64Binary",
    "PositiveInt", "UnsignedInt", "Code",
)


def _augment_choice_types(data: Any) -> Any:
    if isinstance(data, dict):
        result = {k: _augment_choice_types(v) for k, v in data.items()}
        for key in list(data):
            for suffix in _CHOICE_SUFFIXES:
                if key.endswith(suffix) and len(key) > len(suffix) and key[0].islower():
                    base = key[: -len(suffix)]
                    if base not in result:
                        result[base] = result[key]
                    break
        return result
    if isinstance(data, list):
        return [_augment_choice_types(item) for item in data]
    return data


EXISTS_RE = re.compile(r"^([A-Za-z][A-Za-z0-9.]*)\.exists\(\)$")
EMPTY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9.]*)\.empty\(\)$")
EQUALS_RE = re.compile(r"^([A-Za-z][A-Za-z0-9.]*)\s*=\s*'([^']*)'$")
IMPLIES_RE = re.compile(r"^(.+)\s+implies\s+(.+)$")


ELEMENT_HAS_VALUE_EXPRESSION = "hasValue() or (children().count() > id.count())"
BUNDLE_DOCUMENT_TIMESTAMP_EXPRESSION = "type = 'document' implies (timestamp.hasValue())"
CONTAINED_REFERENCE_EXPRESSION = (
    "contained.where((('#'+id in (%resource.descendants().reference | "
    "%resource.descendants().as(canonical) | %resource.descendants().as(uri) | "
    "%resource.descendants().as(url))) or descendants().where(reference = '#').exists() "
    "or descendants().where(as(canonical) = '#').exists() or "
    "descendants().where(as(canonical) = '#').exists()).not()).trace('unmatched', id).empty()"
)


def evaluate(resource: Any, expression: str, *, root_resource: dict[str, Any] | None = None) -> bool | None:
    evaluating_root = root_resource is None or resource is root_resource
    augmented = _augment_choice_types(resource)
    augmented_root = _augment_choice_types(root_resource) if root_resource is not None else augmented
    _annotate_resolved_references(augmented_root)
    if evaluating_root:
        augmented = augmented_root
    backend_result = _evaluate_with_fhirpathpy(augmented, expression, augmented_root)
    if backend_result is not None:
        return backend_result
    return _evaluate_fallback(augmented, expression)


def select(resource: dict[str, Any], expression: str) -> list[Any]:
    """Evaluate a FHIRPath expression without coercing its collection to a boolean."""
    augmented = _augment_choice_types(resource)
    if _fhirpathpy_available():
        try:
            result = _compile(expression)(augmented, {"resource": augmented})
        except Exception as exc:
            raise ValueError(f"Unsupported or invalid FHIRPath expression {expression!r}") from exc
        return result if isinstance(result, list) else [result]
    value = get_path(augmented, _strip_resource_prefix(augmented, expression))
    if value is None:
        raise ValueError(f"FHIRPath selection requires the fhirpathpy dependency: {expression!r}")
    return value if isinstance(value, list) else [value]


def backend_name() -> str:
    return "fhirpathpy" if _fhirpathpy_available() else "fallback"


def _evaluate_with_fhirpathpy(resource: Any, expression: str, root_resource: Any) -> bool | None:
    if not _fhirpathpy_available():
        return None
    try:
        compiled = _compile(expression)
        result = compiled(resource, {"resource": root_resource})
    except Exception:
        return None
    return _coerce_result(result)


@lru_cache(maxsize=2048)
def _compile(expression: str) -> Callable[[dict[str, Any], dict[str, Any]], Any]:
    from fhirpathpy import compile as compile_fhirpath

    return compile_fhirpath(
        expression,
        options={
            "userInvocationTable": {
                "resolve": {"fn": _resolve_references, "arity": {0: []}},
            }
        },
    )


@lru_cache(maxsize=1)
def _fhirpathpy_available() -> bool:
    try:
        import fhirpathpy  # noqa: F401
    except ImportError:
        return False
    return True


def _coerce_result(result: Any) -> bool | None:
    if isinstance(result, list):
        if len(result) == 1 and isinstance(result[0], bool):
            return result[0]
        if len(result) == 0:
            return False
        return all(bool(item) for item in result)
    if isinstance(result, bool):
        return result
    return None


def _evaluate_fallback(resource: Any, expression: str) -> bool | None:
    expression = expression.strip()
    if expression == ELEMENT_HAS_VALUE_EXPRESSION:
        if not isinstance(resource, dict):
            return resource is not None
        return any(key != "id" for key in resource)
    if expression == BUNDLE_DOCUMENT_TIMESTAMP_EXPRESSION:
        if not isinstance(resource, dict):
            return None
        return resource.get("type") != "document" or resource.get("timestamp") not in (None, "")
    if expression == CONTAINED_REFERENCE_EXPRESSION:
        return _all_contained_resources_referenced(resource)
    if expression in {"true", "True"}:
        return True
    if expression in {"false", "False"}:
        return False
    implies = IMPLIES_RE.match(expression)
    if implies:
        left = _evaluate_fallback(resource, implies.group(1).strip())
        right = _evaluate_fallback(resource, implies.group(2).strip())
        if left is None or right is None:
            return None
        return (not left) or right
    if " or " in expression:
        values = [_evaluate_fallback(resource, part.strip()) for part in expression.split(" or ")]
        return None if any(value is None for value in values) else any(values)
    if " and " in expression:
        values = [_evaluate_fallback(resource, part.strip()) for part in expression.split(" and ")]
        return None if any(value is None for value in values) else all(values)
    exists = EXISTS_RE.match(expression)
    if exists:
        value = get_path(resource, _strip_resource_prefix(resource, exists.group(1)))
        return value not in (None, [], "")
    empty = EMPTY_RE.match(expression)
    if empty:
        value = get_path(resource, _strip_resource_prefix(resource, empty.group(1)))
        return value in (None, [], "")
    equals = EQUALS_RE.match(expression)
    if equals:
        return bool(get_path(resource, _strip_resource_prefix(resource, equals.group(1))) == equals.group(2))
    if re.match(r"^[A-Za-z][A-Za-z0-9.]*$", expression):
        return has_path(resource, _strip_resource_prefix(resource, expression))
    return None


def _strip_resource_prefix(resource: Any, path: str) -> str:
    resource_type = resource.get("resourceType") if isinstance(resource, dict) else None
    prefix = f"{resource_type}."
    if isinstance(resource_type, str) and path.startswith(prefix):
        return path[len(prefix) :]
    return path


def _resolve_references(inputs: list[Any]) -> list[Any]:
    return [
        value["_resolvedResource"]
        for value in inputs
        if isinstance(value, dict) and isinstance(value.get("_resolvedResource"), dict)
    ]


def _annotate_resolved_references(root: Any) -> None:
    if not isinstance(root, dict):
        return
    resource_index: dict[str, dict[str, Any]] = {}
    if root.get("resourceType") == "Bundle":
        for entry in root.get("entry", []):
            if not isinstance(entry, dict) or not isinstance(entry.get("resource"), dict):
                continue
            target = entry["resource"]
            full_url = entry.get("fullUrl")
            if isinstance(full_url, str):
                resource_index[full_url] = target
            resource_type = target.get("resourceType")
            resource_id = target.get("id")
            if isinstance(resource_type, str) and isinstance(resource_id, str):
                resource_index[f"{resource_type}/{resource_id}"] = target

    def visit(value: Any, owner: dict[str, Any] | None) -> None:
        if isinstance(value, list):
            for child in value:
                visit(child, owner)
            return
        if not isinstance(value, dict):
            return
        active_owner = value if isinstance(value.get("resourceType"), str) else owner
        reference = value.get("reference")
        if isinstance(reference, str):
            target: dict[str, Any] | None = None
            if reference.startswith("#") and active_owner is not None:
                target = next(
                    (
                        contained
                        for contained in active_owner.get("contained", [])
                        if isinstance(contained, dict) and f"#{contained.get('id')}" == reference
                    ),
                    None,
                )
            else:
                target = resource_index.get(reference) or resource_index.get(reference.split("/_history/", 1)[0])
            if target is not None:
                value["_resolvedResource"] = target
        for key, child in value.items():
            if key != "_resolvedResource":
                visit(child, active_owner)

    visit(root, root if isinstance(root.get("resourceType"), str) else None)


def _all_contained_resources_referenced(resource: Any) -> bool | None:
    if not isinstance(resource, dict):
        return None
    references: set[str] = set()

    def collect_references(value: Any) -> None:
        if isinstance(value, list):
            for child in value:
                collect_references(child)
        elif isinstance(value, dict):
            for key, child in value.items():
                if key in {"reference", "valueCanonical", "valueUri", "valueUrl"} and isinstance(child, str):
                    references.add(child)
                collect_references(child)

    collect_references(resource)

    def check(value: Any) -> bool:
        if isinstance(value, list):
            return all(check(child) for child in value)
        if not isinstance(value, dict):
            return True
        for contained in value.get("contained", []):
            if not isinstance(contained, dict):
                continue
            contained_id = contained.get("id")
            self_reference = "#" in {
                child
                for child in contained.values()
                if isinstance(child, str)
            }
            if isinstance(contained_id, str) and f"#{contained_id}" not in references and not self_reference:
                return False
        return all(check(child) for child in value.values())

    return check(resource)

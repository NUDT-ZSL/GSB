from __future__ import annotations

import copy
import re
from typing import Any

from jsonschema import Draft202012Validator

from .util import canonical_json, pointer_join

OPENAPI_ONLY_KEYS = {
    "deprecated",
    "discriminator",
    "example",
    "externalDocs",
    "nullable",
    "readOnly",
    "writeOnly",
    "xml",
}


def to_json_schema(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key in OPENAPI_ONLY_KEYS:
            continue
        if key in {"properties", "patternProperties"} and isinstance(value, dict):
            result[key] = {
                str(name): to_json_schema(child)
                for name, child in value.items()
            }
        elif key in {"items", "additionalProperties", "not"}:
            result[key] = to_json_schema(value)
        elif key in {"allOf", "oneOf", "anyOf", "prefixItems"} and isinstance(value, list):
            result[key] = [to_json_schema(child) for child in value]
        else:
            result[key] = copy.deepcopy(value)
    raw_type = result.get("type")
    if schema.get("nullable") is True:
        if isinstance(raw_type, str):
            result["type"] = [raw_type, "null"]
        elif isinstance(raw_type, list) and "null" not in raw_type:
            result["type"] = raw_type + ["null"]
    if result.get("exclusiveMinimum") is True:
        result.pop("exclusiveMinimum", None)
        if "minimum" in result:
            result["exclusiveMinimum"] = result.pop("minimum")
    if result.get("exclusiveMaximum") is True:
        result.pop("exclusiveMaximum", None)
        if "maximum" in result:
            result["exclusiveMaximum"] = result.pop("maximum")
    return result


def validation_errors(
    schema: Any,
    instance: Any,
    *,
    max_errors: int = 50,
) -> list[dict[str, Any]]:
    json_schema = to_json_schema(schema)
    if not isinstance(json_schema, (dict, bool)):
        return []
    validator = Draft202012Validator(json_schema)
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda error: (
            list(error.absolute_path),
            error.validator or "",
            error.message,
        ),
    )
    result: list[dict[str, Any]] = []
    expanded: list[dict[str, Any]] = []
    for error in errors:
        path = [str(item) for item in error.absolute_path]
        if error.validator == "required":
            missing_names = _missing_required_properties(error)
            for missing in missing_names:
                expanded.append(
                    {
                        "field_path": pointer_join("", *(path + [missing])),
                        "message": f"required property {missing!r} is missing",
                        "validator": "required",
                    }
                )
            if not missing_names:
                expanded.append(
                    {
                        "field_path": pointer_join("", *path),
                        "message": error.message,
                        "validator": error.validator or "",
                    }
                )
            continue
        if error.validator == "additionalProperties":
            unexpected = re.findall(r"'([^']+)'", error.message)
            if unexpected:
                for name in sorted(set(unexpected)):
                    expanded.append(
                        {
                            "field_path": pointer_join("", *(path + [name])),
                            "message": f"additional property {name!r} is not allowed",
                            "validator": "additionalProperties",
                        }
                    )
                continue
        expanded.append(
            {
                "field_path": pointer_join("", *path),
                "message": error.message,
                "validator": error.validator or "",
            }
        )
    for item in expanded[:max_errors]:
        result.append(item)
    return result


def _missing_required_properties(error: Any) -> list[str]:
    instance = error.instance if isinstance(error.instance, dict) else {}
    required = error.validator_value if isinstance(error.validator_value, list) else []
    missing = [
        name
        for name in required
        if isinstance(name, str) and name not in instance
    ]
    if missing:
        return sorted(missing)
    match = re.search(r"'([^']+)' is a required property", error.message)
    return [match.group(1)] if match else []


def is_valid(schema: Any, instance: Any) -> bool:
    return not validation_errors(schema, instance, max_errors=1)


def schema_digest(schema: Any) -> str:
    return canonical_json(to_json_schema(schema))

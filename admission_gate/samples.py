from __future__ import annotations

import copy
import re
from typing import Any
from urllib.parse import quote

from .util import canonical_json, pointer_parts, sorted_values


def generate_request_examples(
    consumer: dict[str, Any],
    extra_examples: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for operation in consumer.get("operations", []):
        samples.extend(_generated_samples_for_operation(consumer, operation))
    examples = list(consumer.get("_examples", [])) + list(extra_examples or [])
    for index, example in enumerate(examples):
        sample = _example_to_sample(consumer, example, index)
        if sample is not None:
            samples.append(sample)
    unique: dict[str, dict[str, Any]] = {}
    for sample in samples:
        unique[sample["sample_id"]] = sample
    return [unique[key] for key in sorted(unique)]


def _generated_samples_for_operation(
    consumer: dict[str, Any],
    operation: dict[str, Any],
) -> list[dict[str, Any]]:
    parameters = operation.get("parameters", [])
    body_schema = operation.get("_request_body_schema")
    body: Any = None
    if isinstance(body_schema, dict) and body_schema:
        body = _generate_value(body_schema, include_optional=False)
    elif operation.get("request_body", {}).get("fields"):
        body = _object_from_fields(operation["request_body"]["fields"])

    parameter_values: dict[str, dict[str, Any]] = {
        "path": {},
        "query": {},
        "header": {},
        "cookie": {},
    }
    for field in parameters:
        location = field["location"].split(".", 1)[-1]
        if location not in parameter_values:
            continue
        schema = field.get("schema", {})
        parameter_values[location][field["raw_name"]] = _generate_value(
            schema,
            include_optional=True,
        )

    base = _build_sample(
        consumer,
        operation,
        parameter_values,
        body,
        sample_id=f"generated/{_slug(operation['key'])}/base",
        source="generated",
    )
    samples = [base]
    enum_variants: list[tuple[str, str, str, Any]] = []
    boundary_variants: list[tuple[str, str, str, Any]] = []
    for field in operation.get("fields", []):
        location = field["location"]
        schema = field.get("schema", {})
        enum = schema.get("enum")
        if isinstance(enum, list):
            for value in enum:
                enum_variants.append((location, field["raw_path"], field["raw_name"], value))
        for label, value in _boundary_values(schema):
            boundary_variants.append((location, field["raw_path"], field["raw_name"], value))

    for location, raw_path, raw_name, value in enum_variants:
        parameter_copy = copy.deepcopy(parameter_values)
        body_copy = copy.deepcopy(body)
        if location.startswith("request.") and not location.endswith(".body"):
            parameter_location = location.split(".", 1)[-1]
            parameter_copy.setdefault(parameter_location, {})[raw_name] = value
        elif location == "request.body":
            body_copy = _set_raw_path(body_copy, raw_path, value)
        else:
            continue
        label = _slug(f"{canonical_json(value)}")
        samples.append(
            _build_sample(
                consumer,
                operation,
                parameter_copy,
                body_copy,
                sample_id=(
                    f"generated/{_slug(operation['key'])}/enum/"
                    f"{_slug(raw_path)}/{label}"
                ),
                source="generated",
            )
        )

    for location, raw_path, raw_name, value in boundary_variants:
        parameter_copy = copy.deepcopy(parameter_values)
        body_copy = copy.deepcopy(body)
        if location.startswith("request.") and not location.endswith(".body"):
            parameter_location = location.split(".", 1)[-1]
            parameter_copy.setdefault(parameter_location, {})[raw_name] = value
        elif location == "request.body":
            body_copy = _set_raw_path(body_copy, raw_path, value)
        else:
            continue
        label = _slug(f"{value}")
        samples.append(
            _build_sample(
                consumer,
                operation,
                parameter_copy,
                body_copy,
                sample_id=(
                    f"generated/{_slug(operation['key'])}/boundary/"
                    f"{_slug(raw_path)}/{label}"
                ),
                source="generated",
            )
        )

    response_status, response_fields = _first_response(operation)
    for field in response_fields:
        schema = field.get("schema", {})
        enum = schema.get("enum")
        if isinstance(enum, list):
            for value in enum:
                probe = {field["raw_path"]: value}
                samples.append(
                    _build_sample(
                        consumer,
                        operation,
                        copy.deepcopy(parameter_values),
                        copy.deepcopy(body),
                        sample_id=(
                            f"generated/{_slug(operation['key'])}/response-enum/"
                            f"{_slug(field['raw_path'])}/{_slug(canonical_json(value))}"
                        ),
                        source="generated",
                        expected_status=response_status,
                        response_probes=probe,
                    )
                )
        for label, value in _boundary_values(schema):
            probe = {field["raw_path"]: value}
            samples.append(
                _build_sample(
                    consumer,
                    operation,
                    copy.deepcopy(parameter_values),
                    copy.deepcopy(body),
                    sample_id=(
                        f"generated/{_slug(operation['key'])}/response-boundary/"
                        f"{_slug(field['raw_path'])}/{_slug(label)}"
                    ),
                    source="generated",
                    expected_status=response_status,
                    response_probes=probe,
                )
            )
    return samples


def _build_sample(
    consumer: dict[str, Any],
    operation: dict[str, Any],
    parameters: dict[str, dict[str, Any]],
    body: Any,
    *,
    sample_id: str,
    source: str,
    expected_status: str | None = None,
    response_probes: dict[str, Any] | None = None,
    strict_expected_response: Any = None,
) -> dict[str, Any]:
    path_values = parameters.get("path", {})

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = path_values.get(name, "sample")
        return quote(_stringify(value), safe="")

    concrete_path = re.sub(r"\{([^{}]+)\}", replace, operation["path"])
    status, _ = _first_response(operation)
    return {
        "body": body,
        "consumer": consumer["id"],
        "cookies": _sort_mapping(parameters.get("cookie", {})),
        "expected_status": str(expected_status or status or "200"),
        "headers": _sort_mapping(parameters.get("header", {})),
        "method": operation["method"],
        "operation": operation["key"],
        "path": concrete_path,
        "path_template": operation["path"],
        "query": _sort_mapping(parameters.get("query", {})),
        "response_probes": _sort_mapping(response_probes or {}),
        "sample_id": sample_id,
        "source": source,
        "strict_expected_response": strict_expected_response,
    }


def _example_to_sample(
    consumer: dict[str, Any],
    example: dict[str, Any],
    index: int,
) -> dict[str, Any] | None:
    operation_key = str(
        example.get("operation", example.get("operation_key", example.get("_key", "")))
    )
    operation = None
    for candidate in consumer.get("operations", []):
        if candidate["key"] == operation_key:
            operation = candidate
            break
    if operation is None:
        for candidate in consumer.get("operations", []):
            if candidate["path"] == example.get("path") and (
                not example.get("method")
                or candidate["method"] == str(example["method"]).upper()
            ):
                operation = candidate
                break
    if operation is None:
        return None

    raw_request = example.get("request", example)
    if not isinstance(raw_request, dict):
        return None
    body = raw_request.get("body", raw_request.get("json"))
    query = raw_request.get("query", raw_request.get("query_parameters", {}))
    headers = raw_request.get("headers", raw_request.get("header", {}))
    cookies = raw_request.get("cookies", raw_request.get("cookie", {}))
    path_values = raw_request.get("path_parameters", raw_request.get("path_params", {}))
    parameters = {
        "path": path_values if isinstance(path_values, dict) else {},
        "query": query if isinstance(query, dict) else {},
        "header": headers if isinstance(headers, dict) else {},
        "cookie": cookies if isinstance(cookies, dict) else {},
    }
    method = str(raw_request.get("method", operation["method"])).upper()
    path_template = str(raw_request.get("path_template", operation["path"]))
    path = str(raw_request.get("path", path_template))
    if path == path_template:
        sample_operation = dict(operation)
        sample_operation["path"] = path_template
        sample = _build_sample(
            consumer,
            sample_operation,
            parameters,
            body,
            sample_id=f"example/{_slug(str(example.get('name', index)))}",
            source=f"example:{example.get('name', index)}",
            expected_status=str(
                example.get(
                    "expected_status",
                    example.get("expected_response", {}).get("status", "")
                    if isinstance(example.get("expected_response"), dict)
                    else "",
                )
                or _first_response(operation)[0]
                or "200"
            ),
            response_probes=example.get("response_probes", {}),
        )
    else:
        sample = _build_sample(
            consumer,
            operation,
            parameters,
            body,
            sample_id=f"example/{_slug(str(example.get('name', index)))}",
            source=f"example:{example.get('name', index)}",
            expected_status=str(
                example.get(
                    "expected_status",
                    example.get("expected_response", {}).get("status", "")
                    if isinstance(example.get("expected_response"), dict)
                    else "",
                )
                or _first_response(operation)[0]
                or "200"
            ),
            response_probes=example.get("response_probes", {}),
        )
        sample["path"] = path
    sample["method"] = method
    expected_response = example.get("expected_response")
    if isinstance(expected_response, dict):
        sample["strict_expected_response"] = {
            "body": expected_response.get("body", expected_response.get("json")),
            "enabled": bool(
                expected_response.get(
                    "compare",
                    example.get("compare_expected_response", False),
                )
            ),
            "status": str(expected_response.get("status", "")),
        }
    return sample


def _generate_value(
    schema: Any,
    *,
    include_optional: bool = False,
    depth: int = 0,
) -> Any:
    if depth > 30 or not isinstance(schema, dict):
        return None
    if "const" in schema:
        return copy.deepcopy(schema["const"])
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return copy.deepcopy(sorted_values(enum)[0])
    if "default" in schema:
        return copy.deepcopy(schema["default"])
    if "example" in schema:
        return copy.deepcopy(schema["example"])
    examples = schema.get("examples")
    if isinstance(examples, list) and examples:
        return copy.deepcopy(examples[0])
    all_of = schema.get("allOf")
    if isinstance(all_of, list) and all_of:
        merged: Any = {}
        for branch in all_of:
            generated = _generate_value(
                branch,
                include_optional=include_optional,
                depth=depth + 1,
            )
            if isinstance(generated, dict) and isinstance(merged, dict):
                merged.update(generated)
            else:
                merged = generated
        if isinstance(merged, dict) and isinstance(schema.get("properties"), dict):
            for name, child in sorted(schema["properties"].items()):
                if name not in merged:
                    merged[name] = _generate_value(
                        child,
                        include_optional=include_optional,
                        depth=depth + 1,
                    )
        return merged
    for combiner in ("oneOf", "anyOf"):
        branches = schema.get(combiner)
        if isinstance(branches, list) and branches:
            return _generate_value(
                branches[0],
                include_optional=include_optional,
                depth=depth + 1,
            )
    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        types = [item for item in raw_type if item != "null"]
        raw_type = types[0] if types else "null"
    if raw_type is None:
        if "properties" in schema:
            raw_type = "object"
        elif "items" in schema:
            raw_type = "array"
        elif "minimum" in schema or "maximum" in schema:
            raw_type = "number"
        else:
            raw_type = "string"
    if raw_type == "object":
        result: dict[str, Any] = {}
        properties = schema.get("properties", {})
        required = set(schema.get("required", [])) if isinstance(schema.get("required"), list) else set()
        if isinstance(properties, dict):
            for name in sorted(properties):
                if name not in required and not include_optional:
                    continue
                result[name] = _generate_value(
                    properties[name],
                    include_optional=False,
                    depth=depth + 1,
                )
        return result
    if raw_type == "array":
        count = schema.get("minItems", 1)
        if not isinstance(count, int) or count < 0:
            count = 1
        max_items = schema.get("maxItems")
        if isinstance(max_items, int):
            count = min(count, max_items)
        if count == 0 and include_optional:
            count = 1 if not isinstance(max_items, int) or max_items > 0 else 0
        item_schema = schema.get("items", {"type": "string"})
        return [
            _generate_value(item_schema, depth=depth + 1)
            for _ in range(count)
        ]
    if raw_type == "integer":
        value = schema.get("minimum", 0)
        if not isinstance(value, int):
            value = 0
        if schema.get("exclusiveMinimum") is True:
            value += 1
        elif isinstance(schema.get("exclusiveMinimum"), (int, float)):
            value = int(schema["exclusiveMinimum"]) + 1
        return value
    if raw_type == "number":
        value = schema.get("minimum", 0.0)
        if not isinstance(value, (int, float)):
            value = 0.0
        if schema.get("exclusiveMinimum") is True:
            value += 1
        elif isinstance(schema.get("exclusiveMinimum"), (int, float)):
            value = float(schema["exclusiveMinimum"]) + 0.001
        return value
    if raw_type == "boolean":
        return True
    if raw_type == "null":
        return None
    value = schema.get("example")
    if isinstance(value, str):
        return value
    format_name = schema.get("format")
    if format_name == "date-time":
        return "2026-01-01T00:00:00Z"
    if format_name == "date":
        return "2026-01-01"
    if format_name == "uuid":
        return "00000000-0000-4000-8000-000000000000"
    if format_name == "email":
        return "contract@example.test"
    if format_name in {"uri", "url"}:
        return "https://example.test/contract"
    minimum = schema.get("minLength", 1)
    if not isinstance(minimum, int) or minimum < 0:
        minimum = 1
    if minimum == 0 and not include_optional:
        minimum = 1
    maximum = schema.get("maxLength")
    if isinstance(maximum, int):
        minimum = min(minimum, maximum)
    return "x" * minimum


def _object_from_fields(fields: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in fields:
        if not field.get("required"):
            continue
        result = _set_raw_path(
            result,
            field["raw_path"],
            _generate_value(field.get("schema", {})),
        )
    return result


def _set_raw_path(value: Any, raw_path: str, replacement: Any) -> Any:
    parts = pointer_parts(raw_path)
    if not parts:
        return replacement
    if not isinstance(value, (dict, list)):
        value = {}
    current = value
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        next_part = parts[index + 1] if not last else None
        if isinstance(current, list):
            if part == "*":
                if not current:
                    current.append(replacement if last else {})
                if last:
                    current[0] = replacement
                else:
                    current = current[0]
                continue
            position = int(part)
            while len(current) <= position:
                current.append({})
            if last:
                current[position] = replacement
            else:
                if not isinstance(current[position], (dict, list)):
                    current[position] = [] if next_part == "*" else {}
                current = current[position]
        else:
            if last:
                current[part] = replacement
            else:
                if part not in current or not isinstance(current[part], (dict, list)):
                    current[part] = [] if next_part == "*" else {}
                current = current[part]
    return value


def _boundary_values(schema: dict[str, Any]) -> list[tuple[str, Any]]:
    if not isinstance(schema, dict) or "enum" in schema:
        return []
    values: list[tuple[str, Any]] = []
    raw_type = schema.get("type")
    types = set(raw_type) if isinstance(raw_type, list) else {raw_type}
    if "integer" in types or "number" in types:
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        exclusive_minimum = schema.get("exclusiveMinimum")
        exclusive_maximum = schema.get("exclusiveMaximum")
        if isinstance(minimum, (int, float)):
            values.append(("minimum", minimum))
        if isinstance(maximum, (int, float)):
            values.append(("maximum", maximum))
        if isinstance(exclusive_minimum, (int, float)):
            values.append(
                (
                    "exclusive-minimum",
                    exclusive_minimum + (1 if "integer" in types else 0.001),
                )
            )
        if isinstance(exclusive_maximum, (int, float)):
            values.append(
                (
                    "exclusive-maximum",
                    exclusive_maximum - (1 if "integer" in types else 0.001),
                )
            )
    elif "string" in types:
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if isinstance(minimum, int):
            values.append(("min-length", "x" * minimum))
        if isinstance(maximum, int):
            values.append(("max-length", "x" * maximum))
    elif "array" in types:
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        item_schema = schema.get("items", {"type": "string"})
        if isinstance(minimum, int):
            values.append(
                ("min-items", [_generate_value(item_schema) for _ in range(minimum)])
            )
        if isinstance(maximum, int):
            values.append(
                ("max-items", [_generate_value(item_schema) for _ in range(maximum)])
            )
    return values


def _first_response(
    operation: dict[str, Any],
) -> tuple[str | None, list[dict[str, Any]]]:
    responses = operation.get("responses", {})
    if not isinstance(responses, dict) or not responses:
        return None, []
    statuses = sorted(responses)
    status = "200" if "200" in statuses else next(
        (item for item in statuses if str(item).startswith("2")),
        statuses[0],
    )
    response = responses.get(status, {})
    fields = response.get("fields", []) if isinstance(response, dict) else []
    return str(status), fields


def _sort_mapping(value: dict[str, Any]) -> dict[str, Any]:
    return {str(key): value[key] for key in sorted(value, key=str)}


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return str(value)


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value)
    return cleaned.strip("_")[:80] or "value"

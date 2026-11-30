from __future__ import annotations

import base64
import http.client
import json
from typing import Any
from urllib.parse import urlencode, urlsplit

from .jsonschema_utils import validation_errors
from .util import canonical_json, pointer_join


def run_contract_tests(
    consumers: list[dict[str, Any]],
    samples_by_consumer: dict[str, list[dict[str, Any]]],
    base_url: str,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    operations_by_consumer: dict[str, dict[str, dict[str, Any]]] = {}
    for consumer in consumers:
        operations_by_consumer[consumer["id"]] = {
            operation["key"]: operation for operation in consumer.get("operations", [])
        }
    for consumer in consumers:
        for sample in samples_by_consumer.get(consumer["id"], []):
            operation = operations_by_consumer[consumer["id"]].get(
                sample["operation"]
            )
            results.append(
                _execute_sample(
                    sample,
                    operation,
                    base_url,
                )
            )
    results.sort(
        key=lambda item: (
            item["consumer"],
            item["operation"],
            item["sample_id"],
        )
    )
    passed = sum(1 for item in results if item["passed"])
    return {
        "failed": len(results) - passed,
        "passed": passed,
        "results": results,
        "total": len(results),
    }


def _execute_sample(
    sample: dict[str, Any],
    operation: dict[str, Any] | None,
    base_url: str,
) -> dict[str, Any]:
    request_record = {
        "body": sample.get("body"),
        "cookies": sample.get("cookies", {}),
        "headers": sample.get("headers", {}),
        "method": sample["method"],
        "path": sample["path"],
        "query": sample.get("query", {}),
    }
    if operation is None:
        return {
            "consumer": sample["consumer"],
            "failures": [
                {
                    "field_path": "",
                    "message": "consumer operation is missing while executing sample",
                    "phase": "setup",
                }
            ],
            "operation": sample["operation"],
            "passed": False,
            "request": request_record,
            "response": {"body": None, "status": None},
            "sample_id": sample["sample_id"],
            "source": sample["source"],
        }

    headers = {
        str(key): _header_string(value)
        for key, value in sample.get("headers", {}).items()
    }
    probes = sample.get("response_probes") or {}
    if probes:
        encoded = base64.urlsafe_b64encode(
            canonical_json(probes).encode("utf-8")
        ).decode("ascii")
        headers["X-Contract-Probe"] = encoded
    cookie_values = sample.get("cookies", {})
    if isinstance(cookie_values, dict) and cookie_values:
        headers["Cookie"] = "; ".join(
            f"{key}={_header_string(value)}"
            for key, value in sorted(cookie_values.items())
        )
    body_bytes = None
    if sample.get("body") is not None:
        body_bytes = canonical_json(sample["body"]).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")

    query = sample.get("query", {})
    path = sample["path"]
    if isinstance(query, dict) and query:
        path += ("&" if "?" in path else "?") + urlencode(
            [(str(key), _header_string(value)) for key, value in sorted(query.items())],
            doseq=True,
        )

    try:
        status, response_headers, response_bytes = _http_request(
            base_url,
            sample["method"],
            path,
            headers,
            body_bytes,
        )
    except (OSError, http.client.HTTPException) as exc:
        return {
            "consumer": sample["consumer"],
            "failures": [
                {
                    "field_path": "",
                    "message": f"provider stub request failed: {type(exc).__name__}",
                    "phase": "execution",
                }
            ],
            "operation": sample["operation"],
            "passed": False,
            "request": request_record,
            "response": {"body": None, "headers": {}, "status": None},
            "sample_id": sample["sample_id"],
            "source": sample["source"],
        }

    try:
        response_body = (
            json.loads(response_bytes.decode("utf-8"))
            if response_bytes
            else None
        )
    except (UnicodeDecodeError, json.JSONDecodeError):
        response_body = response_bytes.decode("utf-8", errors="replace")

    failures: list[dict[str, Any]] = []
    expected_status = str(sample.get("expected_status", ""))
    if 200 <= status < 300:
        if expected_status and expected_status.isdigit() and int(expected_status) != status:
            failures.append(
                {
                    "field_path": "",
                    "message": (
                        f"provider returned status {status}, consumer expects "
                        f"{expected_status}"
                    ),
                    "phase": "status",
                }
            )
    else:
        failures.extend(
            _provider_error_failures(
                response_body,
                status,
                phase="response-probe" if probes else "request",
            )
        )

    if status >= 200 and status < 300:
        response_schema = _response_schema(operation, expected_status, status)
        if response_schema is not None:
            for error in validation_errors(response_schema, response_body):
                failures.append(
                    {
                        "field_path": error["field_path"],
                        "message": error["message"],
                        "phase": "response",
                        "validator": error.get("validator", ""),
                    }
                )
        strict = sample.get("strict_expected_response")
        if isinstance(strict, dict) and strict.get("enabled"):
            expected_body = strict.get("body")
            failures.extend(_strict_response_diff(expected_body, response_body))

    failures = _deduplicate_failures(failures)
    return {
        "consumer": sample["consumer"],
        "expected_status": expected_status,
        "failures": failures,
        "operation": sample["operation"],
        "passed": not failures,
        "request": request_record,
        "response": {
            "body": response_body,
            "headers": {
                key.lower(): value
                for key, value in sorted(response_headers.items())
                if key.lower() in {"content-type"}
            },
            "status": status,
        },
        "response_probes": probes,
        "sample_id": sample["sample_id"],
        "source": sample["source"],
    }


def _http_request(
    base_url: str,
    method: str,
    path: str,
    headers: dict[str, str],
    body: bytes | None,
) -> tuple[int, dict[str, str], bytes]:
    split = urlsplit(base_url)
    connection_type = (
        http.client.HTTPSConnection
        if split.scheme == "https"
        else http.client.HTTPConnection
    )
    connection = connection_type(split.hostname, split.port, timeout=10)
    try:
        target = path
        if split.path and split.path != "/":
            target = split.path.rstrip("/") + "/" + path.lstrip("/")
        connection.request(method, target, body=body, headers=headers)
        response = connection.getresponse()
        payload = response.read()
        response_headers = {key: value for key, value in response.getheaders()}
        return response.status, response_headers, payload
    finally:
        connection.close()


def _response_schema(
    operation: dict[str, Any],
    expected_status: str,
    actual_status: int,
) -> Any:
    schemas = operation.get("_response_schemas", {})
    for key in (
        expected_status,
        str(actual_status),
        "default",
    ):
        if key and key in schemas:
            return schemas[key]
    if not schemas:
        return None
    for key in sorted(schemas):
        if key.startswith("2"):
            return schemas[key]
    return None


def _provider_error_failures(
    body: Any,
    status: int,
    *,
    phase: str = "request",
) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    if isinstance(body, dict):
        raw_errors = body.get("field_errors", body.get("errors", []))
        if isinstance(raw_errors, list):
            for error in raw_errors:
                if isinstance(error, dict):
                    failures.append(
                        {
                            "field_path": str(
                                error.get(
                                    "field_path",
                                    error.get("path", ""),
                                )
                            ),
                            "message": str(error.get("message", "request rejected")),
                            "phase": phase,
                        }
                    )
    if not failures:
        failures.append(
            {
                "field_path": "",
                "message": f"provider stub rejected the request with status {status}",
                "phase": phase,
            }
        )
    return failures


def _strict_response_diff(expected: Any, actual: Any) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []

    def walk(expected_value: Any, actual_value: Any, path: list[str]) -> None:
        if isinstance(expected_value, dict):
            if not isinstance(actual_value, dict):
                failures.append(
                    {
                        "field_path": pointer_join("", *path),
                        "message": "response is not an object",
                        "phase": "expected-response",
                    }
                )
                return
            for key in sorted(expected_value):
                walk(expected_value[key], actual_value.get(key), path + [str(key)])
            return
        if isinstance(expected_value, list):
            if not isinstance(actual_value, list):
                failures.append(
                    {
                        "field_path": pointer_join("", *path),
                        "message": "response is not an array",
                        "phase": "expected-response",
                    }
                )
                return
            for index in range(max(len(expected_value), len(actual_value))):
                if index >= len(expected_value) or index >= len(actual_value):
                    failures.append(
                        {
                            "field_path": pointer_join("", *(path + [str(index)])),
                            "message": "response array length differs from the example",
                            "phase": "expected-response",
                        }
                    )
                else:
                    walk(
                        expected_value[index],
                        actual_value[index],
                        path + [str(index)],
                    )
            return
        if canonical_json(expected_value) != canonical_json(actual_value):
            failures.append(
                {
                    "field_path": pointer_join("", *path),
                    "message": (
                        f"response value {actual_value!r} does not match example "
                        f"{expected_value!r}"
                    ),
                    "phase": "expected-response",
                }
            )

    walk(expected, actual, [])
    return failures


def _deduplicate_failures(
    failures: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    for failure in failures:
        key = (
            str(failure.get("phase", "")),
            str(failure.get("field_path", "")),
            str(failure.get("message", "")),
        )
        unique[key] = {
            "field_path": key[1],
            "message": key[2],
            "phase": key[0],
        }
        if "validator" in failure:
            unique[key]["validator"] = failure["validator"]
    return [unique[key] for key in sorted(unique)]


def _header_string(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return canonical_json(value)
    return str(value)

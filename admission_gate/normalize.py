from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Iterable

from .errors import ErrorCollector
from .loader import RefResolver, load_structured_file
from .policy import CompatibilityPolicy
from .util import (
    enum_values,
    pointer_join,
    relative_path,
    sha256_files,
    type_set,
)

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
SCHEMA_CONSTRAINTS = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "format",
)


class FieldMapper:
    def __init__(self, data: Any = None):
        self.rules: list[dict[str, Any]] = []
        self.raw = data if isinstance(data, dict) else {}
        self._load(data or {})

    def _load(self, data: dict[str, Any]) -> None:
        raw_rules = data.get(
            "field_mappings",
            data.get("fields", data.get("mappings", [])),
        )
        candidates: list[dict[str, Any]] = []
        if isinstance(raw_rules, list):
            for item in raw_rules:
                if isinstance(item, dict):
                    candidates.append(dict(item))
                elif isinstance(item, list):
                    if len(item) >= 2:
                        candidates.append(
                            {"logical": item[0], "aliases": item[1:]}
                        )
        elif isinstance(raw_rules, dict):
            for key, value in raw_rules.items():
                if isinstance(value, str):
                    candidates.append({"logical": value, "aliases": [key]})
                elif isinstance(value, list):
                    candidates.append({"logical": key, "aliases": value})
                elif isinstance(value, dict):
                    rule = dict(value)
                    rule.setdefault("logical", key)
                    candidates.append(rule)

        for index, item in enumerate(candidates):
            aliases = item.get(
                "aliases",
                item.get("names", item.get("source_names", [])),
            )
            if isinstance(aliases, str):
                aliases = [aliases]
            logical = item.get(
                "logical",
                item.get("logical_name", item.get("target", item.get("name"))),
            )
            if not logical or not isinstance(aliases, list):
                continue
            locations = item.get("locations", item.get("location", ["*"]))
            if isinstance(locations, str):
                locations = [locations]
            normalized_aliases: list[tuple[str, ...]] = []
            for alias in aliases:
                if not isinstance(alias, str):
                    continue
                normalized_aliases.append(self._split_alias(alias))
            self.rules.append(
                {
                    "aliases": normalized_aliases,
                    "id": str(item.get("id", f"mapping-{index + 1}")),
                    "index": index,
                    "locations": [str(value) for value in locations],
                    "logical": str(logical).lstrip("/$."),
                    "operation": item.get("operation"),
                }
            )
        self.rules.sort(key=lambda item: (item["index"], item["id"]))

    def logicalize(
        self,
        segments: list[str],
        location: str,
        operation: str,
    ) -> tuple[list[str], dict[str, Any] | None]:
        best: tuple[int, dict[str, Any], list[str]] | None = None
        for rule in self.rules:
            if rule["operation"] and not self._matches(str(rule["operation"]), operation):
                continue
            if not any(self._matches(pattern, location) for pattern in rule["locations"]):
                continue
            for alias in rule["aliases"]:
                if list(alias) == segments:
                    mapped = rule["logical"].split("/")
                    return mapped, {
                        "id": rule["id"],
                        "index": rule["index"],
                        "matched_alias": "/".join(alias),
                        "mode": "full_path",
                    }
            if len(segments) == 1:
                for alias in rule["aliases"]:
                    if len(alias) == 1 and alias[0] == segments[0]:
                        mapped = rule["logical"].split("/")
                        candidate = (len(alias), rule, mapped)
                        if best is None or candidate[0] > best[0]:
                            best = candidate
            for index, segment in enumerate(segments):
                for alias in rule["aliases"]:
                    if len(alias) == 1 and alias[0] == segment:
                        mapped = list(segments)
                        mapped[index] = rule["logical"].split("/")[-1]
                        candidate = (1, rule, mapped)
                        if best is None or candidate[0] > best[0]:
                            best = candidate
        if best is not None:
            _, rule, mapped = best
            return mapped, {
                "id": rule["id"],
                "index": rule["index"],
                "matched_alias": segments[0] if len(segments) == 1 else None,
                "mode": "segment",
            }
        return list(segments), None

    def to_summary(self) -> dict[str, Any]:
        rules: list[dict[str, Any]] = []
        for rule in self.rules:
            rules.append(
                {
                    "aliases": ["/".join(alias) for alias in rule["aliases"]],
                    "id": rule["id"],
                    "locations": sorted(rule["locations"]),
                    "logical": rule["logical"],
                    "operation": rule["operation"],
                }
            )
        return {"rules": rules}

    @staticmethod
    def _split_alias(alias: str) -> tuple[str, ...]:
        value = alias.strip()
        if value.startswith("$."):
            value = value[2:]
            return tuple(part for part in value.split(".") if part)
        if value.startswith("/"):
            return tuple(
                part.replace("~1", "/").replace("~0", "~")
                for part in value[1:].split("/")
                if part
            )
        return tuple(part for part in re.split(r"[/.]", value) if part)

    @staticmethod
    def _matches(pattern: str, value: str) -> bool:
        return pattern in {"*", "any", "all"} or fnmatch.fnmatch(value, pattern)


class ContractParser:
    def __init__(
        self,
        contract_dir: Path,
        policy: CompatibilityPolicy,
        *,
        provider_path: Path | None = None,
        mappings_path: Path | None = None,
    ):
        self.root = contract_dir.resolve()
        self.policy = policy
        self.errors = ErrorCollector(self.root)
        self.resolver = RefResolver(self.errors)
        self.provider_path = provider_path
        self.mappings_path = mappings_path
        self._all_paths: list[Path] = []

    def parse(self) -> dict[str, Any]:
        if not self.root.exists() or not self.root.is_dir():
            self.errors.add(
                "CONTRACT_DIRECTORY_NOT_FOUND",
                f"contract directory does not exist: {self.root}",
                self.root,
            )
            return self._empty_model()

        self._all_paths = sorted(
            [
                path
                for path in self.root.rglob("*")
                if path.is_file() and path.suffix.lower() in {".yaml", ".yml", ".json"}
            ],
            key=lambda path: relative_path(path, self.root),
        )
        provider_path = self._find_provider()
        mapping_path = self._find_mappings()
        mapper = FieldMapper()
        if mapping_path is not None:
            mapping_data = load_structured_file(mapping_path, self.errors)
            mapper = FieldMapper(mapping_data)

        if provider_path is None:
            self.errors.add(
                "PROVIDER_CONTRACT_NOT_FOUND",
                "no OpenAPI provider document was found in the contract directory",
                self.root,
            )
            return self._empty_model(mapper)

        provider = self._parse_provider(provider_path, mapper)
        consumers = self._parse_consumers(provider_path, mapping_path, mapper)
        if not consumers:
            self.errors.add(
                "CONSUMER_CONTRACT_NOT_FOUND",
                "no consumer expected contracts were found in the contract directory",
                self.root,
            )

        used_paths = [provider_path]
        if mapping_path:
            used_paths.append(mapping_path)
        used_paths.extend(
            self.root / consumer["_file"] for consumer in consumers
        )
        used_paths.extend(self.resolver.loaded_files)
        return {
            "contract_dir": self.root.as_posix(),
            "contract_digest": sha256_files(
                [path for path in used_paths if path.exists()]
            ),
            "errors": self.errors.to_list(),
            "mappings": mapper.to_summary(),
            "mappings_file": (
                relative_path(mapping_path, self.root) if mapping_path else None
            ),
            "provider": provider,
            "consumers": consumers,
        }

    def _find_provider(self) -> Path | None:
        if self.provider_path is not None:
            path = self.provider_path
            if not path.is_absolute():
                path = (self.root / path).resolve()
            if not path.exists():
                self.errors.add(
                    "PROVIDER_CONTRACT_NOT_FOUND",
                    f"provider contract does not exist: {path}",
                    path,
                )
                return None
            return path

        preferred_names = {
            "openapi.yaml",
            "openapi.yml",
            "openapi.json",
            "provider.yaml",
            "provider.yml",
            "provider.json",
        }
        preferred = [
            path for path in self._all_paths if path.name.lower() in preferred_names
        ]
        candidates = preferred + [
            path for path in self._all_paths if path not in preferred
        ]
        for path in candidates:
            try:
                data = load_structured_file(path, self.errors)
            except Exception:
                continue
            if isinstance(data, dict) and (
                "openapi" in data
                or "swagger" in data
                or ("info" in data and "paths" in data)
            ):
                return path
        return None

    def _find_mappings(self) -> Path | None:
        if self.mappings_path is not None:
            path = self.mappings_path
            if not path.is_absolute():
                path = (self.root / path).resolve()
            return path
        preferred_names = {
            "mappings.yaml",
            "mappings.yml",
            "mappings.json",
            "field-mappings.yaml",
            "field-mappings.yml",
            "field-mappings.json",
        }
        for path in self._all_paths:
            if path.name.lower() in preferred_names:
                return path
        return None

    def _parse_provider(self, path: Path, mapper: FieldMapper) -> dict[str, Any]:
        try:
            document = load_structured_file(path, self.errors)
        except Exception:
            return self._empty_provider(path)
        if not isinstance(document, dict):
            self.errors.add(
                "INVALID_OPENAPI",
                "OpenAPI document root must be an object",
                path,
                "",
            )
            return self._empty_provider(path)
        version = document.get("openapi", document.get("swagger"))
        info = document.get("info") if isinstance(document.get("info"), dict) else {}
        paths = document.get("paths")
        if not isinstance(paths, dict) or not paths:
            self.errors.add(
                "MISSING_PATHS",
                "OpenAPI document must contain a non-empty paths object",
                path,
                "/paths",
            )
            return self._empty_provider(path, document)

        operations: list[dict[str, Any]] = []
        for route in sorted(paths, key=str):
            route_pointer = pointer_join("/paths", route)
            path_item = paths[route]
            if not isinstance(route, str) or not route.startswith("/"):
                self.errors.add(
                    "INVALID_PATH",
                    "OpenAPI paths must begin with '/'",
                    path,
                    route_pointer,
                )
                continue
            resolved_path = self.resolver.resolve_schema(
                path_item,
                path,
                route_pointer,
            )
            if resolved_path is None:
                continue
            item_file, item, item_pointer, _ = resolved_path
            if not isinstance(item, dict):
                self.errors.add(
                    "INVALID_PATH_ITEM",
                    "path item must be an object",
                    item_file,
                    item_pointer,
                )
                continue
            path_parameters = self._merge_parameters(
                item.get("parameters"),
                item_file,
                pointer_join(item_pointer, "parameters"),
            )
            operation_count = 0
            for method in HTTP_METHODS:
                if method not in item:
                    continue
                operation_count += 1
                op_pointer = pointer_join(route_pointer, method)
                op = item[method]
                if not isinstance(op, dict):
                    self.errors.add(
                        "INVALID_OPERATION",
                        "operation must be an object",
                        path,
                        op_pointer,
                    )
                    continue
                parameters = self._merge_parameters(
                    op.get("parameters"),
                    path,
                    pointer_join(op_pointer, "parameters"),
                    path_parameters,
                )
                operation_key = f"{method.upper()} {route}"
                fields = self._parameter_fields(
                    parameters,
                    mapper,
                    operation_key,
                )
                request_body = self._parse_request_body(
                    op.get("requestBody"),
                    path,
                    pointer_join(op_pointer, "requestBody"),
                    mapper,
                    operation_key,
                )
                fields.extend(request_body["fields"])
                responses = self._parse_responses(
                    op.get("responses"),
                    path,
                    pointer_join(op_pointer, "responses"),
                    mapper,
                    operation_key,
                )
                for response in responses.values():
                    fields.extend(response["fields"])
                fields = self._deduplicate_fields(fields)
                operations.append(
                    {
                        "_request_body_schema": request_body.get("_schema"),
                        "_request_body_schema_file": request_body.get("_schema_file"),
                        "_request_body_schema_pointer": request_body.get(
                            "_schema_pointer"
                        ),
                        "_request_body_content_type": request_body.get(
                            "content_type"
                        ),
                        "_request_body_required": request_body.get("required", False),
                        "_response_schema_pointers": {
                            status: response.get("_schema_pointer")
                            for status, response in responses.items()
                        },
                        "_response_schema_files": {
                            status: response.get("_schema_file")
                            for status, response in responses.items()
                        },
                        "_response_schemas": {
                            status: response.get("_schema")
                            for status, response in responses.items()
                        },
                        "fields": fields,
                        "key": operation_key,
                        "method": method.upper(),
                        "parameters": self._deduplicate_fields(
                            [
                                field
                                for field in fields
                                if field["location"].startswith("request.")
                                and not field["location"].endswith(".body")
                            ]
                        ),
                        "path": route,
                        "request_body": {
                            "content_type": request_body.get("content_type"),
                            "fields": request_body["fields"],
                            "required": request_body.get("required", False),
                        },
                        "responses": {
                            status: {
                                "fields": response["fields"],
                                "media_type": response.get("media_type"),
                            }
                            for status, response in sorted(responses.items())
                        },
                        "source": {
                            "file": relative_path(path, self.root),
                            "pointer": op_pointer,
                        },
                    }
                )
            if operation_count == 0:
                self.errors.add(
                    "MISSING_OPERATION",
                    "path item does not declare an HTTP operation",
                    path,
                    route_pointer,
                )

        if not operations:
            self.errors.add(
                "MISSING_OPERATION",
                "OpenAPI document does not contain any usable operations",
                path,
                "/paths",
            )
        operations.sort(key=lambda operation: operation["key"])
        return {
            "_file": relative_path(path, self.root),
            "operations": operations,
            "source": relative_path(path, self.root),
            "title": str(info.get("title", "")),
            "version": str(info.get("version", version or "")),
        }

    def _parse_consumers(
        self,
        provider_path: Path,
        mapping_path: Path | None,
        mapper: FieldMapper,
    ) -> list[dict[str, Any]]:
        excluded = {provider_path.resolve()}
        if mapping_path is not None:
            excluded.add(mapping_path.resolve())
        consumers: list[dict[str, Any]] = []
        for path in self._all_paths:
            if path.resolve() in excluded:
                continue
            try:
                document = load_structured_file(path, self.errors)
            except Exception:
                continue
            if not isinstance(document, dict):
                continue
            if "openapi" in document or "swagger" in document:
                continue
            if not (
                "operations" in document
                or "consumer" in document
                or "consumer_id" in document
                or "expected_contract" in document
            ):
                continue
            if "field_mappings" in document and "operations" not in document:
                continue
            if "examples" in document and "operations" not in document:
                continue
            consumer = self._parse_consumer(path, document, mapper)
            if consumer is not None:
                consumers.append(consumer)
        consumers.sort(key=lambda item: item["id"])
        return consumers

    def _parse_consumer(
        self,
        path: Path,
        document: dict[str, Any],
        mapper: FieldMapper,
    ) -> dict[str, Any] | None:
        consumer_value = document.get("consumer")
        metadata = consumer_value
        if not isinstance(metadata, dict):
            metadata = document
        contract_body = document.get("expected_contract")
        if not isinstance(contract_body, dict):
            contract_body = document
        consumer_id = str(
            metadata.get(
                "id",
                metadata.get(
                    "consumer_id",
                    document.get(
                        "consumer_id",
                        consumer_value
                        if isinstance(consumer_value, str)
                        else path.stem,
                    ),
                ),
            )
        )
        tier = str(
            metadata.get(
                "tier",
                metadata.get(
                    "consumer_tier",
                    document.get(
                        "consumer_tier",
                        document.get(
                            "tier",
                            metadata.get("criticality", "standard"),
                        ),
                    ),
                ),
            )
        ).lower()
        raw_operations = contract_body.get(
            "operations",
            contract_body.get("paths", document.get("operations", document.get("paths"))),
        )
        operations: list[dict[str, Any]] = []
        if isinstance(raw_operations, dict):
            if any(
                isinstance(value, dict)
                and any(method in value for method in HTTP_METHODS)
                for value in raw_operations.values()
            ):
                expanded: list[dict[str, Any]] = []
                for route, path_item in sorted(
                    raw_operations.items(),
                    key=lambda item: str(item[0]),
                ):
                    if not isinstance(path_item, dict):
                        continue
                    inherited_parameters = path_item.get("parameters", [])
                    for method in HTTP_METHODS:
                        if method not in path_item:
                            continue
                        operation = dict(path_item[method])
                        operation.setdefault("path", str(route))
                        operation.setdefault("method", method.upper())
                        if inherited_parameters and "parameters" not in operation:
                            operation["parameters"] = inherited_parameters
                        operation.setdefault(
                            "_pointer",
                            pointer_join(
                                "/operations",
                                str(route),
                                method,
                            ),
                        )
                        expanded.append(operation)
                raw_operations = expanded
        if isinstance(raw_operations, dict):
            for key, value in sorted(raw_operations.items(), key=lambda item: str(item[0])):
                if not isinstance(value, dict):
                    self.errors.add(
                        "INVALID_OPERATION",
                        "consumer operation must be an object",
                        path,
                        pointer_join("/operations", str(key)),
                    )
                    continue
                operation = dict(value)
                operation.setdefault("_key", str(key))
                operation.setdefault(
                    "_pointer",
                    pointer_join("/operations", str(key)),
                )
                operations.append(operation)
        elif isinstance(raw_operations, list):
            for index, value in enumerate(raw_operations):
                if not isinstance(value, dict):
                    self.errors.add(
                        "INVALID_OPERATION",
                        "consumer operation must be an object",
                        path,
                        pointer_join("/operations", index),
                    )
                    continue
                operations.append(dict(value))
        elif raw_operations is None:
            self.errors.add(
                "MISSING_OPERATIONS",
                "consumer contract must declare operations",
                path,
                "/operations",
            )
            return None
        else:
            self.errors.add(
                "INVALID_OPERATIONS",
                "consumer operations must be a list or object",
                path,
                "/operations",
            )
            return None

        normalized_operations: list[dict[str, Any]] = []
        for index, operation in enumerate(operations):
            normalized = self._normalize_consumer_operation(
                path,
                operation,
                index,
                mapper,
            )
            if normalized is not None:
                normalized_operations.append(normalized)
        normalized_operations.sort(key=lambda operation: operation["key"])
        if not normalized_operations:
            self.errors.add(
                "MISSING_OPERATION",
                "consumer contract does not contain a usable operation",
                path,
                "/operations",
            )

        examples = self._extract_consumer_examples(contract_body)
        if contract_body is not document:
            examples = self._extract_consumer_examples(document) + examples
        return {
            "_file": relative_path(path, self.root),
            "_examples": examples,
            "id": consumer_id,
            "operations": normalized_operations,
            "source": relative_path(path, self.root),
            "tier": tier,
            "version": str(metadata.get("version", document.get("version", ""))),
        }

    def _normalize_consumer_operation(
        self,
        path: Path,
        operation: dict[str, Any],
        index: int,
        mapper: FieldMapper,
    ) -> dict[str, Any] | None:
        base_pointer = str(
            operation.get("_pointer", pointer_join("/operations", index))
        )
        key_hint = str(operation.get("_key", ""))
        path_value = operation.get("path", operation.get("endpoint"))
        method_value = operation.get("method", operation.get("http_method"))
        if (not path_value or not method_value) and key_hint:
            match = re.match(r"^\s*([A-Za-z]+)\s+(/\S*)\s*$", key_hint)
            if match:
                method_value = method_value or match.group(1)
                path_value = path_value or match.group(2)
        if not isinstance(path_value, str) or not path_value:
            self.errors.add(
                "MISSING_PATH",
                "consumer operation is missing its path",
                path,
                pointer_join(base_pointer, "path"),
            )
            return None
        if not path_value.startswith("/"):
            self.errors.add(
                "INVALID_PATH",
                "consumer operation path must begin with '/'",
                path,
                pointer_join(base_pointer, "path"),
            )
            return None
        if not isinstance(method_value, str) or method_value.lower() not in HTTP_METHODS:
            self.errors.add(
                "INVALID_METHOD",
                "consumer operation has an unsupported HTTP method",
                path,
                pointer_join(base_pointer, "method"),
            )
            return None
        method = method_value.upper()
        operation_key = f"{method} {path_value}"

        request = operation.get("request", operation.get("requestBody", {}))
        if not isinstance(request, dict):
            request = {}
        raw_parameters = request.get(
            "parameters",
            operation.get("parameters", []),
        )
        parameters = self._consumer_parameters(
            raw_parameters,
            request,
            path,
            pointer_join(base_pointer, "request"),
        )
        fields = self._parameter_fields(parameters, mapper, operation_key)
        body_node, body_pointer = self._consumer_body_node(
            request,
            operation,
            path,
            base_pointer,
        )
        request_body = {
            "content_type": None,
            "fields": [],
            "required": bool(
                request.get("required", operation.get("requestBody", {}).get("required", False))
                if isinstance(operation.get("requestBody"), dict)
                else request.get("required", False)
            ),
            "_schema": None,
        }
        if body_node is not None:
            request_body = self._parse_body_schema(
                body_node,
                path,
                body_pointer,
                mapper,
                operation_key,
                location="request.body",
                required=bool(request.get("required", False)),
                content_type=request.get("content_type"),
            )
            fields.extend(request_body["fields"])

        responses: dict[str, dict[str, Any]] = {}
        raw_responses = operation.get("responses", operation.get("response"))
        if raw_responses is not None:
            responses = self._parse_consumer_responses(
                raw_responses,
                path,
                pointer_join(base_pointer, "responses"),
                mapper,
                operation_key,
            )
            for response in responses.values():
                fields.extend(response["fields"])

        fields = self._deduplicate_fields(fields)
        return {
            "_request_body_schema": request_body.get("_schema"),
            "_request_body_schema_file": request_body.get("_schema_file"),
            "_request_body_schema_pointer": request_body.get("_schema_pointer"),
            "_request_body_content_type": request_body.get("content_type"),
            "_request_body_required": request_body.get("required", False),
            "_response_schema_pointers": {
                status: response.get("_schema_pointer")
                for status, response in responses.items()
            },
            "_response_schema_files": {
                status: response.get("_schema_file")
                for status, response in responses.items()
            },
            "_response_schemas": {
                status: response.get("_schema")
                for status, response in responses.items()
            },
            "fields": fields,
            "key": operation_key,
            "method": method,
            "parameters": self._deduplicate_fields(
                [
                    field
                    for field in fields
                    if field["location"].startswith("request.")
                    and not field["location"].endswith(".body")
                ]
            ),
            "path": path_value,
            "request_body": {
                "content_type": request_body.get("content_type"),
                "fields": request_body["fields"],
                "required": request_body.get("required", False),
            },
            "responses": {
                status: {
                    "fields": response["fields"],
                    "media_type": response.get("media_type"),
                }
                for status, response in sorted(responses.items())
            },
            "source": {
                "file": relative_path(path, self.root),
                "pointer": base_pointer,
            },
        }

    def _parse_request_body(
        self,
        raw_body: Any,
        file: Path,
        pointer: str,
        mapper: FieldMapper,
        operation: str,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "_schema": None,
            "_schema_file": None,
            "_schema_pointer": None,
            "content_type": None,
            "fields": [],
            "required": False,
        }
        if raw_body is None:
            return result
        resolved = self.resolver.resolve_schema(raw_body, file, pointer)
        if resolved is None:
            return result
        body_file, body, body_pointer, _ = resolved
        if not isinstance(body, dict):
            self.errors.add(
                "INVALID_REQUEST_BODY",
                "requestBody must be an object",
                body_file,
                body_pointer,
            )
            return result
        result["required"] = bool(body.get("required", False))
        content = body.get("content", {})
        if not isinstance(content, dict):
            self.errors.add(
                "INVALID_CONTENT",
                "requestBody.content must be an object",
                body_file,
                pointer_join(body_pointer, "content"),
            )
            return result
        media_type, media = self._select_json_media(content)
        if media_type is None or not isinstance(media, dict):
            return result
        schema_node = media.get("schema")
        schema_pointer = pointer_join(body_pointer, "content", media_type, "schema")
        if schema_node is None:
            return result
        parsed = self._parse_body_schema(
            schema_node,
            body_file,
            schema_pointer,
            mapper,
            operation,
            location="request.body",
            required=result["required"],
            content_type=media_type,
        )
        parsed["required"] = result["required"]
        return parsed

    def _parse_body_schema(
        self,
        schema_node: Any,
        file: Path,
        pointer: str,
        mapper: FieldMapper,
        operation: str,
        *,
        location: str,
        required: bool,
        content_type: str | None,
    ) -> dict[str, Any]:
        resolved = self.resolver.resolve_schema(schema_node, file, pointer)
        if resolved is None:
            return {
                "_schema": {},
                "_schema_file": relative_path(file, self.root),
                "_schema_pointer": pointer,
                "content_type": content_type,
                "fields": [],
                "required": required,
            }
        schema_file, schema, schema_pointer, _ = resolved
        if not isinstance(schema, dict):
            self.errors.add(
                "INVALID_SCHEMA",
                "schema must be an object",
                schema_file,
                schema_pointer,
            )
            return {
                "_schema": {},
                "_schema_file": relative_path(schema_file, self.root),
                "_schema_pointer": schema_pointer,
                "content_type": content_type,
                "fields": [],
                "required": required,
            }
        inlined = self.resolver.inline_schema(schema_node, file, pointer)
        fields = self._walk_schema_fields(
            schema,
            schema_file,
            schema_pointer,
            [],
            False,
            location,
            operation,
            mapper,
            set(),
        )
        return {
            "_schema": inlined,
            "_schema_file": relative_path(schema_file, self.root),
            "_schema_pointer": schema_pointer,
            "content_type": content_type,
            "fields": fields,
            "required": required,
        }

    def _parse_responses(
        self,
        raw_responses: Any,
        file: Path,
        pointer: str,
        mapper: FieldMapper,
        operation: str,
    ) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        if not isinstance(raw_responses, dict) or not raw_responses:
            self.errors.add(
                "MISSING_RESPONSES",
                "operation must declare responses",
                file,
                pointer,
            )
            return result
        for status in sorted(raw_responses, key=str):
            status_key = str(status)
            response_pointer = pointer_join(pointer, status_key)
            response = raw_responses[status]
            resolved = self.resolver.resolve_schema(
                response,
                file,
                response_pointer,
            )
            if resolved is None:
                continue
            response_file, response_node, resolved_pointer, _ = resolved
            if not isinstance(response_node, dict):
                self.errors.add(
                    "INVALID_RESPONSE",
                    "response must be an object",
                    response_file,
                    resolved_pointer,
                )
                continue
            if not (
                re.fullmatch(r"[1-5](?:\d\d|XX)", status_key)
                or status_key.lower() == "default"
            ):
                self.errors.add(
                    "INVALID_RESPONSE_STATUS",
                    "response status must be an HTTP status code or 'default'",
                    file,
                    response_pointer,
                )
            fields: list[dict[str, Any]] = []
            content = response_node.get("content", {})
            media_type = None
            schema = None
            schema_file_path: Path | None = None
            schema_pointer_value: str | None = None
            if isinstance(content, dict) and content:
                media_type, media = self._select_json_media(content)
                if media_type and isinstance(media, dict) and "schema" in media:
                    schema_pointer = pointer_join(
                        resolved_pointer,
                        "content",
                        media_type,
                        "schema",
                    )
                    resolved_schema = self.resolver.resolve_schema(
                        media["schema"],
                        response_file,
                        schema_pointer,
                    )
                    if resolved_schema is not None:
                        schema_file, schema_node, schema_ptr, _ = resolved_schema
                        if isinstance(schema_node, dict):
                            schema_file_path = schema_file
                            schema_pointer_value = schema_ptr
                            schema = self.resolver.inline_schema(
                                media["schema"],
                                response_file,
                                schema_pointer,
                            )
                            fields.extend(
                                self._walk_schema_fields(
                                    schema_node,
                                    schema_file,
                                    schema_ptr,
                                    [],
                                    False,
                                    f"response.{status_key}.body",
                                    operation,
                                    mapper,
                                    set(),
                                )
                            )
            headers = response_node.get("headers", {})
            if isinstance(headers, dict):
                for name in sorted(headers):
                    header = headers[name]
                    header_pointer = pointer_join(resolved_pointer, "headers", name)
                    resolved_header = self.resolver.resolve_schema(
                        header,
                        response_file,
                        header_pointer,
                    )
                    if resolved_header is None:
                        continue
                    header_file, header_node, header_ptr, _ = resolved_header
                    if not isinstance(header_node, dict):
                        continue
                    header_schema = header_node.get("schema", header_node)
                    field = self._make_field(
                        [name],
                        name,
                        header_schema,
                        header_file,
                        pointer_join(header_ptr, "schema") if "schema" in header_node else header_ptr,
                        False,
                        f"response.{status_key}.header",
                        operation,
                        mapper,
                    )
                    if field is not None:
                        fields.append(field)
            result[status_key] = {
                "_schema": schema,
                "_schema_file": (
                    relative_path(schema_file_path, self.root)
                    if schema_file_path is not None
                    else None
                ),
                "_schema_pointer": schema_pointer_value,
                "fields": self._deduplicate_fields(fields),
                "media_type": media_type,
            }
        return result

    def _parse_consumer_responses(
        self,
        raw_responses: Any,
        file: Path,
        pointer: str,
        mapper: FieldMapper,
        operation: str,
    ) -> dict[str, dict[str, Any]]:
        if isinstance(raw_responses, list):
            converted: dict[str, Any] = {}
            for index, item in enumerate(raw_responses):
                if not isinstance(item, dict):
                    self.errors.add(
                        "INVALID_RESPONSE",
                        "consumer response list entries must be objects",
                        file,
                        pointer_join(pointer, index),
                    )
                    continue
                status = str(item.get("status", 200))
                converted[status] = {
                    key: value for key, value in item.items() if key != "status"
                }
            raw_responses = converted
        if (
            isinstance(raw_responses, dict)
            and "status" in raw_responses
            and not any(
                key in raw_responses
                for key in ("type", "properties", "$ref", "allOf", "oneOf", "anyOf")
            )
            and any(
                key in raw_responses
                for key in ("body", "schema", "content", "headers", "description")
            )
        ):
            raw_responses = {str(raw_responses.get("status", 200)): raw_responses}
        if not isinstance(raw_responses, dict):
            self.errors.add(
                "INVALID_RESPONSES",
                "consumer responses must be an object keyed by HTTP status",
                file,
                pointer,
            )
            return {}
        result: dict[str, dict[str, Any]] = {}
        for status in sorted(raw_responses, key=str):
            status_key = str(status)
            response = raw_responses[status]
            response_pointer = pointer_join(pointer, status_key)
            if not isinstance(response, dict):
                self.errors.add(
                    "INVALID_RESPONSE",
                    "consumer response must be an object",
                    file,
                    response_pointer,
                )
                continue
            schema_node, schema_pointer, media_type = self._consumer_response_schema(
                response,
                file,
                response_pointer,
            )
            fields: list[dict[str, Any]] = []
            inlined = None
            schema_file_path: Path | None = None
            schema_pointer_value: str | None = None
            if schema_node is not None:
                resolved = self.resolver.resolve_schema(
                    schema_node,
                    file,
                    schema_pointer,
                )
                if resolved is not None:
                    schema_file, resolved_schema, schema_ptr, _ = resolved
                    if not isinstance(resolved_schema, dict):
                        self.errors.add(
                            "INVALID_SCHEMA",
                            "response schema must be an object",
                            schema_file,
                            schema_ptr,
                        )
                    else:
                        schema_file_path = schema_file
                        schema_pointer_value = schema_ptr
                        inlined = self.resolver.inline_schema(
                            schema_node,
                            file,
                            schema_pointer,
                        )
                        fields = self._walk_schema_fields(
                            resolved_schema,
                            schema_file,
                            schema_ptr,
                            [],
                            False,
                            f"response.{status_key}.body",
                            operation,
                            mapper,
                            set(),
                        )
            headers = response.get("headers", {})
            if isinstance(headers, dict):
                for name in sorted(headers, key=str):
                    header = headers[name]
                    header_pointer = pointer_join(response_pointer, "headers", str(name))
                    resolved_header = self.resolver.resolve_schema(
                        header,
                        file,
                        header_pointer,
                    )
                    if resolved_header is None:
                        continue
                    header_file, header_node, header_ptr, _ = resolved_header
                    if not isinstance(header_node, dict):
                        continue
                    header_schema = header_node.get("schema", header_node)
                    field = self._make_field(
                        [str(name)],
                        str(name),
                        header_schema,
                        header_file,
                        (
                            pointer_join(header_ptr, "schema")
                            if "schema" in header_node
                            else header_ptr
                        ),
                        False,
                        f"response.{status_key}.header",
                        operation,
                        mapper,
                    )
                    if field is not None:
                        fields.append(field)
            result[status_key] = {
                "_schema": inlined,
                "_schema_file": (
                    relative_path(schema_file_path, self.root)
                    if schema_file_path is not None
                    else None
                ),
                "_schema_pointer": schema_pointer_value,
                "fields": self._deduplicate_fields(fields),
                "media_type": media_type,
            }
        return result

    def _walk_schema_fields(
        self,
        schema: dict[str, Any],
        file: Path,
        pointer: str,
        path_segments: list[str],
        required: bool,
        location: str,
        operation: str,
        mapper: FieldMapper,
        visited: set[tuple[str, str]],
    ) -> list[dict[str, Any]]:
        resolved = self.resolver.resolve_schema(schema, file, pointer)
        if resolved is None:
            return []
        schema_file, resolved_schema, schema_pointer, _ = resolved
        if not isinstance(resolved_schema, dict):
            return []
        key = (schema_file.as_posix(), schema_pointer)
        if key in visited:
            return []
        visited = set(visited)
        visited.add(key)
        schema = resolved_schema
        pointer = schema_pointer

        fields: list[dict[str, Any]] = []
        if path_segments:
            field = self._make_field(
                path_segments,
                path_segments[-1],
                schema,
                schema_file,
                pointer,
                required,
                location,
                operation,
                mapper,
            )
            if field is not None:
                fields.append(field)

        properties = schema.get("properties")
        required_names = set()
        if isinstance(schema.get("required"), list):
            required_names.update(
                name for name in schema["required"] if isinstance(name, str)
            )
        for part in schema.get("allOf", []) if isinstance(schema.get("allOf"), list) else []:
            resolved_part = self.resolver.resolve_schema(part, schema_file, pointer)
            if resolved_part is None:
                continue
            part_file, part_schema, part_pointer, _ = resolved_part
            if isinstance(part_schema, dict) and isinstance(part_schema.get("required"), list):
                required_names.update(
                    name for name in part_schema["required"] if isinstance(name, str)
                )
            if isinstance(part_schema, dict):
                fields.extend(
                    self._walk_schema_fields(
                        part_schema,
                        part_file,
                        part_pointer,
                        path_segments,
                        required,
                        location,
                        operation,
                        mapper,
                        visited,
                    )
                )
        if isinstance(properties, dict):
            for name in sorted(properties, key=str):
                child = properties[name]
                child_pointer = pointer_join(pointer, "properties", name)
                resolved_child = self.resolver.resolve_schema(
                    child,
                    schema_file,
                    child_pointer,
                )
                if resolved_child is None:
                    continue
                child_file, child_schema, child_ptr, _ = resolved_child
                if not isinstance(child_schema, dict):
                    continue
                fields.extend(
                    self._walk_schema_fields(
                        child_schema,
                        child_file,
                        child_ptr,
                        path_segments + [name],
                        name in required_names,
                        location,
                        operation,
                        mapper,
                        visited,
                    )
                )

        if schema.get("type") == "array" or (
            isinstance(schema.get("type"), list) and "array" in schema["type"]
        ):
            items = schema.get("items")
            if isinstance(items, dict):
                item_pointer = pointer_join(pointer, "items")
                resolved_item = self.resolver.resolve_schema(
                    items,
                    schema_file,
                    item_pointer,
                )
                if resolved_item is not None:
                    item_file, item_schema, item_ptr, _ = resolved_item
                    if isinstance(item_schema, dict):
                        fields.extend(
                            self._walk_schema_fields(
                                item_schema,
                                item_file,
                                item_ptr,
                                path_segments + ["*"],
                                False,
                                location,
                                operation,
                                mapper,
                                visited,
                            )
                        )

        for combiner in ("oneOf", "anyOf"):
            alternatives = schema.get(combiner)
            if isinstance(alternatives, list):
                for index, alternative in enumerate(alternatives):
                    alt_pointer = pointer_join(pointer, combiner, index)
                    resolved_alt = self.resolver.resolve_schema(
                        alternative,
                        schema_file,
                        alt_pointer,
                    )
                    if resolved_alt is None:
                        continue
                    alt_file, alt_schema, alt_ptr, _ = resolved_alt
                    if isinstance(alt_schema, dict):
                        fields.extend(
                            self._walk_schema_fields(
                                alt_schema,
                                alt_file,
                                alt_ptr,
                                path_segments,
                                required,
                                location,
                                operation,
                                mapper,
                                visited,
                            )
                        )
        return self._deduplicate_fields(fields)

    def _make_field(
        self,
        path_segments: list[str],
        raw_name: str,
        schema: dict[str, Any],
        file: Path,
        pointer: str,
        required: bool,
        location: str,
        operation: str,
        mapper: FieldMapper,
    ) -> dict[str, Any] | None:
        if not path_segments:
            return None
        inlined = self.resolver.inline_schema(schema, file, pointer)
        if not isinstance(inlined, dict):
            return None
        logical_segments, mapping = mapper.logicalize(
            path_segments,
            location,
            operation,
        )
        logical_path = "/" + "/".join(
            segment.replace("~", "~0").replace("/", "~1")
            for segment in logical_segments
        )
        raw_path = "/" + "/".join(
            segment.replace("~", "~0").replace("/", "~1")
            for segment in path_segments
        )
        enum = enum_values(inlined)
        types = sorted(type_set(inlined))
        field_schema: dict[str, Any] = {
            "required": bool(required),
            "type": types,
        }
        if enum is not None:
            field_schema["enum"] = enum
        if inlined.get("nullable") is True:
            field_schema["nullable"] = True
        for constraint in SCHEMA_CONSTRAINTS:
            if constraint in inlined:
                field_schema[constraint] = inlined[constraint]
        if "default" in inlined:
            field_schema["default"] = inlined["default"]
        source = {
            "file": relative_path(file, self.root),
            "pointer": pointer,
            "raw_field_path": raw_path,
        }
        if mapping:
            source["mapping_rule"] = mapping["id"]
            source["mapping_mode"] = mapping["mode"]
        return {
            "location": location,
            "logical_path": logical_path,
            "raw_name": raw_name,
            "raw_path": raw_path,
            "required": bool(required),
            "schema": field_schema,
            "source": source,
        }

    def _parameter_fields(
        self,
        parameters: list[dict[str, Any]],
        mapper: FieldMapper,
        operation: str,
    ) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        for parameter in parameters:
            name = parameter.get("_name")
            location_name = parameter.get("_in")
            schema_node = parameter.get("_schema")
            file = parameter.get("_file")
            pointer = parameter.get("_pointer")
            if (
                not isinstance(name, str)
                or location_name not in {"path", "query", "header", "cookie"}
                or not isinstance(schema_node, dict)
                or not isinstance(file, Path)
                or not isinstance(pointer, str)
            ):
                continue
            file, schema_node, pointer, _ = self.resolver.resolve_schema(
                schema_node,
                file,
                pointer,
            )
            field = self._make_field(
                [name],
                name,
                schema_node,
                file,
                pointer,
                bool(parameter.get("_required", False)),
                f"request.{location_name}",
                operation,
                mapper,
            )
            if field:
                fields.append(field)
        return self._deduplicate_fields(fields)

    def _merge_parameters(
        self,
        raw_parameters: Any,
        file: Path,
        pointer: str,
        inherited: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        result: dict[tuple[str, str], dict[str, Any]] = {
            (item.get("_name", ""), item.get("_in", "")): item
            for item in (inherited or [])
        }
        if raw_parameters is None:
            return [result[key] for key in sorted(result)]
        if not isinstance(raw_parameters, list):
            self.errors.add(
                "INVALID_PARAMETERS",
                "parameters must be a list",
                file,
                pointer,
            )
            return [result[key] for key in sorted(result)]
        for index, raw_parameter in enumerate(raw_parameters):
            parameter_pointer = pointer_join(pointer, index)
            resolved = self.resolver.resolve_schema(
                raw_parameter,
                file,
                parameter_pointer,
            )
            if resolved is None:
                continue
            param_file, parameter, resolved_pointer, _ = resolved
            if not isinstance(parameter, dict):
                self.errors.add(
                    "INVALID_PARAMETER",
                    "parameter must be an object",
                    param_file,
                    resolved_pointer,
                )
                continue
            name = parameter.get("name")
            location = parameter.get("in")
            if not isinstance(name, str) or location not in {
                "path",
                "query",
                "header",
                "cookie",
            }:
                self.errors.add(
                    "INVALID_PARAMETER",
                    "parameter must declare a string name and a valid in location",
                    param_file,
                    resolved_pointer,
                )
                continue
            schema = parameter.get("schema")
            schema_pointer = pointer_join(resolved_pointer, "schema")
            if schema is None and isinstance(parameter.get("content"), dict):
                media_type, media = self._select_json_media(parameter["content"])
                if media_type and isinstance(media, dict):
                    schema = media.get("schema")
                    schema_pointer = pointer_join(
                        resolved_pointer,
                        "content",
                        media_type,
                        "schema",
                    )
            if not isinstance(schema, dict):
                self.errors.add(
                    "MISSING_PARAMETER_SCHEMA",
                    "parameter must declare a schema",
                    param_file,
                    resolved_pointer,
                )
                continue
            parsed = {
                "_file": param_file,
                "_in": location,
                "_name": name,
                "_pointer": schema_pointer,
                "_required": bool(
                    parameter.get("required", location == "path")
                ),
                "_schema": schema,
            }
            result[(name, location)] = parsed
        return [result[key] for key in sorted(result)]

    def _consumer_parameters(
        self,
        raw_parameters: Any,
        request: dict[str, Any],
        file: Path,
        pointer: str,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        if isinstance(raw_parameters, list):
            return self._merge_parameters(raw_parameters, file, pointer)
        if isinstance(raw_parameters, dict):
            if any(
                key in raw_parameters
                for key in ("path", "query", "header", "cookie")
            ):
                for location in ("path", "query", "header", "cookie"):
                    group = raw_parameters.get(location)
                    if group is None:
                        continue
                    if isinstance(group, dict):
                        for name in sorted(group):
                            schema = group[name]
                            if isinstance(schema, dict) and "schema" in schema:
                                required = bool(schema.get("required", False))
                                schema = schema.get("schema")
                            else:
                                required = False
                            if isinstance(schema, dict):
                                collected.append(
                                    {
                                        "name": name,
                                        "in": location,
                                        "required": required,
                                        "schema": schema,
                                    }
                                )
                    elif isinstance(group, list):
                        collected.extend(group)
            else:
                for name in sorted(raw_parameters):
                    parameter = raw_parameters[name]
                    if not isinstance(parameter, dict):
                        continue
                    item = dict(parameter)
                    item.setdefault("name", name)
                    if "in" in item and (
                        "schema" in item or "content" in item
                    ):
                        collected.append(item)
        for location in ("path", "query", "header", "cookie"):
            group = request.get(location)
            if isinstance(group, dict):
                for name in sorted(group):
                    schema = group[name]
                    if isinstance(schema, dict) and "schema" in schema:
                        required = bool(schema.get("required", False))
                        schema = schema.get("schema")
                    else:
                        required = False
                    if isinstance(schema, dict):
                        collected.append(
                            {
                                "name": name,
                                "in": location,
                                "required": required,
                                "schema": schema,
                            }
                        )
        return self._merge_parameters(
            collected,
            file,
            pointer_join(pointer, "parameters"),
        )

    def _consumer_body_node(
        self,
        request: dict[str, Any],
        operation: dict[str, Any],
        file: Path,
        base_pointer: str,
    ) -> tuple[Any, str]:
        for key, pointer in (
            ("body", pointer_join(base_pointer, "request", "body")),
            ("request_body", pointer_join(base_pointer, "request_body")),
            ("requestBody", pointer_join(base_pointer, "requestBody")),
        ):
            node = request.get(key, operation.get(key) if key != "body" else None)
            if node is not None:
                return self._unwrap_body_node(node), pointer
        if isinstance(request.get("body_schema"), dict):
            return request["body_schema"], pointer_join(
                base_pointer,
                "request",
                "body_schema",
            )
        if any(
            key in request
            for key in (
                "type",
                "properties",
                "$ref",
                "allOf",
                "oneOf",
                "anyOf",
                "content",
                "schema",
            )
        ):
            return self._unwrap_body_node(request), pointer_join(
                base_pointer,
                "request",
            )
        return None, ""

    def _unwrap_body_node(self, node: Any) -> Any:
        if isinstance(node, dict):
            if "content" in node and isinstance(node["content"], dict):
                media_type, media = self._select_json_media(node["content"])
                if media_type and isinstance(media, dict):
                    return media.get("schema")
            if "schema" in node and isinstance(node["schema"], dict):
                return node["schema"]
            if (
                "type" in node
                or "properties" in node
                or "$ref" in node
                or "allOf" in node
            ):
                return node
        return node

    def _consumer_response_schema(
        self,
        response: dict[str, Any],
        file: Path,
        pointer: str,
    ) -> tuple[Any, str, str | None]:
        media_type = None
        if "content" in response and isinstance(response["content"], dict):
            media_type, media = self._select_json_media(response["content"])
            if media_type and isinstance(media, dict):
                return (
                    media.get("schema"),
                    pointer_join(pointer, "content", media_type, "schema"),
                    media_type,
                )
        if "body" in response:
            return (
                self._unwrap_body_node(response["body"]),
                pointer_join(pointer, "body"),
                media_type,
            )
        if "schema" in response:
            return response["schema"], pointer_join(pointer, "schema"), media_type
        if (
            "type" in response
            or "properties" in response
            or "$ref" in response
            or "allOf" in response
        ):
            return response, pointer, media_type
        return None, "", media_type

    @staticmethod
    def _select_json_media(content: dict[str, Any]) -> tuple[str | None, Any]:
        keys = sorted(str(key) for key in content)
        for key in keys:
            if key == "application/json" or key.endswith("+json"):
                return key, content[key]
        return (keys[0], content[keys[0]]) if keys else (None, None)

    @staticmethod
    def _deduplicate_fields(fields: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        selected: dict[tuple[str, str, str], dict[str, Any]] = {}
        for field in fields:
            key = (
                field["location"],
                field["raw_path"],
                str(field["source"].get("file", "")),
            )
            if key not in selected:
                selected[key] = field
        return [
            selected[key]
            for key in sorted(
                selected,
                key=lambda item: (item[0], item[1], item[2]),
            )
        ]

    def _extract_consumer_examples(
        self,
        document: dict[str, Any],
    ) -> list[dict[str, Any]]:
        raw = document.get("examples", document.get("samples", []))
        if isinstance(raw, dict):
            result = []
            for name, value in sorted(raw.items(), key=lambda item: str(item[0])):
                if isinstance(value, dict):
                    example = dict(value)
                    example.setdefault("name", str(name))
                    result.append(example)
            return result
        if isinstance(raw, list):
            return [value for value in raw if isinstance(value, dict)]
        return []

    def _empty_provider(
        self,
        path: Path,
        document: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        info = (document or {}).get("info", {})
        if not isinstance(info, dict):
            info = {}
        return {
            "_file": relative_path(path, self.root),
            "operations": [],
            "source": relative_path(path, self.root),
            "title": str(info.get("title", "")),
            "version": str(info.get("version", "")),
        }

    def _empty_model(self, mapper: FieldMapper | None = None) -> dict[str, Any]:
        return {
            "contract_dir": self.root.as_posix(),
            "contract_digest": "",
            "errors": self.errors.to_list(),
            "mappings": (mapper or FieldMapper()).to_summary(),
            "mappings_file": None,
            "provider": None,
            "consumers": [],
        }


def validate_model(
    model: dict[str, Any],
    root: Path,
    policy: CompatibilityPolicy,
    errors: ErrorCollector,
) -> None:
    if model.get("provider"):
        provider_file = root / model["provider"]["source"]
        for operation in model["provider"]["operations"]:
            if not operation.get("path") or not operation.get("method"):
                errors.add(
                    "MISSING_PATH",
                    "provider operation is missing path or method",
                    provider_file,
                    operation["source"]["pointer"],
                )
        _validate_internal_schemas(
            model["provider"].get("operations", []),
            root,
            policy,
            errors,
        )
    for consumer in model.get("consumers", []):
        consumer_file = root / consumer["source"]
        if not consumer.get("operations"):
            errors.add(
                "MISSING_OPERATION",
                "consumer contract has no operations",
                consumer_file,
                "/operations",
            )
        _validate_internal_schemas(
            consumer.get("operations", []),
            root,
            policy,
            errors,
        )


def _validate_internal_schemas(
    operations: list[dict[str, Any]],
    root: Path,
    policy: CompatibilityPolicy,
    errors: ErrorCollector,
) -> None:
    for operation in operations:
        for field in operation.get("fields", []):
            raw_types = field.get("schema", {}).get("type", [])
            if not isinstance(raw_types, list):
                raw_types = [raw_types]
            for value in raw_types:
                if value not in policy.allowed_types:
                    source = field.get("source", {})
                    errors.add(
                        "INVALID_SCHEMA_TYPE",
                        f"schema type {value!r} is not in the allowed set "
                        f"{list(policy.allowed_types)}",
                        root / str(source.get("file", "")),
                        pointer_join(str(source.get("pointer", "")), "type"),
                    )
        schema = operation.get("_request_body_schema")
        source = operation.get("source", {})
        file = root / str(
            operation.get("_request_body_schema_file")
            or source.get("file", "")
        )
        pointer = str(
            operation.get("_request_body_schema_pointer")
            or pointer_join(str(source.get("pointer", "")), "requestBody")
        )
        if isinstance(schema, dict) and schema:
            _validate_schema_types(
                schema,
                file,
                pointer,
                policy,
                errors,
                set(),
            )
        for status, response_schema in operation.get("_response_schemas", {}).items():
            if isinstance(response_schema, dict) and response_schema:
                response_file = root / str(
                    operation.get("_response_schema_files", {}).get(status)
                    or source.get("file", "")
                )
                response_pointer = str(
                    operation.get("_response_schema_pointers", {}).get(status)
                    or pointer_join(
                        str(source.get("pointer", "")),
                        "responses",
                        status,
                    )
                )
                _validate_schema_types(
                    response_schema,
                    response_file,
                    response_pointer,
                    policy,
                    errors,
                    set(),
                )


def _validate_schema_types(
    schema: Any,
    file: Path,
    pointer: str,
    policy: CompatibilityPolicy,
    errors: ErrorCollector,
    visited: set[str],
) -> None:
    if schema is True or schema is False or schema is None:
        return
    if not isinstance(schema, dict):
        errors.add(
            "INVALID_SCHEMA",
            "schema must be an object or boolean",
            file,
            pointer,
        )
        return
    if "$ref" in schema:
        errors.add(
            "UNRESOLVED_REFERENCE",
            "schema still contains an unresolved reference",
            file,
            pointer_join(pointer, "$ref"),
        )
        return
    marker = pointer
    if marker in visited:
        return
    visited = set(visited)
    visited.add(marker)

    if "type" in schema:
        raw_type = schema["type"]
        values = [raw_type] if isinstance(raw_type, str) else raw_type
        if not isinstance(values, list) or not values:
            errors.add(
                "INVALID_SCHEMA_TYPE",
                "schema type must be a string or non-empty list of strings",
                file,
                pointer_join(pointer, "type"),
            )
        else:
            for index, value in enumerate(values):
                if not isinstance(value, str) or value not in policy.allowed_types:
                    location = (
                        pointer_join(pointer, "type")
                        if isinstance(raw_type, str)
                        else pointer_join(pointer, "type", index)
                    )
                    errors.add(
                        "INVALID_SCHEMA_TYPE",
                        f"schema type {value!r} is not in the allowed set "
                        f"{list(policy.allowed_types)}",
                        file,
                        location,
                    )
    properties = schema.get("properties")
    if properties is not None:
        if not isinstance(properties, dict):
            errors.add(
                "INVALID_PROPERTIES",
                "schema.properties must be an object",
                file,
                pointer_join(pointer, "properties"),
            )
        else:
            for name in sorted(properties):
                _validate_schema_types(
                    properties[name],
                    file,
                    pointer_join(pointer, "properties", name),
                    policy,
                    errors,
                    visited,
                )
    required = schema.get("required")
    if required is not None and not (
        isinstance(required, list)
        and all(isinstance(item, str) for item in required)
    ):
        errors.add(
            "INVALID_REQUIRED",
            "schema.required must be a list of strings",
            file,
            pointer_join(pointer, "required"),
        )
    enum = schema.get("enum")
    if enum is not None and not isinstance(enum, list):
        errors.add(
            "INVALID_ENUM",
            "schema.enum must be a list",
            file,
            pointer_join(pointer, "enum"),
        )
    for key in ("items", "additionalProperties", "not"):
        child = schema.get(key)
        if isinstance(child, (dict, bool)):
            _validate_schema_types(
                child,
                file,
                pointer_join(pointer, key),
                policy,
                errors,
                visited,
            )
    for key in ("allOf", "oneOf", "anyOf"):
        children = schema.get(key)
        if children is not None:
            if not isinstance(children, list):
                errors.add(
                    "INVALID_SCHEMA_COMBINATOR",
                    f"schema.{key} must be a list",
                    file,
                    pointer_join(pointer, key),
                )
            else:
                for index, child in enumerate(children):
                    _validate_schema_types(
                        child,
                        file,
                        pointer_join(pointer, key, index),
                        policy,
                        errors,
                        visited,
                    )

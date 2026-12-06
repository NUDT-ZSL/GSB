"""Unified cache-key normalization and multi-version declaration handling."""

from __future__ import annotations

from typing import Any

from .errors import InputValidationError
from .graph import DependencyGraph, target_node_id, unit_id
from .util import canonical_json, sha256_canonical

KEY_SCHEMA = "build-cache-key/v1"
KEY_CALIBER = {
    "key_schema": KEY_SCHEMA,
    "algorithm": "sha256(canonical_json({key_schema,target_id,scope,scope_name,"
                 "dependency_fingerprint,build_parameters,toolchain_version}))",
    "canonicalization": "UTF-8; object keys sorted; compact JSON; deterministic arrays",
    "dependency_fingerprint_algorithm": "sha256(canonical_json({algorithm, files:[{path,semantic_sha256}]}))",
    "build_parameters_normalization": "deep-sorted canonical JSON; unit overrides target defaults",
    "toolchain_normalization": "trimmed semver-ish string",
}


def dependency_fingerprint(graph: DependencyGraph, file_ids: list[str]) -> tuple[str, dict[str, Any]]:
    files: list[dict[str, str]] = []
    for file_id in sorted(file_ids):
        node = graph.nodes.get(file_id, {})
        if node.get("type") != "file":
            continue
        semantic = node.get("semantic_sha256") or node.get("raw_sha256")
        if not semantic:
            raise InputValidationError(f"file node {file_id} has no semantic/raw hash")
        files.append(
            {
                "path": str(node.get("path", file_id.split(":", 1)[-1])),
                "semantic_sha256": str(semantic),
                "hash_basis": str(node.get("semantic_hash_basis", "normalized-source-sha256/v1")),
            }
        )
    payload = {"algorithm": "dependency-fingerprint/v1", "files": files}
    return sha256_canonical(payload), {"file_count": len(files), "files": files}


def _normalize_toolchain(value: Any) -> Any:
    if isinstance(value, str):
        if not value.strip():
            raise InputValidationError("toolchain_version must be a non-empty string")
        return value.strip()
    if isinstance(value, dict) and value:
        return {key: _normalize_toolchain(item) for key, item in sorted(value.items())}
    raise InputValidationError("toolchain_version must be a non-empty string or non-empty object")


def _component(name: str, value: Any, source: str, normalization: str) -> dict[str, Any]:
    return {
        "component": name,
        "value": value,
        "digest": sha256_canonical(value),
        "source_declaration": source,
        "normalization": normalization,
    }


def make_key_bundle(
    *,
    target_id: str,
    scope: str,
    scope_name: str,
    graph: DependencyGraph,
    file_ids: list[str],
    build_parameters: dict[str, Any],
    toolchain_version: str,
    declaration_version: str,
    parameter_sources: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not isinstance(build_parameters, dict):
        raise InputValidationError(f"{target_id}/{scope_name}: build_parameters must be an object")
    normalized_params = {key: build_parameters[key] for key in sorted(build_parameters)}
    normalized_toolchain = _normalize_toolchain(toolchain_version)
    dep_digest, dep_detail = dependency_fingerprint(graph, file_ids)

    payload = {
        "key_schema": KEY_SCHEMA,
        "target_id": target_id,
        "scope": scope,
        "scope_name": scope_name,
        "dependency_fingerprint": dep_digest,
        "build_parameters": normalized_params,
        "toolchain_version": normalized_toolchain,
    }
    cache_key = sha256_canonical(payload)
    params_digest = sha256_canonical(normalized_params)
    logical_key = (
        f"{KEY_SCHEMA}|{target_id}|{scope}:{scope_name}|"
        f"dep:{dep_digest[:12]}|params:{params_digest[:12]}|tc:{sha256_canonical(normalized_toolchain)[:12]}"
    )

    parameter_sources = parameter_sources or {}
    field_sources = [
        {
            "field": "dependency_fingerprint",
            "scope": scope_name,
            "declaration_version": declaration_version,
            "source_ref": "source_graph.reachable_files[*].semantic_sha256",
            "normalization": KEY_CALIBER["dependency_fingerprint_algorithm"],
            "detail": {"file_count": dep_detail["file_count"]},
        },
        {
            "field": "toolchain_version",
            "scope": scope_name,
            "declaration_version": declaration_version,
            "source_ref": (
                f"build_declarations.targets.{target_id}.declarations"
                f"[{declaration_version}].toolchain_version"
            ),
            "normalization": KEY_CALIBER["toolchain_normalization"],
            "value": normalized_toolchain,
        },
    ]
    for key in sorted(normalized_params):
        field_sources.append(
            {
                "field": f"build_parameters.{key}",
                "scope": scope_name,
                "declaration_version": declaration_version,
                "source_ref": parameter_sources.get(
                    key,
                    f"build_declarations.targets.{target_id}.declarations"
                    f"[{declaration_version}].build_parameters.{key}",
                ),
                "normalization": KEY_CALIBER["build_parameters_normalization"],
                "value": normalized_params[key],
            }
        )

    components = [
        _component("key_schema", KEY_SCHEMA, "cache_kernel.keys.KEY_SCHEMA", "constant"),
        _component("target_id", target_id, "source_graph target node / build_declarations.targets", "exact string"),
        _component("scope", scope, "kernel key scope", "enum: target|unit"),
        _component("scope_name", scope_name, "target id or graph build unit name", "exact string"),
        _component(
            "dependency_fingerprint",
            dep_digest,
            "source_graph reachable file semantic hashes",
            KEY_CALIBER["dependency_fingerprint_algorithm"],
        ),
        _component(
            "build_parameters",
            normalized_params,
            f"build_declarations.targets.{target_id}.declarations[{declaration_version}]",
            KEY_CALIBER["build_parameters_normalization"],
        ),
        _component(
            "toolchain_version",
            normalized_toolchain,
            f"build_declarations.targets.{target_id}.declarations[{declaration_version}].toolchain_version",
            KEY_CALIBER["toolchain_normalization"],
        ),
    ]
    return {
        "cache_key": cache_key,
        "logical_cache_key": logical_key,
        "payload": payload,
        "components": components,
        "field_sources": field_sources,
        "dependency_detail": dep_detail,
    }


def _semantic_registry(container: dict[str, Any]) -> dict[tuple[str, str], dict[str, dict[str, Any]]]:
    registry: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for declaration in container.get("declarations", []):
        version = str(declaration["declaration_version"])
        semantics = declaration.get("field_semantics", {})
        target_semantics = {
            "toolchain_version": semantics.get(
                "toolchain_version",
                {"semantic_type": "toolchain_version", "encoding": "semver-string", "normalization": "trim"},
            )
        }
        for key in declaration.get("build_parameters", {}):
            path = f"build_parameters.{key}"
            target_semantics[path] = semantics.get(
                path,
                {"semantic_type": key, "encoding": type(declaration["build_parameters"][key]).__name__,
                 "normalization": "canonical-json"},
            )
        for field, descriptor in target_semantics.items():
            registry.setdefault(("target", field), {})[version] = descriptor

        for unit_name, unit_decl in declaration.get("units", {}).items():
            scope = f"unit:{unit_name}"
            unit_semantics = {
                "toolchain_version": unit_decl.get(
                    "field_semantics", {}).get(
                    "toolchain_version",
                    semantics.get(
                        "toolchain_version",
                        {"semantic_type": "toolchain_version", "encoding": "semver-string", "normalization": "trim"},
                    ),
                )
            }
            unit_params = unit_decl.get("build_parameters", {})
            for key in unit_params:
                path = f"build_parameters.{key}"
                unit_semantics[path] = unit_decl.get("field_semantics", {}).get(
                    path,
                    semantics.get(
                        path,
                        {"semantic_type": key,
                         "encoding": type(unit_params[key]).__name__,
                         "normalization": "canonical-json"},
                    ),
                )
            for field, descriptor in unit_semantics.items():
                registry.setdefault((scope, field), {})[version] = descriptor
    return registry


def detect_semantic_conflicts(container: dict[str, Any]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    for (scope, field), by_version in sorted(_semantic_registry(container).items()):
        signatures = {
            version: canonical_json(
                {key: descriptor.get(key) for key in ("semantic_type", "encoding", "unit", "normalization")}
            )
            for version, descriptor in sorted(by_version.items())
        }
        if len(set(signatures.values())) > 1:
            versions = sorted(by_version)
            conflicts.append(
                {
                    "code": "DECLARATION_FIELD_SEMANTIC_CONFLICT",
                    "scope": scope,
                    "field": field,
                    "declaration_versions": versions,
                    "semantic_descriptors": {version: by_version[version] for version in versions},
                    "values_by_version": {
                        version: _extract_field_value(container, version, scope, field)
                        for version in versions
                    },
                    "impact": "Cannot safely compare cache keys across semantic definitions; force conservative rebuild.",
                }
            )
    return conflicts


def _extract_field_value(container: dict[str, Any], version: str, scope: str, field: str) -> Any:
    declaration = next(
        item for item in container.get("declarations", [])
        if str(item.get("declaration_version")) == version
    )
    if scope == "target":
        if field == "toolchain_version":
            return declaration.get("toolchain_version")
        return declaration.get("build_parameters", {}).get(field.removeprefix("build_parameters."))
    unit_name = scope.split(":", 1)[1]
    unit_decl = declaration.get("units", {}).get(unit_name, {})
    if field == "toolchain_version":
        return unit_decl.get("toolchain_version", declaration.get("toolchain_version"))
    return unit_decl.get("build_parameters", {}).get(field.removeprefix("build_parameters."))


def build_target_key_manifest(
    declarations_doc: dict[str, Any],
    graph: DependencyGraph,
    target_id: str,
) -> dict[str, Any]:
    targets = declarations_doc.get("targets", {})
    if target_id not in targets:
        raise InputValidationError(f"build declarations missing target {target_id}")
    container = targets[target_id]
    versions = [str(item["declaration_version"]) for item in container.get("declarations", [])]
    active_version = str(container.get("active_declaration_version", versions[-1] if versions else ""))
    if active_version not in versions:
        raise InputValidationError(
            f"target {target_id}: active_declaration_version {active_version!r} not in {versions}"
        )
    active = next(item for item in container["declarations"]
                  if str(item["declaration_version"]) == active_version)
    conflicts = detect_semantic_conflicts(container)

    graph_units = sorted(
        node.get("unit_name", node_id.split("/", 1)[-1])
        for node_id, node in graph.nodes.items()
        if node.get("type") == "unit" and node.get("target_id") == target_id
    )
    declaration_units = sorted(active.get("units", {}).keys())
    unit_names = sorted(set(graph_units) | set(declaration_units))
    unit_keys: dict[str, dict[str, Any]] = {}
    effective_unit_parameters: dict[str, dict[str, Any]] = {}
    effective_unit_toolchains: dict[str, str] = {}
    for unit_name in unit_names:
        unit_decl = active.get("units", {}).get(unit_name, {})
        merged_params = dict(active.get("build_parameters", {}))
        unit_params = unit_decl.get("build_parameters", {})
        merged_params.update(unit_params)
        effective_unit_parameters[unit_name] = merged_params
        effective_unit_toolchains[unit_name] = unit_decl.get(
            "toolchain_version", active.get("toolchain_version", "")
        )
        parameter_sources = {
            key: (
                f"build_declarations.targets.{target_id}.declarations[{active_version}]"
                f".units.{unit_name}.build_parameters.{key}"
            )
            for key in unit_params
        }
        unit_node = unit_id(target_id, unit_name)
        if unit_node in graph.nodes:
            unit_files = graph.reachable_files([unit_node])
        else:
            unit_files = target_files
        unit_keys[unit_name] = make_key_bundle(
            target_id=target_id,
            scope="unit",
            scope_name=unit_name,
            graph=graph,
            file_ids=unit_files,
            build_parameters=merged_params,
            toolchain_version=unit_decl.get(
                "toolchain_version", active.get("toolchain_version", "")
            ),
            declaration_version=active_version,
            parameter_sources=parameter_sources,
        )

    target_files = graph.reachable_files([target_node_id(target_id)])
    aggregate_parameters = {
        "target_defaults": active.get("build_parameters", {}),
        "effective_units": effective_unit_parameters,
    }
    aggregate_toolchain = {
        "target_default": active.get("toolchain_version", ""),
        "effective_units": effective_unit_toolchains,
    }
    target_bundle = make_key_bundle(
        target_id=target_id,
        scope="target",
        scope_name=target_id,
        graph=graph,
        file_ids=target_files,
        build_parameters=aggregate_parameters,
        toolchain_version=aggregate_toolchain,
        declaration_version=active_version,
    )

    conflict_scopes = {item["scope"] for item in conflicts}
    conflict_fields = {item["field"] for item in conflicts}
    return {
        "target_id": target_id,
        "active_declaration_version": active_version,
        "declaration_versions": versions,
        "key_caliber": KEY_CALIBER,
        "conflicts": conflicts,
        "conflict_scopes": sorted(conflict_scopes),
        "conflict_fields": sorted(conflict_fields),
        "target_key": target_bundle,
        "unit_keys": unit_keys,
        "has_conflict": bool(conflicts),
        "conflict_affects_target": "target" in conflict_scopes or any(
            scope.startswith("unit:") for scope in conflict_scopes
        ),
    }


def lookup_cache_entries(
    cache_records: list[dict[str, Any]],
    target_id: str,
    cache_key: str,
    *,
    scope: str = "target",
    unit: str | None = None,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for record in cache_records:
        if record.get("target_id") != target_id:
            continue
        if record.get("scope", "target") != scope:
            continue
        if scope == "unit" and record.get("unit") != unit:
            continue
        if record.get("cache_key") != cache_key:
            continue
        if record.get("status", "available") not in {"available", "hit", "warm"}:
            continue
        matches.append(record)
    return sorted(matches, key=lambda record: str(record.get("cache_record_id", "")))


def key_basis_summary(bundle: dict[str, Any], matched: bool) -> list[dict[str, Any]]:
    return [
        {
            "component": component["component"],
            "digest": component["digest"],
            "source_declaration": component["source_declaration"],
            "normalization": component["normalization"],
            "match_basis": (
                "exact canonical component included in cache_key"
                if matched else
                "component used to compute current cache_key; no exact cache record"
            ),
        }
        for component in bundle["components"]
    ]

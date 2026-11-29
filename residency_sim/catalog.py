"""Model manifest parsing, normalization and dependency graph construction."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


class CatalogError(ValueError):
    """A deterministic business validation error for model manifests."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


def _positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CatalogError(
            "E_INVALID_MANIFEST",
            f"{field_name} 必须为正整数",
            {field_name: value},
        )
    return value


def _non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CatalogError(
            "E_INVALID_MANIFEST",
            f"{field_name} 必须为非负整数",
            {field_name: value},
        )
    return value


def _parse_shape(value: Any, group_id: str) -> tuple[int, ...]:
    if not isinstance(value, list) or not value:
        raise CatalogError(
            "E_INVALID_MANIFEST",
            "层张量 shape 必须为非空整数数组",
            {"group_id": group_id, "shape": value},
        )
    return tuple(_positive_int(item, f"{group_id}.shape") for item in value)


def _shape_product(shape: Iterable[int]) -> int:
    result = 1
    for dimension in shape:
        result *= dimension
    return result


@dataclass(frozen=True)
class LayerGroup:
    """A normalized layer group shared by one or more model versions."""

    group_id: str
    kind: str
    shape: tuple[int, ...]
    dtype_bytes: int
    parameter_bytes: int
    activation_peak_bytes: int
    versions: tuple[str, ...]
    initial_ref_count: int
    dependencies: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "kind": self.kind,
            "shape": list(self.shape),
            "dtype_bytes": self.dtype_bytes,
            "parameter_bytes": self.parameter_bytes,
            "activation_peak_bytes": self.activation_peak_bytes,
            "versions": list(self.versions),
            "initial_ref_count": self.initial_ref_count,
            "dependencies": list(self.dependencies),
        }


@dataclass(frozen=True)
class ModelVersion:
    """A normalized model version and its ordered layer-group references."""

    version: str
    domains: tuple[str, ...]
    groups: tuple[str, ...]
    shared_groups: tuple[str, ...]
    private_groups: tuple[str, ...]
    deadline_priority: dict[int, int]
    preference_rank: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "domains": list(self.domains),
            "groups": list(self.groups),
            "shared_groups": list(self.shared_groups),
            "private_groups": list(self.private_groups),
            "deadline_priority": {
                str(level): rank
                for level, rank in sorted(self.deadline_priority.items())
            },
        }


def _activation_for_length(
    base_activation_bytes: int, input_length: int, reference_input_length: int
) -> int:
    """Scale the manifest activation estimate linearly with request length."""

    return (
        base_activation_bytes * input_length + reference_input_length - 1
    ) // reference_input_length


@dataclass(frozen=True)
class Catalog:
    """Validated, normalized three-version model catalog."""

    versions: dict[str, ModelVersion]
    groups: dict[str, LayerGroup]
    domains: tuple[str, ...]
    device_memory_bytes: int
    shared_slot_capacity: int
    reference_input_length: int
    floor_quotas: dict[str, int]
    group_dependencies: tuple[tuple[str, str], ...] = ()
    source_seed: int | None = None

    def compatible_versions(self, domain: str) -> list[ModelVersion]:
        return [
            version
            for version in self.versions.values()
            if domain in version.domains
        ]

    def rank_versions(self, domain: str, deadline_level: int) -> list[ModelVersion]:
        candidates = self.compatible_versions(domain)
        candidates.sort(
            key=lambda version: (
                version.deadline_priority.get(deadline_level, 10**9),
                version.preference_rank,
                version.version,
            )
        )
        return candidates

    def select_version(
        self, domain: str, deadline_level: int
    ) -> tuple[ModelVersion | None, list[ModelVersion]]:
        ranked = self.rank_versions(domain, deadline_level)
        return (ranked[0] if ranked else None), ranked

    def required_groups(self, version: str) -> tuple[LayerGroup, ...]:
        model = self.versions[version]
        return tuple(self.groups[group_id] for group_id in model.groups)

    def activation_bytes(self, version: str, input_length: int) -> int:
        return sum(
            _activation_for_length(
                group.activation_peak_bytes,
                input_length,
                self.reference_input_length,
            )
            for group in self.required_groups(version)
        )

    def private_parameter_bytes(self, version: str) -> int:
        return sum(
            self.groups[group_id].parameter_bytes
            for group_id in self.versions[version].private_groups
        )

    def shared_parameter_bytes(self, version: str) -> int:
        return sum(
            self.groups[group_id].parameter_bytes
            for group_id in self.versions[version].shared_groups
        )

    def active_ref_count(self, group_id: str, active_versions: Iterable[str]) -> int:
        return sum(
            1
            for version in set(active_versions)
            if group_id in self.versions[version].groups
        )

    def version_map(self) -> dict[str, dict[str, Any]]:
        return {
            version_id: version.as_dict()
            for version_id, version in sorted(self.versions.items())
        }

    def group_map(self) -> dict[str, dict[str, Any]]:
        return {
            group_id: group.as_dict()
            for group_id, group in sorted(self.groups.items())
        }

    def normalized_graph(self) -> dict[str, Any]:
        groups = []
        for group in sorted(self.groups.values(), key=lambda item: item.group_id):
            groups.append(group.as_dict())

        version_edges = []
        for version in sorted(self.versions.values(), key=lambda item: item.version):
            for group_id in version.groups:
                version_edges.append(
                    {
                        "from": f"version:{version.version}",
                        "to": f"group:{group_id}",
                        "relation": "requires",
                    }
                )

        group_edges = [
            {
                "from": f"group:{source}",
                "to": f"group:{target}",
                "relation": "depends_on",
            }
            for source, target in sorted(self.group_dependencies)
        ]

        return {
            "schema_version": 1,
            "source_seed": self.source_seed,
            "device_memory_bytes": self.device_memory_bytes,
            "shared_slot_capacity": self.shared_slot_capacity,
            "reference_input_length": self.reference_input_length,
            "domains": list(self.domains),
            "floor_quotas": {
                domain: self.floor_quotas[domain] for domain in self.domains
            },
            "groups": groups,
            "versions": self.version_map(),
            "edges": version_edges,
            "group_dependencies": group_edges,
            "validation": {
                "status": "ok",
                "shape_conflicts": [],
                "version_count": len(self.versions),
                "group_count": len(self.groups),
            },
        }


def _normalize_version(
    raw: dict[str, Any],
    preference_rank: int,
    group_first_seen: dict[str, dict[str, Any]],
    dependencies: set[tuple[str, str]],
) -> tuple[ModelVersion, list[str]]:
    if not isinstance(raw, dict):
        raise CatalogError("E_INVALID_MANIFEST", "版本清单项必须为对象")
    version_id = raw.get("version")
    if not isinstance(version_id, str) or not version_id.strip():
        raise CatalogError("E_INVALID_MANIFEST", "版本必须具有非空 version 字段")
    version_id = version_id.strip()

    domains_raw = raw.get("domains")
    if not isinstance(domains_raw, list) or not domains_raw:
        raise CatalogError(
            "E_INVALID_MANIFEST",
            "模型版本 domains 必须为非空数组",
            {"version": version_id},
        )
    normalized_domains = [str(domain).strip() for domain in domains_raw]
    if any(not domain for domain in normalized_domains):
        raise CatalogError(
            "E_INVALID_MANIFEST",
            "模型版本 domains 不得包含空值",
            {"version": version_id},
        )
    if len(normalized_domains) != len(set(normalized_domains)):
        raise CatalogError(
            "E_INVALID_MANIFEST",
            "模型版本 domains 不得重复",
            {"version": version_id},
        )
    domains = tuple(sorted(set(normalized_domains)))

    layers_raw = raw.get("layers")
    if not isinstance(layers_raw, list) or not layers_raw:
        raise CatalogError(
            "E_INVALID_MANIFEST",
            "模型版本 layers 必须为非空数组",
            {"version": version_id},
        )

    group_ids: list[str] = []
    seen_in_version: set[str] = set()
    for layer in layers_raw:
        if not isinstance(layer, dict):
            raise CatalogError("E_INVALID_MANIFEST", "层组清单项必须为对象")
        group_id = layer.get("group")
        if not isinstance(group_id, str) or not group_id.strip():
            raise CatalogError(
                "E_INVALID_MANIFEST",
                "层组必须具有非空 group 字段",
                {"version": version_id},
            )
        group_id = group_id.strip()
        if group_id in seen_in_version:
            raise CatalogError(
                "E_DUPLICATE_GROUP",
                "同一模型版本内层组不得重复",
                {"version": version_id, "group_id": group_id},
            )
        seen_in_version.add(group_id)

        kind = layer.get("kind")
        if kind not in {"shared", "private"}:
            raise CatalogError(
                "E_INVALID_MANIFEST",
                "层组 kind 必须为 shared 或 private",
                {"version": version_id, "group_id": group_id, "kind": kind},
            )
        shape = _parse_shape(layer.get("shape"), group_id)
        dtype_bytes = _positive_int(
            layer.get("dtype_bytes", 2), f"{group_id}.dtype_bytes"
        )
        activation_peak_bytes = _non_negative_int(
            layer.get("activation_peak_bytes", 0),
            f"{group_id}.activation_peak_bytes",
        )
        parameter_bytes = _shape_product(shape) * dtype_bytes

        declared_parameter_bytes = layer.get("parameter_bytes")
        if declared_parameter_bytes is not None:
            declared_parameter_bytes = _non_negative_int(
                declared_parameter_bytes, f"{group_id}.parameter_bytes"
            )
            if declared_parameter_bytes != parameter_bytes:
                raise CatalogError(
                    "E_SIZE_CONFLICT",
                    "parameter_bytes 与 shape*dtype_bytes 不一致",
                    {
                        "version": version_id,
                        "group_id": group_id,
                        "declared": declared_parameter_bytes,
                        "computed": parameter_bytes,
                    },
                )

        first = group_first_seen.get(group_id)
        if first is not None:
            if first["shape"] != shape or first["dtype_bytes"] != dtype_bytes:
                raise CatalogError(
                    "E_SHAPE_CONFLICT",
                    "同一层组在不同版本间的张量形状或 dtype 不一致",
                    {
                        "group_id": group_id,
                        "first_version": first["version"],
                        "first_shape": list(first["shape"]),
                        "first_dtype_bytes": first["dtype_bytes"],
                        "conflict_version": version_id,
                        "conflict_shape": list(shape),
                        "conflict_dtype_bytes": dtype_bytes,
                    },
                )
            if first["kind"] != kind:
                raise CatalogError(
                    "E_KIND_CONFLICT",
                    "同一层组在不同版本间的 shared/private 类型不一致",
                    {
                        "group_id": group_id,
                        "first_version": first["version"],
                        "first_kind": first["kind"],
                        "conflict_version": version_id,
                        "conflict_kind": kind,
                    },
                )
            if first["activation_peak_bytes"] != activation_peak_bytes:
                raise CatalogError(
                    "E_ACTIVATION_CONFLICT",
                    "同一层组在不同版本间的激活峰值估算不一致",
                    {
                        "group_id": group_id,
                        "first_version": first["version"],
                        "first_activation_peak_bytes": first[
                            "activation_peak_bytes"
                        ],
                        "conflict_version": version_id,
                        "conflict_activation_peak_bytes": activation_peak_bytes,
                    },
                )
        else:
            group_first_seen[group_id] = {
                "version": version_id,
                "kind": kind,
                "shape": shape,
                "dtype_bytes": dtype_bytes,
                "activation_peak_bytes": activation_peak_bytes,
                "parameter_bytes": parameter_bytes,
                "versions": [],
            }
        group_first_seen[group_id]["versions"].append(version_id)

        depends_on_raw = layer.get("depends_on", [])
        if not isinstance(depends_on_raw, list):
            raise CatalogError(
                "E_INVALID_MANIFEST",
                "depends_on 必须为数组",
                {"version": version_id, "group_id": group_id},
            )
        depends_on = sorted({str(item) for item in depends_on_raw})
        for dependency in depends_on:
            if dependency == group_id:
                raise CatalogError(
                    "E_DEPENDENCY_CYCLE",
                    "层组不得依赖自身",
                    {"version": version_id, "group_id": group_id},
                )
            dependencies.add((group_id, dependency))
        group_ids.append(group_id)

    for group_id in group_ids:
        for dependency in sorted(
            dependency
            for source, dependency in dependencies
            if source == group_id
        ):
            if dependency not in seen_in_version:
                raise CatalogError(
                    "E_UNKNOWN_DEPENDENCY",
                    "depends_on 引用了当前版本不存在的层组",
                    {
                        "version": version_id,
                        "group_id": group_id,
                        "dependency": dependency,
                    },
                )

    priority_raw = raw.get("deadline_priority", {})
    if not isinstance(priority_raw, dict):
        raise CatalogError(
            "E_INVALID_MANIFEST",
            "deadline_priority 必须为对象",
            {"version": version_id},
        )
    deadline_priority: dict[int, int] = {}
    for level_raw, rank_raw in priority_raw.items():
        try:
            level = int(level_raw)
        except (TypeError, ValueError) as exc:
            raise CatalogError(
                "E_INVALID_MANIFEST",
                "deadline_priority 的键必须为整数期限等级",
                {"version": version_id, "level": level_raw},
            ) from exc
        deadline_priority[level] = _non_negative_int(
            rank_raw, f"{version_id}.deadline_priority.{level}"
        )

    shared_groups = tuple(
        group_id
        for group_id in group_ids
        if group_first_seen[group_id]["kind"] == "shared"
    )
    private_groups = tuple(
        group_id
        for group_id in group_ids
        if group_first_seen[group_id]["kind"] == "private"
    )
    return (
        ModelVersion(
            version=version_id,
            domains=domains,
            groups=tuple(group_ids),
            shared_groups=shared_groups,
            private_groups=private_groups,
            deadline_priority=deadline_priority,
            preference_rank=preference_rank,
        ),
        group_ids,
    )


def _has_dependency_cycle(edges: Iterable[tuple[str, str]]) -> bool:
    adjacency: dict[str, set[str]] = {}
    nodes: set[str] = set()
    for source, target in edges:
        adjacency.setdefault(source, set()).add(target)
        nodes.add(source)
        nodes.add(target)
    color: dict[str, int] = {node: 0 for node in nodes}

    def visit(node: str) -> bool:
        color[node] = 1
        for target in adjacency.get(node, ()):
            if color[target] == 1:
                return True
            if color[target] == 0 and visit(target):
                return True
        color[node] = 2
        return False

    return any(color[node] == 0 and visit(node) for node in sorted(nodes))


def build_catalog(raw: dict[str, Any], source_seed: int | None = None) -> Catalog:
    """Validate and normalize a raw catalog dictionary."""

    if not isinstance(raw, dict):
        raise CatalogError("E_INVALID_MANIFEST", "清单根节点必须为对象")
    versions_raw = raw.get("versions")
    if not isinstance(versions_raw, list) or not versions_raw:
        raise CatalogError("E_INVALID_MANIFEST", "versions 必须为非空数组")

    device_memory_bytes = _positive_int(
        raw.get("device_memory_bytes"), "device_memory_bytes"
    )
    shared_slot_capacity = _positive_int(
        raw.get("shared_slot_capacity", 1), "shared_slot_capacity"
    )
    reference_input_length = _positive_int(
        raw.get("reference_input_length", 128), "reference_input_length"
    )

    group_first_seen: dict[str, dict[str, Any]] = {}
    dependencies: set[tuple[str, str]] = set()
    versions: dict[str, ModelVersion] = {}
    for preference_rank, version_raw in enumerate(versions_raw):
        version, _ = _normalize_version(
            version_raw,
            preference_rank,
            group_first_seen,
            dependencies,
        )
        if version.version in versions:
            raise CatalogError(
                "E_DUPLICATE_VERSION",
                "模型版本标识不得重复",
                {"version": version.version},
            )
        versions[version.version] = version

    if _has_dependency_cycle(dependencies):
        raise CatalogError(
            "E_DEPENDENCY_CYCLE",
            "归一后的层组依赖图存在环",
            {"edges": sorted(dependencies)},
        )

    groups: dict[str, LayerGroup] = {}
    for group_id, item in group_first_seen.items():
        referenced_versions = tuple(sorted(set(item["versions"])))
        if item["kind"] == "private" and len(referenced_versions) > 1:
            raise CatalogError(
                "E_PRIVATE_GROUP_REUSED",
                "private 层组不得被多个模型版本复用",
                {"group_id": group_id, "versions": list(referenced_versions)},
            )
        groups[group_id] = LayerGroup(
            group_id=group_id,
            kind=item["kind"],
            shape=item["shape"],
            dtype_bytes=item["dtype_bytes"],
            parameter_bytes=item["parameter_bytes"],
            activation_peak_bytes=item["activation_peak_bytes"],
            versions=referenced_versions,
            initial_ref_count=len(referenced_versions),
            dependencies=tuple(
                sorted(
                    target
                    for source, target in dependencies
                    if source == group_id
                )
            ),
        )

    domains = tuple(
        sorted({domain for version in versions.values() for domain in version.domains})
    )
    floors_raw = raw.get("floor_quotas", {})
    if not isinstance(floors_raw, dict):
        raise CatalogError("E_INVALID_MANIFEST", "floor_quotas 必须为对象")
    floor_quotas: dict[str, int] = {}
    for domain in domains:
        floor_quotas[domain] = _non_negative_int(
            floors_raw.get(domain, 0), f"floor_quotas.{domain}"
        )
    if sum(floor_quotas.values()) > device_memory_bytes:
        raise CatalogError(
            "E_FLOOR_OVERSUBSCRIBED",
            "数据域保底配额之和超过设备显存上限",
            {
                "floor_total_bytes": sum(floor_quotas.values()),
                "device_memory_bytes": device_memory_bytes,
            },
        )

    return Catalog(
        versions=versions,
        groups=groups,
        domains=domains,
        device_memory_bytes=device_memory_bytes,
        shared_slot_capacity=shared_slot_capacity,
        reference_input_length=reference_input_length,
        floor_quotas=floor_quotas,
        group_dependencies=tuple(sorted(dependencies)),
        source_seed=source_seed,
    )


def load_catalog(path: str | Path) -> Catalog:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise CatalogError(
            "E_MANIFEST_IO", "无法读取模型清单", {"path": str(path)}
        ) from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(
            "E_MANIFEST_JSON",
            "模型清单不是合法 JSON",
            {"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    return build_catalog(raw)

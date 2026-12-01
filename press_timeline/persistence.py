"""Persistent output writers and version-safe graph replay."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from . import GRAPH_FORMAT, GRAPH_SCHEMA_VERSION, SUPPORTED_GRAPH_SCHEMA_VERSIONS
from .errors import SchemaCompatibilityError


def json_dump(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def write_text(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _csv_cell(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if value is None:
        return ""
    return value


def write_csv(path: str | Path, rows: list[dict[str, Any]],
              fieldnames: list[str] | None = None) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = []
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_cell(row.get(key, "")) for key in fieldnames})


def canonical_fingerprint(payload: Any) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def load_relation_graph(path: str | Path) -> dict[str, Any]:
    graph_path = Path(path)
    if not graph_path.exists():
        raise SchemaCompatibilityError(f"关系图文件不存在：{graph_path}")
    try:
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SchemaCompatibilityError(f"关系图不是合法 JSON：{exc}") from exc
    if not isinstance(graph, dict):
        raise SchemaCompatibilityError("关系图顶层结构必须是 JSON 对象")

    actual_format = graph.get("format")
    actual_version = graph.get("schema_version")
    if actual_format != GRAPH_FORMAT:
        raise SchemaCompatibilityError(
            f"文件格式标识为 {actual_format!r}，本工作台只读取 {GRAPH_FORMAT!r}；"
            "拒绝按未知或旧结构静默解读"
        )
    if actual_version not in SUPPORTED_GRAPH_SCHEMA_VERSIONS:
        if actual_version in {"0.1", "0.9", "1", "1.0.0"}:
            hint = "该文件来自旧版结构，需要先运行显式迁移或使用对应版本工作台"
        else:
            hint = "该版本高于或不属于当前受支持版本"
        raise SchemaCompatibilityError(
            f"关系图 schema_version={actual_version!r} 不受支持；"
            f"当前仅支持 {sorted(SUPPORTED_GRAPH_SCHEMA_VERSIONS)}。{hint}，拒绝静默按新格式解读"
        )
    validate_graph_structure(graph)
    return graph


def validate_graph_structure(graph: dict[str, Any]) -> None:
    required_keys = [
        "nodes",
        "temporal_before_edges",
        "co_temporal_edges",
        "co_temporal_groups",
        "unresolved_groups",
    ]
    for key in required_keys:
        if key not in graph:
            raise SchemaCompatibilityError(f"关系图缺少必需字段：{key}")
    nodes = graph["nodes"]
    if not isinstance(nodes, list):
        raise SchemaCompatibilityError("nodes 必须是数组")
    node_ids = [node.get("event_id") for node in nodes if isinstance(node, dict)]
    if len(node_ids) != len(set(node_ids)):
        raise SchemaCompatibilityError("关系图节点 event_id 存在重复")
    node_id_set = set(node_ids)

    for edge_collection in ("temporal_before_edges", "co_temporal_edges"):
        for edge in graph[edge_collection]:
            if edge.get("source") not in node_id_set or edge.get("target") not in node_id_set:
                raise SchemaCompatibilityError(
                    f"{edge_collection} 中存在引用未知事件节点的边：{edge.get('edge_id')}"
                )
    for group in graph["co_temporal_groups"]:
        for event_id in group.get("member_event_ids", []):
            if event_id not in node_id_set:
                raise SchemaCompatibilityError(
                    f"共时分组 {group.get('group_id')} 引用未知事件 {event_id}"
                )
    for group in graph["unresolved_groups"]:
        for event_id in group.get("member_event_ids", []):
            if event_id not in node_id_set:
                raise SchemaCompatibilityError(
                    f"无法排序分组 {group.get('group_id')} 引用未知事件 {event_id}"
                )


def replay_graph_file(path: str | Path, write_check: bool = True) -> dict[str, Any]:
    graph_path = Path(path)
    graph = load_relation_graph(graph_path)
    check = {
        "graph_path": str(graph_path),
        "format": graph.get("format"),
        "schema_version": graph.get("schema_version"),
        "validated": True,
        "node_count": len(graph.get("nodes", [])),
        "temporal_before_edge_count": len(graph.get("temporal_before_edges", [])),
        "co_temporal_edge_count": len(graph.get("co_temporal_edges", [])),
        "co_temporal_group_count": len(graph.get("co_temporal_groups", [])),
        "unresolved_group_count": len(graph.get("unresolved_groups", [])),
        "fingerprint": canonical_fingerprint(graph),
        "field_consistency": "event_id/intervals/edges/groups passed schema reference checks",
    }
    if write_check:
        check_path = graph_path.parent / "replay_check.json"
        json_dump(check_path, check)
    return check


def verify_written_graph(graph: dict[str, Any], graph_path: str | Path) -> dict[str, Any]:
    reloaded = load_relation_graph(graph_path)
    roundtrip_exact = reloaded == graph
    fingerprint_before = canonical_fingerprint(graph)
    fingerprint_after = canonical_fingerprint(reloaded)
    check = {
        "graph_path": str(graph_path),
        "format": graph.get("format"),
        "schema_version": graph.get("schema_version"),
        "validated": True,
        "roundtrip_exact": roundtrip_exact,
        "fingerprint_before_write": fingerprint_before,
        "fingerprint_after_reload": fingerprint_after,
        "fingerprint": fingerprint_after,
        "event_id_consistent": [node["event_id"] for node in graph["nodes"]]
        == [node["event_id"] for node in reloaded["nodes"]],
        "before_edges_consistent": graph["temporal_before_edges"] == reloaded["temporal_before_edges"],
        "co_temporal_groups_consistent": graph["co_temporal_groups"] == reloaded["co_temporal_groups"],
    }
    if not roundtrip_exact or fingerprint_before != fingerprint_after:
        raise SchemaCompatibilityError("关系图写出后重读与内存对象不一致")
    return check

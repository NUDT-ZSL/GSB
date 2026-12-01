"""Strict whole-input validation before any planning is attempted."""

from __future__ import annotations

from typing import Any

from .errors import ValidationError, issue
from .model import normalize_sha256, parse_int


def _positive_int(value: Any) -> bool:
    parsed = parse_int(value)
    return parsed is not None and parsed > 0


def _non_negative_int(value: Any) -> bool:
    parsed = parse_int(value)
    return parsed is not None and parsed >= 0


def validate_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Return a normalized scenario or raise :class:`ValidationError`.

    Validation is intentionally whole-document: callers must not write a plan
    when any issue is returned.
    """

    issues: list[dict[str, Any]] = []
    chunks_raw = scenario.get("chunks")
    nodes_raw = scenario.get("nodes")
    terminals_raw = scenario.get("terminals", [])
    if not isinstance(chunks_raw, list):
        issues.append(issue("FM-1009", "chunks", "chunks 必须是数组"))
        chunks_raw = []
    if not isinstance(nodes_raw, list):
        issues.append(issue("FM-1009", "nodes", "nodes 必须是数组"))
        nodes_raw = []
    if not isinstance(terminals_raw, list):
        issues.append(issue("FM-1009", "terminals", "terminals 必须是数组"))
        terminals_raw = []

    if not chunks_raw:
        issues.append(issue("FM-1009", "chunks", "分片清单不能为空"))
    if not nodes_raw:
        issues.append(issue("FM-1009", "nodes", "节点分布不能为空"))

    nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for index, raw_node in enumerate(nodes_raw):
        path = f"nodes[{index}]"
        if not isinstance(raw_node, dict):
            issues.append(issue("FM-1009", f"{path}", "节点记录必须是对象"))
            continue
        node_id = raw_node.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            issues.append(issue("FM-1009", f"{path}.id", "节点标识必须是非空字符串"))
            continue
        node_id = node_id.strip()
        if node_id in node_ids:
            issues.append(
                issue(
                    "FM-1006",
                    f"{path}.id",
                    f"节点标识重复: {node_id}",
                    node_id=node_id,
                )
            )
            continue
        node_ids.add(node_id)
        capacity = raw_node.get("capacity_bytes")
        if not _positive_int(capacity):
            issues.append(
                issue(
                    "FM-1005",
                    f"{path}.capacity_bytes",
                    f"节点 {node_id} 容量必须为正整数",
                    node_id=node_id,
                )
            )
        node = dict(raw_node)
        node["id"] = node_id
        node["capacity_bytes"] = parse_int(capacity)
        node["accepting_migrations"] = bool(
            raw_node.get("accepting_migrations", raw_node.get("accepting", True))
        )
        if "chunk_ids" in node and not isinstance(node["chunk_ids"], list):
            issues.append(
                issue(
                    "FM-1009",
                    f"{path}.chunk_ids",
                    "节点 chunk_ids 必须是数组",
                    node_id=node_id,
                )
            )
        nodes.append(node)

    terminals: list[dict[str, Any]] = []
    terminal_ids: set[str] = set()
    for index, raw_terminal in enumerate(terminals_raw):
        path = f"terminals[{index}]"
        if not isinstance(raw_terminal, dict):
            issues.append(issue("FM-1009", path, "终端记录必须是对象"))
            continue
        terminal_id = raw_terminal.get("id")
        if not isinstance(terminal_id, str) or not terminal_id.strip():
            issues.append(issue("FM-1009", f"{path}.id", "终端标识必须是非空字符串"))
            continue
        terminal_id = terminal_id.strip()
        if terminal_id in terminal_ids:
            issues.append(
                issue(
                    "FM-1010",
                    f"{path}.id",
                    f"终端标识重复: {terminal_id}",
                    terminal_id=terminal_id,
                )
            )
            continue
        terminal_ids.add(terminal_id)
        terminal = dict(raw_terminal)
        terminal["id"] = terminal_id
        terminal["is_new"] = bool(
            raw_terminal.get("is_new", raw_terminal.get("new_event", False))
            or raw_terminal.get("status") == "new"
        )
        terminal["failed"] = bool(
            raw_terminal.get("failed", raw_terminal.get("failed_event", False))
            or raw_terminal.get("status") in {"failed", "fault", "faulted"}
        )
        terminals.append(terminal)

    terminal_marker = scenario.get("_terminals_provided")
    if terminal_marker is None:
        terminal_marker = scenario.get("terminals_supplied")
    if terminal_marker is None:
        terminal_marker = "terminals" in scenario
    explicit_terminal_file = bool(terminal_marker)
    if not explicit_terminal_file and not terminal_ids:
        for chunk in chunks_raw:
            if isinstance(chunk, dict) and isinstance(chunk.get("terminal_id"), str):
                term_id = chunk["terminal_id"].strip()
                if term_id and term_id not in terminal_ids:
                    terminal_ids.add(term_id)
                    terminals.append({"id": term_id, "is_new": False, "failed": False})

    node_chunk_owner: dict[str, str] = {}
    for node in nodes:
        for chunk_id in node.get("chunk_ids", []) or []:
            if not isinstance(chunk_id, str):
                issues.append(
                    issue(
                        "FM-1009",
                        f"nodes.{node['id']}.chunk_ids",
                        "chunk_ids 中的标识必须是字符串",
                        node_id=node["id"],
                    )
                )
                continue
            if chunk_id in node_chunk_owner:
                issues.append(
                    issue(
                        "FM-1012",
                        f"nodes.{node['id']}.chunk_ids",
                        f"分片 {chunk_id} 被分配到多个节点",
                        chunk_id=chunk_id,
                        node_id=node["id"],
                    )
                )
            else:
                node_chunk_owner[chunk_id] = node["id"]

    chunks: list[dict[str, Any]] = []
    chunk_ids: set[str] = set()
    for index, raw_chunk in enumerate(chunks_raw):
        path = f"chunks[{index}]"
        if not isinstance(raw_chunk, dict):
            issues.append(issue("FM-1009", path, "分片记录必须是对象"))
            continue
        chunk_id = raw_chunk.get("id")
        if not isinstance(chunk_id, str) or not chunk_id.strip():
            issues.append(issue("FM-1009", f"{path}.id", "分片标识必须是非空字符串"))
            continue
        chunk_id = chunk_id.strip()
        if chunk_id in chunk_ids:
            issues.append(
                issue(
                    "FM-1001",
                    f"{path}.id",
                    f"分片标识重复: {chunk_id}",
                    chunk_id=chunk_id,
                )
            )
            continue
        chunk_ids.add(chunk_id)
        chunk = dict(raw_chunk)
        chunk["id"] = chunk_id

        size = parse_int(raw_chunk.get("size_bytes"))
        if size is None or size <= 0:
            issues.append(
                issue(
                    "FM-1002",
                    f"{path}.size_bytes",
                    f"分片 {chunk_id} 大小必须为正整数",
                    chunk_id=chunk_id,
                )
            )
            chunk["size_bytes"] = size
        else:
            chunk["size_bytes"] = size

        checksum_raw = raw_chunk.get("checksum", raw_chunk.get("sha256"))
        checksum = normalize_sha256(checksum_raw)
        if checksum is None:
            issues.append(
                issue(
                    "FM-1003",
                    f"{path}.checksum",
                    f"分片 {chunk_id} 校验和格式非法，应为 64 位 SHA-256",
                    chunk_id=chunk_id,
                )
            )
        else:
            chunk["sha256"] = checksum
            chunk["checksum"] = f"sha256:{checksum}"

        terminal_id = raw_chunk.get("terminal_id")
        if not isinstance(terminal_id, str) or not terminal_id.strip():
            issues.append(
                issue(
                    "FM-1013",
                    f"{path}.terminal_id",
                    f"分片 {chunk_id} 缺少所属终端引用",
                    chunk_id=chunk_id,
                )
            )
        else:
            terminal_id = terminal_id.strip()
            chunk["terminal_id"] = terminal_id
            if explicit_terminal_file and terminal_id not in terminal_ids:
                issues.append(
                    issue(
                        "FM-1004",
                        f"{path}.terminal_id",
                        f"分片 {chunk_id} 引用了不存在的终端 {terminal_id}",
                        chunk_id=chunk_id,
                        terminal_id=terminal_id,
                    )
                )

        node_id = raw_chunk.get("node_id")
        if node_id is None:
            node_id = node_chunk_owner.get(chunk_id)
        if not isinstance(node_id, str) or not node_id.strip():
            issues.append(
                issue(
                    "FM-1007",
                    f"{path}.node_id",
                    f"分片 {chunk_id} 缺少有效的源节点引用",
                    chunk_id=chunk_id,
                )
            )
        else:
            node_id = node_id.strip()
            chunk["node_id"] = node_id
            if node_id not in node_ids:
                issues.append(
                    issue(
                        "FM-1007",
                        f"{path}.node_id",
                        f"分片 {chunk_id} 引用了不存在的源节点 {node_id}",
                        chunk_id=chunk_id,
                        node_id=node_id,
                        terminal_id=terminal_id if isinstance(terminal_id, str) else None,
                    )
                )
            owner = node_chunk_owner.get(chunk_id)
            if owner and owner != node_id:
                issues.append(
                    issue(
                        "FM-1012",
                        f"{path}.node_id",
                        f"分片 {chunk_id} 的 node_id 与节点 chunk_ids 不一致",
                        chunk_id=chunk_id,
                        node_id=node_id,
                    )
                )

        duration = parse_int(raw_chunk.get("duration_seconds", 0))
        if duration is None or duration < 0:
            issues.append(
                issue(
                    "FM-1009",
                    f"{path}.duration_seconds",
                    f"分片 {chunk_id} 录音时长必须是非负整数",
                    chunk_id=chunk_id,
                )
            )
            duration = 0
        chunk["duration_seconds"] = duration
        chunks.append(chunk)

    bandwidth = scenario.get("bandwidth", {})
    if bandwidth is None:
        bandwidth = {}
    if not isinstance(bandwidth, dict):
        issues.append(issue("FM-1008", "bandwidth", "bandwidth 必须是对象"))
        bandwidth = {}
    limit = parse_int(bandwidth.get("uplink_limit_bps", 1_000_000_000))
    if limit is None or limit <= 0:
        issues.append(
            issue("FM-1008", "bandwidth.uplink_limit_bps", "上行带宽上限必须为正整数")
        )
    batch_seconds = bandwidth.get(
        "batch_seconds", bandwidth.get("sample_interval_seconds", 60)
    )
    if not isinstance(batch_seconds, (int, float)) or isinstance(batch_seconds, bool):
        issues.append(issue("FM-1008", "bandwidth.batch_seconds", "批次时长必须为正数"))
        batch_seconds = 60
    elif batch_seconds <= 0:
        issues.append(issue("FM-1008", "bandwidth.batch_seconds", "批次时长必须为正数"))
        batch_seconds = 60
    reserve = bandwidth.get("migration_reserve_ratio", 1.0)
    if not isinstance(reserve, (int, float)) or isinstance(reserve, bool):
        issues.append(
            issue("FM-1008", "bandwidth.migration_reserve_ratio", "带宽保留比例必须是数字")
        )
        reserve = 1.0
    elif reserve <= 0 or reserve > 1:
        issues.append(
            issue(
                "FM-1008",
                "bandwidth.migration_reserve_ratio",
                "带宽保留比例必须在 (0, 1] 区间",
            )
        )
        reserve = min(1.0, max(0.0, float(reserve)))

    def validate_profile(profile: dict[str, Any], path: str) -> None:
        profile_limit = parse_int(profile.get("uplink_limit_bps", limit))
        if profile_limit is None or profile_limit <= 0:
            issues.append(
                issue(
                    "FM-1008",
                    f"{path}.uplink_limit_bps",
                    "节点上行带宽上限必须为正整数",
                )
            )
        samples = profile.get("upload_usage_bps", bandwidth.get("upload_usage_bps", 0))
        if not isinstance(samples, list):
            samples = [samples]
        for sample_index, sample in enumerate(samples):
            if not _non_negative_int(sample):
                issues.append(
                    issue(
                        "FM-1008",
                        f"{path}.upload_usage_bps[{sample_index}]",
                        "上传占用必须是非负整数",
                    )
                )

    validate_profile(bandwidth, "bandwidth")
    node_profiles = bandwidth.get("node_profiles", {})
    if not isinstance(node_profiles, dict):
        issues.append(
            issue("FM-1008", "bandwidth.node_profiles", "node_profiles 必须是对象")
        )
    else:
        for node_id, profile in node_profiles.items():
            if node_id not in node_ids:
                issues.append(
                    issue(
                        "FM-1008",
                        f"bandwidth.node_profiles.{node_id}",
                        f"带宽配置引用了不存在的节点 {node_id}",
                        node_id=node_id,
                    )
                )
            if not isinstance(profile, dict):
                issues.append(
                    issue(
                        "FM-1008",
                        f"bandwidth.node_profiles.{node_id}",
                        "节点带宽配置必须是对象",
                        node_id=node_id,
                    )
                )
                continue
            validate_profile(profile, f"bandwidth.node_profiles.{node_id}")
    for node in nodes:
        if "uplink_limit_bps" in node or "upload_usage_bps" in node:
            validate_profile(node, f"nodes.{node['id']}")

    events_raw = scenario.get("events", [])
    if not isinstance(events_raw, list):
        issues.append(issue("FM-1011", "events", "events 必须是数组"))
        events_raw = []
    events: list[dict[str, Any]] = []
    for index, raw_event in enumerate(events_raw):
        path = f"events[{index}]"
        if not isinstance(raw_event, dict):
            issues.append(issue("FM-1011", path, "事件必须是对象"))
            continue
        event = dict(raw_event)
        event_type = event.get("type")
        if event_type not in {"terminal_added", "terminal_failed", "upload_change"}:
            issues.append(
                issue(
                    "FM-1011",
                    f"{path}.type",
                    "事件类型必须是 terminal_added、terminal_failed 或 upload_change",
                )
            )
            continue
        batch = event.get("at_batch", event.get("batch", 0))
        if not _non_negative_int(batch):
            issues.append(issue("FM-1011", f"{path}.at_batch", "事件批次必须是非负整数"))
            event["at_batch"] = 0
        else:
            event["at_batch"] = int(batch)
        event_type_node = event.get("node_id")
        if event_type_node is not None and (
            not isinstance(event_type_node, str) or event_type_node not in node_ids
        ):
            issues.append(
                issue(
                    "FM-1011",
                    f"{path}.node_id",
                    "事件引用了不存在的节点",
                    node_id=str(event_type_node),
                )
            )
        terminal_ref = event.get("terminal_id")
        if event_type in {"terminal_added", "terminal_failed"}:
            if not isinstance(terminal_ref, str) or not terminal_ref.strip():
                issues.append(
                    issue("FM-1011", f"{path}.terminal_id", "终端事件缺少 terminal_id")
                )
            else:
                event["terminal_id"] = terminal_ref.strip()
                if event_type == "terminal_failed" and terminal_ref not in terminal_ids:
                    issues.append(
                        issue(
                            "FM-1004",
                            f"{path}.terminal_id",
                            f"失败事件引用了不存在的终端 {terminal_ref}",
                            terminal_id=terminal_ref,
                        )
                    )
        if event_type == "upload_change":
            if event_type_node is None:
                issues.append(
                    issue("FM-1011", f"{path}.node_id", "带宽变更事件必须指定 node_id")
                )
            if not isinstance(event.get("upload_usage_delta_bps"), int) or isinstance(
                event.get("upload_usage_delta_bps"), bool
            ):
                issues.append(
                    issue(
                        "FM-1011",
                        f"{path}.upload_usage_delta_bps",
                        "带宽变更事件必须提供整数 upload_usage_delta_bps",
                    )
                )
        elif "upload_usage_delta_bps" in event and (
            not isinstance(event["upload_usage_delta_bps"], int)
            or isinstance(event["upload_usage_delta_bps"], bool)
        ):
            issues.append(
                issue(
                    "FM-1011",
                    f"{path}.upload_usage_delta_bps",
                    "事件上传占用增量必须是整数",
                )
            )
        events.append(event)
    events.sort(
        key=lambda item: (
            int(item.get("at_batch", 0)),
            str(item.get("type", "")),
            str(item.get("terminal_id", item.get("node_id", ""))),
        )
    )

    if issues:
        issues.sort(key=lambda item: (item["code"], item["field"], item.get("message", "")))
        raise ValidationError(issues)

    normalized = dict(scenario)
    normalized["schema_version"] = 1
    normalized["chunks"] = chunks
    normalized["nodes"] = nodes
    normalized["terminals"] = terminals
    normalized["events"] = events
    normalized["bandwidth"] = dict(bandwidth)
    normalized["bandwidth"]["uplink_limit_bps"] = limit
    normalized["bandwidth"]["batch_seconds"] = batch_seconds
    normalized["bandwidth"]["migration_reserve_ratio"] = reserve
    normalized["terminals_supplied"] = explicit_terminal_file
    normalized.pop("_source_paths", None)
    normalized.pop("_terminals_provided", None)
    return normalized


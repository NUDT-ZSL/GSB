"""Load and validate the local JSON/JSONL sample bundle."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .errors import (
    E_BUDGET_INVALID,
    E_DEPENDENCY_CYCLE,
    E_DEPENDENCY_SOURCE_UNKNOWN,
    E_DIGEST_LENGTH_INVALID,
    E_INPUT_JSON_INVALID,
    E_INPUT_NOT_FOUND,
    E_MANIFEST_DUPLICATE_SHARD,
    E_POLICY_INVALID,
    E_SEQ_REGRESSION,
    E_TERMINAL_REFERENCE_INVALID,
    E_BANDWIDTH_INVALID,
    BusinessError,
)
from .model import (
    FaultRule,
    InputBundle,
    Policy,
    RepairEvent,
    Shard,
    Terminal,
    canonical_fingerprint,
    read_json,
    read_jsonl,
)

KNOWN_INPUT_FILES = (
    "manifest.json",
    "terminals.json",
    "policy.json",
    "events.jsonl",
    "transfer_faults.json",
)

HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
KNOWN_EVENT_TYPES = {
    "terminal_online",
    "terminal_offline",
    "terminal_added",
    "budget_append",
}
KNOWN_FAULT_OUTCOMES = {"digest_mismatch", "missing"}


def _require_object(value: Any, what: str, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BusinessError(
            E_INPUT_JSON_INVALID,
            f"{what} 必须是 JSON 对象",
            details={"path": str(path), "actual_type": type(value).__name__},
        )
    return value


def _non_negative_int(value: Any, field: str, code: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BusinessError(code, f"字段 {field} 必须是整数", details={"field": field, "value": value})
    if value < minimum:
        raise BusinessError(code, f"字段 {field} 不得小于 {minimum}", details={"field": field, "value": value})
    return value


def load_input(input_dir: str | Path) -> InputBundle:
    root = Path(input_dir)
    if not root.exists() or not root.is_dir():
        raise BusinessError(E_INPUT_NOT_FOUND, f"输入样本目录不存在: {root}", details={"path": str(root)})

    manifest_path = root / "manifest.json"
    terminals_path = root / "terminals.json"
    policy_path = root / "policy.json"
    if not manifest_path.is_file():
        raise BusinessError(E_INPUT_NOT_FOUND, f"缺少分片清单: {manifest_path}", details={"path": str(manifest_path)})
    if not terminals_path.is_file():
        raise BusinessError(E_INPUT_NOT_FOUND, f"缺少终端状态: {terminals_path}", details={"path": str(terminals_path)})
    if not policy_path.is_file():
        raise BusinessError(E_INPUT_NOT_FOUND, f"缺少策略文件: {policy_path}", details={"path": str(policy_path)})

    try:
        manifest_doc = read_json(manifest_path)
    except json.JSONDecodeError as exc:
        raise BusinessError(E_INPUT_JSON_INVALID, f"manifest.json 不是合法 JSON: {exc.msg}", details={"path": str(manifest_path), "line": exc.lineno}) from exc
    try:
        terminals_doc = read_json(terminals_path)
    except json.JSONDecodeError as exc:
        raise BusinessError(E_INPUT_JSON_INVALID, f"terminals.json 不是合法 JSON: {exc.msg}", details={"path": str(terminals_path), "line": exc.lineno}) from exc
    try:
        policy_doc = read_json(policy_path)
    except json.JSONDecodeError as exc:
        raise BusinessError(E_INPUT_JSON_INVALID, f"policy.json 不是合法 JSON: {exc.msg}", details={"path": str(policy_path), "line": exc.lineno}) from exc

    manifest_doc = _require_object(manifest_doc, "分片清单", manifest_path)
    terminals_doc = _require_object(terminals_doc, "终端状态", terminals_path)
    policy_doc = _require_object(policy_doc, "回填策略", policy_path)

    raw_shards = manifest_doc.get("shards")
    if not isinstance(raw_shards, list) or not raw_shards:
        raise BusinessError(E_INPUT_JSON_INVALID, "manifest.shards 必须是非空数组", details={"path": str(manifest_path)})
    raw_terminals = terminals_doc.get("terminals")
    if not isinstance(raw_terminals, list) or not raw_terminals:
        raise BusinessError(E_INPUT_JSON_INVALID, "terminals.terminals 必须是非空数组", details={"path": str(terminals_path)})

    digest_length = _non_negative_int(
        policy_doc.get("digest_hex_length", manifest_doc.get("digest_hex_length", 64)),
        "digest_hex_length",
        E_POLICY_INVALID,
        minimum=1,
    )
    seed = int(manifest_doc.get("seed", 20261205))

    shards: list[Shard] = []
    parsed_entries: list[dict[str, Any]] = []
    seen_shard_ids: set[str] = set()
    previous_seq_by_terminal: dict[str, int] = {}

    for index, row in enumerate(raw_shards, start=1):
        if not isinstance(row, dict):
            raise BusinessError(E_INPUT_JSON_INVALID, f"第 {index} 条分片记录不是对象", details={"index": index})
        shard_id = row.get("shard_id")
        terminal_id = row.get("terminal_id")
        category = row.get("category", "unknown")
        digest = row.get("digest")
        if not isinstance(shard_id, str) or not shard_id:
            raise BusinessError(E_INPUT_JSON_INVALID, f"第 {index} 条记录缺少合法 shard_id", details={"index": index, "row": row})
        if not isinstance(terminal_id, str) or not terminal_id:
            raise BusinessError(E_INPUT_JSON_INVALID, f"分片 {shard_id} 缺少合法 terminal_id", details={"shard_id": shard_id})
        bytes_size = _non_negative_int(row.get("bytes"), f"shard[{shard_id}].bytes", E_INPUT_JSON_INVALID, minimum=1)
        commit_seq = _non_negative_int(row.get("commit_seq"), f"shard[{shard_id}].commit_seq", E_INPUT_JSON_INVALID)
        if not isinstance(digest, str) or len(digest) != digest_length:
            raise BusinessError(
                E_DIGEST_LENGTH_INVALID,
                f"分片 {shard_id} 的摘要长度非法：期望 {digest_length} 个十六进制字符，实际 {len(digest) if isinstance(digest, str) else '非字符串'}",
                details={
                    "shard_id": shard_id,
                    "expected_length": digest_length,
                    "actual_length": len(digest) if isinstance(digest, str) else None,
                },
                parsed_entries=parsed_entries,
            )
        if not HEX_RE.fullmatch(digest):
            raise BusinessError(
                E_DIGEST_LENGTH_INVALID,
                f"分片 {shard_id} 的摘要不是合法十六进制字符串",
                details={"shard_id": shard_id, "digest": digest},
                parsed_entries=parsed_entries,
            )

        if shard_id in seen_shard_ids:
            existing = next(item for item in shards if item.shard_id == shard_id)
            raise BusinessError(
                E_MANIFEST_DUPLICATE_SHARD,
                f"重复分片标识 {shard_id}：内核拒绝静默覆盖已有索引",
                details={
                    "shard_id": shard_id,
                    "first_terminal_id": existing.terminal_id,
                    "duplicate_terminal_id": terminal_id,
                    "first_commit_seq": existing.commit_seq,
                    "duplicate_commit_seq": commit_seq,
                    "manifest_index": index,
                },
                parsed_entries=parsed_entries + [row],
            )

        previous_seq = previous_seq_by_terminal.get(terminal_id)
        if previous_seq is not None and commit_seq < previous_seq:
            raise BusinessError(
                E_SEQ_REGRESSION,
                f"终端 {terminal_id} 的分片提交序号回退：{previous_seq} -> {commit_seq}（分片 {shard_id}）",
                details={
                    "terminal_id": terminal_id,
                    "shard_id": shard_id,
                    "previous_commit_seq": previous_seq,
                    "current_commit_seq": commit_seq,
                    "manifest_index": index,
                },
                parsed_entries=parsed_entries,
            )

        shard = Shard(
            shard_id=shard_id,
            terminal_id=terminal_id,
            category=str(category),
            bytes=bytes_size,
            digest=digest.lower(),
            commit_seq=commit_seq,
        )
        shards.append(shard)
        parsed_entries.append(shard.to_dict())
        seen_shard_ids.add(shard_id)
        previous_seq_by_terminal[terminal_id] = commit_seq

    terminals: list[Terminal] = []
    seen_terminal_ids: set[str] = set()
    shard_map = {shard.shard_id: shard for shard in shards}
    for index, row in enumerate(raw_terminals, start=1):
        if not isinstance(row, dict):
            raise BusinessError(E_INPUT_JSON_INVALID, f"第 {index} 条终端记录不是对象", details={"index": index})
        terminal_id = row.get("terminal_id")
        if not isinstance(terminal_id, str) or not terminal_id:
            raise BusinessError(E_INPUT_JSON_INVALID, f"第 {index} 条终端记录缺少 terminal_id", details={"index": index})
        if terminal_id in seen_terminal_ids:
            raise BusinessError(
                E_TERMINAL_REFERENCE_INVALID,
                f"重复终端标识 {terminal_id}",
                details={"terminal_id": terminal_id, "index": index},
            )
        urgency = _non_negative_int(row.get("urgency_weight"), f"terminal[{terminal_id}].urgency_weight", E_POLICY_INVALID)
        last_seq = _non_negative_int(row.get("last_commit_seq"), f"terminal[{terminal_id}].last_commit_seq", E_INPUT_JSON_INVALID)
        held = row.get("held_shards", [])
        if not isinstance(held, list) or not all(isinstance(item, str) for item in held):
            raise BusinessError(E_TERMINAL_REFERENCE_INVALID, f"终端 {terminal_id} 的 held_shards 必须是字符串数组", details={"terminal_id": terminal_id})
        for held_id in held:
            shard = shard_map.get(held_id)
            if shard is None:
                raise BusinessError(
                    E_TERMINAL_REFERENCE_INVALID,
                    f"终端 {terminal_id} 持有未知分片 {held_id}",
                    details={"terminal_id": terminal_id, "shard_id": held_id},
                )
            if shard.terminal_id != terminal_id:
                raise BusinessError(
                    E_TERMINAL_REFERENCE_INVALID,
                    f"持有分片 {held_id} 归属终端 {shard.terminal_id}，与终端 {terminal_id} 不一致",
                    details={"terminal_id": terminal_id, "shard_id": held_id, "owner_terminal_id": shard.terminal_id},
                )
        source_id = row.get("source_id", "CENTRAL")
        if not isinstance(source_id, str) or not source_id:
            raise BusinessError(E_TERMINAL_REFERENCE_INVALID, f"终端 {terminal_id} 的 source_id 非法", details={"terminal_id": terminal_id})
        online = bool(row.get("online", True))
        terminals.append(
            Terminal(
                terminal_id=terminal_id,
                name=str(row.get("name", terminal_id)),
                urgency_weight=urgency,
                last_commit_seq=last_seq,
                held_shards=list(held),
                source_id=source_id,
                online=online,
            )
        )
        seen_terminal_ids.add(terminal_id)

    read_budget = _non_negative_int(policy_doc.get("read_budget_bytes"), "policy.read_budget_bytes", E_BUDGET_INVALID)
    bandwidth_cap = _non_negative_int(policy_doc.get("batch_bandwidth_bytes"), "policy.batch_bandwidth_bytes", E_BANDWIDTH_INVALID, minimum=1)
    rate_limit = _non_negative_int(
        policy_doc.get("backfill_rate_bytes_per_sec", 1_000_000),
        "policy.backfill_rate_bytes_per_sec",
        E_POLICY_INVALID,
        minimum=1,
    )
    digest_length_policy = _non_negative_int(policy_doc.get("digest_hex_length", digest_length), "policy.digest_hex_length", E_POLICY_INVALID, minimum=1)
    if digest_length_policy != digest_length:
        raise BusinessError(
            E_POLICY_INVALID,
            "manifest 与 policy 的摘要长度声明不一致",
            details={"manifest_digest_length": digest_length, "policy_digest_length": digest_length_policy},
        )
    logical_seconds = policy_doc.get("logical_batch_seconds", 1.0)
    if isinstance(logical_seconds, bool) or not isinstance(logical_seconds, (int, float)) or logical_seconds <= 0:
        raise BusinessError(E_POLICY_INVALID, "policy.logical_batch_seconds 必须是正数", details={"value": logical_seconds})
    max_attempts = _non_negative_int(policy_doc.get("max_attempts", 5), "policy.max_attempts", E_POLICY_INVALID, minimum=1)
    policy = Policy(
        read_budget_bytes=read_budget,
        batch_bandwidth_bytes=bandwidth_cap,
        backfill_rate_bytes_per_sec=rate_limit,
        digest_length=digest_length_policy,
        digest_algorithm=str(policy_doc.get("digest_algorithm", "sha256")),
        logical_batch_seconds=float(logical_seconds),
        max_attempts=max_attempts,
    )

    event_rows = read_jsonl(root / "events.jsonl")
    events: list[RepairEvent] = []
    seen_event_seqs: set[int] = set()
    for row in event_rows:
        seq = _non_negative_int(row.get("event_seq"), "event.event_seq", E_INPUT_JSON_INVALID)
        if seq in seen_event_seqs:
            raise BusinessError(E_INPUT_JSON_INVALID, f"事件序号重复: {seq}", details={"event_seq": seq})
        logical_time = row.get("logical_time")
        if isinstance(logical_time, bool) or not isinstance(logical_time, (int, float)) or logical_time < 0:
            raise BusinessError(E_INPUT_JSON_INVALID, f"事件 {seq} 的 logical_time 必须是非负数值", details={"event_seq": seq, "value": logical_time})
        event_type = row.get("type")
        if event_type not in KNOWN_EVENT_TYPES:
            raise BusinessError(
                E_INPUT_JSON_INVALID,
                f"事件 {seq} 类型未知: {event_type}",
                details={"event_seq": seq, "type": event_type, "known": sorted(KNOWN_EVENT_TYPES)},
            )
        terminal_id = row.get("terminal_id")
        if terminal_id is not None and (not isinstance(terminal_id, str) or not terminal_id):
            raise BusinessError(E_INPUT_JSON_INVALID, f"事件 {seq} 的 terminal_id 非法", details={"event_seq": seq})
        amount = row.get("amount")
        if amount is not None:
            amount = _non_negative_int(amount, f"event[{seq}].amount", E_BUDGET_INVALID)
        payload = {key: value for key, value in row.items() if key not in {"event_seq", "logical_time", "type", "terminal_id", "amount"}}
        events.append(
            RepairEvent(
                event_seq=seq,
                logical_time=float(logical_time),
                type=str(event_type),
                terminal_id=terminal_id,
                amount=amount,
                payload=payload,
            )
        )
        seen_event_seqs.add(seq)
    events.sort(key=lambda event: (event.logical_time, event.event_seq))

    faults: list[FaultRule] = []
    faults_path = root / "transfer_faults.json"
    if faults_path.is_file():
        try:
            faults_doc = read_json(faults_path)
        except json.JSONDecodeError as exc:
            raise BusinessError(E_INPUT_JSON_INVALID, f"transfer_faults.json 不是合法 JSON: {exc.msg}", details={"path": str(faults_path)}) from exc
        faults_doc = _require_object(faults_doc, "传输故障表", faults_path)
        raw_rules = faults_doc.get("rules", [])
        if not isinstance(raw_rules, list):
            raise BusinessError(E_INPUT_JSON_INVALID, "transfer_faults.rules 必须是数组", details={"path": str(faults_path)})
        for index, row in enumerate(raw_rules, start=1):
            if not isinstance(row, dict):
                raise BusinessError(E_INPUT_JSON_INVALID, f"第 {index} 条故障规则不是对象")
            shard_id = row.get("shard_id")
            if not isinstance(shard_id, str) or shard_id not in shard_map:
                raise BusinessError(E_TERMINAL_REFERENCE_INVALID, f"故障规则引用未知分片 {shard_id}", details={"index": index, "shard_id": shard_id})
            attempt = _non_negative_int(row.get("attempt"), "fault.attempt", E_INPUT_JSON_INVALID, minimum=1)
            outcome = row.get("outcome")
            if outcome not in KNOWN_FAULT_OUTCOMES:
                raise BusinessError(E_INPUT_JSON_INVALID, f"故障规则 outcome 非法: {outcome}", details={"shard_id": shard_id, "outcome": outcome})
            observed = row.get("observed_digest")
            if outcome == "digest_mismatch" and (not isinstance(observed, str) or len(observed) != digest_length):
                raise BusinessError(E_DIGEST_LENGTH_INVALID, f"故障摘要长度非法: {shard_id} attempt={attempt}", details={"shard_id": shard_id})
            faults.append(FaultRule(shard_id=shard_id, attempt=attempt, outcome=outcome, observed_digest=observed))

    fingerprint = canonical_fingerprint(root, KNOWN_INPUT_FILES)
    return InputBundle(
        root=root,
        seed=seed,
        shards=shards,
        terminals=terminals,
        policy=policy,
        events=events,
        faults=faults,
        fingerprint=fingerprint,
    )


def detect_dependency_cycle(bundle: InputBundle) -> list[str] | None:
    """Return a locatable cycle path, or ``None`` when dependencies are acyclic."""
    terminals = bundle.terminal_map()
    graph: dict[str, str | None] = {}
    for terminal in bundle.terminals:
        source = terminal.source_id
        if source == "CENTRAL" or source is None or source == "":
            graph[terminal.terminal_id] = None
            continue
        if source not in terminals:
            raise BusinessError(
                E_DEPENDENCY_SOURCE_UNKNOWN,
                f"终端 {terminal.terminal_id} 声明的源终端 {source} 不存在",
                details={"terminal_id": terminal.terminal_id, "source_id": source},
            )
        graph[terminal.terminal_id] = source

    color: dict[str, int] = {terminal_id: 0 for terminal_id in graph}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = 1
        stack.append(node)
        neighbor = graph[node]
        if neighbor is not None:
            if color[neighbor] == 1:
                cycle_start = stack.index(neighbor)
                return stack[cycle_start:] + [neighbor]
            if color[neighbor] == 0:
                cycle = visit(neighbor)
                if cycle is not None:
                    return cycle
        stack.pop()
        color[node] = 2
        return None

    for terminal_id in graph:
        if color[terminal_id] == 0:
            cycle = visit(terminal_id)
            if cycle is not None:
                raise BusinessError(
                    E_DEPENDENCY_CYCLE,
                    "检测到终端回填依赖成环: " + " -> ".join(cycle),
                    details={"cycle_path": cycle, "edge_count": len(cycle) - 1},
                )
    return None

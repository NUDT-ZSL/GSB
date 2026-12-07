from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def parse_snapshot_version(value: Any) -> int:
    if isinstance(value, int):
        return value
    text = str(value).strip().upper()
    if text.startswith("SV"):
        text = text[2:]
    return int(text)


@dataclass
class ParsedScenario:
    raw: dict[str, Any]
    events: list[dict[str, Any]]
    transactions: dict[str, dict[str, Any]] = field(default_factory=dict)
    reads: list[dict[str, Any]] = field(default_factory=list)
    snapshots: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def batch_id(self) -> str:
        return str(self.raw.get("batch_id", ""))

    @property
    def analysis_seq(self) -> int:
        return max(event["seq"] for event in self.events) if self.events else 0


def parse_scenario(data: dict[str, Any], config: dict[str, Any] | None = None) -> ParsedScenario:
    """Parse an event stream into transactions, reads and snapshot coordinates."""
    config = config or {}
    raw_events = data.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raise ValueError("事务流缺少非空 events 列表")

    events = sorted(raw_events, key=lambda event: int(event["seq"]))
    seen_seqs: set[int] = set()
    for event in events:
        seq = int(event["seq"])
        if seq <= 0:
            raise ValueError(f"逻辑时刻必须为正整数: {seq}")
        if seq in seen_seqs:
            raise ValueError(f"逻辑时刻重复: seq={seq}")
        seen_seqs.add(seq)
        if not event.get("type"):
            raise ValueError(f"事件缺少 type: seq={seq}")

    parsed = ParsedScenario(raw=data, events=events)
    priority_ranks = config.get("priority_rank", {"P1": 1, "P2": 2, "P3": 3})
    default_isolation = config.get("default_isolation", "read_committed")
    isolation_overrides = config.get("isolation_overrides", {})

    for event in events:
        if event["type"] != "begin":
            continue
        txn_id = event["txn_id"]
        if txn_id in parsed.transactions:
            raise ValueError(f"事务重复开始: {txn_id}")
        priority = event.get("priority", "P2")
        isolation = isolation_overrides.get(txn_id, event.get("isolation", default_isolation))
        parsed.transactions[txn_id] = {
            "txn_id": txn_id,
            "isolation": isolation,
            "priority": priority,
            "priority_rank": int(event.get("priority_rank", priority_ranks.get(priority, 2))),
            "begin_seq": int(event["seq"]),
            "begin_event": event,
            "write_events": [],
            "lock_wait_events": [],
            "commit_event": None,
            "rollback_event": None,
            "commit_seq": None,
            "rollback_seq": None,
            "outcome": "open",
            "begin_rank": None,
            "commit_order": None,
            "begin_snapshot_version": None,
            "commit_snapshot_version": None,
        }

    for event in events:
        event_type = event["type"]
        if event_type == "read_request":
            parsed.reads.append(dict(event))
            continue

        txn_id = event.get("txn_id")
        if event_type == "lock_wait":
            waiting_id = event["waiting_txn_id"]
            holder_id = event["holder_txn_id"]
            if waiting_id in parsed.transactions:
                parsed.transactions[waiting_id]["lock_wait_events"].append(event)
            if holder_id in parsed.transactions and holder_id != waiting_id:
                parsed.transactions[holder_id].setdefault("lock_holder_events", []).append(event)
            continue

        if not txn_id or txn_id not in parsed.transactions:
            continue
        txn = parsed.transactions[txn_id]
        if event_type == "write":
            txn["write_events"].append(event)
        elif event_type == "commit":
            if txn["commit_event"] is not None:
                raise ValueError(f"事务重复提交: {txn_id}")
            txn["commit_event"] = event
            txn["commit_seq"] = int(event["seq"])
            txn["outcome"] = "committed"
        elif event_type == "rollback":
            if txn["rollback_event"] is not None:
                raise ValueError(f"事务重复回滚: {txn_id}")
            txn["rollback_event"] = event
            txn["rollback_seq"] = int(event["seq"])
            txn["outcome"] = "rolled_back"

    begin_order = sorted(parsed.transactions.values(), key=lambda txn: txn["begin_seq"])
    for rank, txn in enumerate(begin_order, start=1):
        txn["begin_rank"] = rank

    committed = sorted(
        (txn for txn in parsed.transactions.values() if txn["outcome"] == "committed"),
        key=lambda txn: txn["commit_seq"],
    )
    parsed.snapshots.append({
        "snapshot_version": 0,
        "logical_seq": 0,
        "commit_order": 0,
        "txn_id": None,
        "label": "SV0-INITIAL",
    })
    commit_seqs: list[int] = []
    for order, txn in enumerate(committed, start=1):
        txn["commit_order"] = order
        txn["commit_snapshot_version"] = order
        commit_seqs.append(txn["commit_seq"])
        parsed.snapshots.append({
            "snapshot_version": order,
            "logical_seq": txn["commit_seq"],
            "commit_order": order,
            "txn_id": txn["txn_id"],
            "label": f"SV{order}-AFTER-{txn['txn_id']}",
        })

    for txn in parsed.transactions.values():
        txn["begin_snapshot_version"] = sum(seq < txn["begin_seq"] for seq in commit_seqs)

    snapshot_versions = {snapshot["snapshot_version"] for snapshot in parsed.snapshots}
    for read in parsed.reads:
        try:
            version = parse_snapshot_version(read.get("declared_snapshot_version", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"读请求 {read.get('request_id')} 快照版本无法解析") from exc
        read["_snapshot_version"] = version
        if version not in snapshot_versions:
            parsed.warnings.append(
                f"读请求 {read['request_id']} 声明不存在的快照版本 SV{version}"
            )

    for event in events:
        if event["type"] == "lock_wait":
            holder = parsed.transactions.get(event["holder_txn_id"])
            barcode = event["barcode"]
            has_holder_write = bool(
                holder
                and any(
                    write["barcode"] == barcode and int(write["seq"]) < int(event["seq"])
                    for write in holder["write_events"]
                )
            )
            if not has_holder_write:
                parsed.warnings.append(
                    f"锁等待 {event.get('wait_id')} 未在流中找到持有者 {event['holder_txn_id']} "
                    f"对 {barcode} 的先前写事件"
                )

    return parsed


def transaction_table(parsed: ParsedScenario) -> list[dict[str, Any]]:
    rows = []
    for txn in sorted(parsed.transactions.values(), key=lambda item: item["begin_rank"]):
        rows.append({
            "txn_id": txn["txn_id"],
            "begin_rank": txn["begin_rank"],
            "begin_seq": txn["begin_seq"],
            "begin_snapshot_version": txn["begin_snapshot_version"],
            "isolation": txn["isolation"],
            "priority": txn["priority"],
            "priority_rank": txn["priority_rank"],
            "outcome": txn["outcome"],
            "commit_seq": txn["commit_seq"],
            "commit_order": txn["commit_order"],
            "commit_snapshot_version": txn["commit_snapshot_version"],
            "rollback_seq": txn["rollback_seq"],
            "operation_count": len(txn["write_events"]),
            "lock_wait_count": len(txn["lock_wait_events"]),
        })
    return rows


def timeline_events(parsed: ParsedScenario) -> list[dict[str, Any]]:
    description_map = {
        "begin": "事务开始",
        "write": "条码写入",
        "commit": "事务提交",
        "rollback": "事务回滚",
        "read_request": "并发读请求",
        "lock_wait": "行锁等待",
    }
    rows = []
    for event in parsed.events:
        actor = event.get("txn_id")
        if event["type"] == "read_request":
            actor = event.get("request_id")
        elif event["type"] == "lock_wait":
            actor = f"{event['waiting_txn_id']} → {event['holder_txn_id']}"
        row = {
            "logical_seq": event["seq"],
            "event_type": event["type"],
            "event_label": description_map.get(event["type"], event["type"]),
            "actor": actor,
            "barcode": event.get("barcode"),
            "snapshot_version": event.get("declared_snapshot_version"),
            "detail": event.get("wait_id") or event.get("op_id") or event.get("request_id") or "",
        }
        rows.append(row)
    return rows

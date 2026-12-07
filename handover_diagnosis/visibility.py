from __future__ import annotations

from typing import Any

from .constants import (
    ISOLATION_LABELS,
    REASON_LABELS,
    REASON_ROLLED_BACK,
    REASON_SNAPSHOT_OLD,
    REASON_UNCOMMITTED,
    REASON_VISIBLE,
)
from .rowops import apply_write_event
from .timeline import ParsedScenario


def row_version_id(event: dict[str, Any]) -> str:
    return f"RV-{int(event['seq']):04d}"


def compute_snapshot_rows(
    parsed: ParsedScenario,
    snapshot_version: int,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Compute the effective current rows at a commit-prefix snapshot."""
    eligible: list[tuple[int, int, dict[str, Any]]] = []
    for txn in parsed.transactions.values():
        if txn["outcome"] != "committed" or txn["commit_order"] is None:
            continue
        if txn["commit_order"] > snapshot_version:
            continue
        for event in txn["write_events"]:
            eligible.append((int(txn["commit_order"]), int(event["seq"]), event))

    rows: dict[str, dict[str, Any]] = {}
    sources: dict[str, str] = {}
    for _commit_order, _write_seq, event in sorted(eligible, key=lambda item: (item[0], item[1])):
        barcode = event["barcode"]
        version_id = row_version_id(event)
        apply_write_event(rows, event)
        if event.get("change_type") == "delete":
            sources.pop(barcode, None)
        else:
            sources[barcode] = version_id
    return rows, sources


def _summary(rows: list[dict[str, Any]], metric: str) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    qc_pass_count = 0
    for row in rows:
        status = str(row.get("handover_status", "未知"))
        status_counts[status] = status_counts.get(status, 0) + 1
        if row.get("qc_result") == "合格":
            qc_pass_count += 1
    submitted_count = status_counts.get("已提交交接", 0)
    return {
        "metric": metric,
        "summary_value": submitted_count if metric == "submitted_count" else len(rows),
        "total_visible_rows": len(rows),
        "submitted_count": submitted_count,
        "qc_pass_count": qc_pass_count,
        "status_counts": dict(sorted(status_counts.items())),
    }


def analyze_reads(parsed: ParsedScenario) -> list[dict[str, Any]]:
    snapshots_by_version = {item["snapshot_version"]: item for item in parsed.snapshots}
    all_barcodes = sorted({
        event["barcode"]
        for event in parsed.events
        if event["type"] == "write" and event.get("barcode")
    })
    results: list[dict[str, Any]] = []

    for request in parsed.reads:
        request_id = request["request_id"]
        read_seq = int(request["seq"])
        version = int(request["_snapshot_version"])
        snapshot = snapshots_by_version.get(version)
        if snapshot is None:
            raise ValueError(f"读请求 {request_id} 绑定了不存在的 SV{version}")
        snapshot_seq = int(snapshot["logical_seq"])
        rows, sources = compute_snapshot_rows(parsed, version)
        visible_rows = [rows[barcode] for barcode in sorted(rows)]

        current_watermark = sum(
            txn["commit_seq"] is not None and int(txn["commit_seq"]) <= read_seq
            for txn in parsed.transactions.values()
        )
        isolation = request.get("isolation", "read_committed")
        binding_ok = isolation != "read_committed" or version == current_watermark

        checks: list[dict[str, Any]] = []
        for barcode in all_barcodes:
            candidate_events = [
                event for event in parsed.events
                if event["type"] == "write"
                and event.get("barcode") == barcode
                and int(event["seq"]) <= read_seq
            ]
            if not candidate_events:
                continue
            candidate = max(candidate_events, key=lambda event: int(event["seq"]))
            candidate_txn = parsed.transactions[candidate["txn_id"]]
            write_seq = int(candidate["seq"])
            version_id = row_version_id(candidate)

            if candidate_txn["rollback_seq"] is not None and int(candidate_txn["rollback_seq"]) <= read_seq:
                state_at_read = "rolled_back"
                reason = REASON_ROLLED_BACK
                explanation = (
                    f"候选版本 {version_id} 由 {candidate_txn['txn_id']} 在逻辑时刻 {write_seq} 写入，"
                    f"该事务已于逻辑时刻 {candidate_txn['rollback_seq']} 回滚；"
                    "回滚写入不进入提交序行集。"
                )
            elif candidate_txn["commit_seq"] is None or int(candidate_txn["commit_seq"]) > read_seq:
                state_at_read = "uncommitted"
                reason = REASON_UNCOMMITTED
                if candidate_txn["commit_seq"] is not None:
                    terminal_note = f"最终于逻辑时刻 {candidate_txn['commit_seq']} 提交，但晚于本次读取时刻 {read_seq}"
                elif candidate_txn["rollback_seq"] is not None:
                    terminal_note = f"最终于逻辑时刻 {candidate_txn['rollback_seq']} 回滚，但读取时刻 {read_seq} 尚未结束"
                else:
                    terminal_note = "截至诊断终点仍未提交或回滚，行锁仍由该事务持有"
                explanation = (
                    f"候选版本 {version_id} 由 {candidate_txn['txn_id']} 在逻辑时刻 {write_seq} 写入；"
                    f"读取发生在逻辑时刻 {read_seq}，绑定 SV{version}（快照边界 {snapshot_seq}），"
                    f"此时写入尚未提交。{terminal_note}。"
                )
            elif int(candidate_txn["commit_order"] or 0) > version:
                state_at_read = "committed"
                reason = REASON_SNAPSHOT_OLD
                explanation = (
                    f"候选版本 {version_id} 所属事务 {candidate_txn['txn_id']} 的提交序为 "
                    f"{candidate_txn['commit_order']}（SV{candidate_txn['commit_order']}，"
                    f"提交逻辑时刻 {candidate_txn['commit_seq']}），晚于请求声明的 SV{version}"
                    f"（边界逻辑时刻 {snapshot_seq}）；{ISOLATION_LABELS.get(isolation, isolation)}"
                    "读视图不会回看到该较新提交。"
                )
            else:
                state_at_read = "committed"
                reason = REASON_VISIBLE
                if candidate.get("change_type") == "delete":
                    explanation = (
                        f"删除版本 {version_id} 已在 SV{version} 生效，条码 {barcode} 的当前行按删除处理。"
                    )
                elif sources.get(barcode) == version_id:
                    explanation = (
                        f"候选版本 {version_id} 属于提交序前缀 SV{version}，是条码 {barcode} 的当前可见版本。"
                    )
                else:
                    explanation = (
                        f"候选版本 {version_id} 位于 SV{version} 内；条码 {barcode} 的当前快照行取提交序最后生效版本。"
                    )

            checks.append({
                "barcode": barcode,
                "request_id": request_id,
                "snapshot_version": version,
                "snapshot_seq": snapshot_seq,
                "candidate_version_id": version_id,
                "candidate_op_id": candidate.get("op_id"),
                "candidate_txn_id": candidate["txn_id"],
                "candidate_write_seq": write_seq,
                "candidate_change_type": candidate.get("change_type", "update"),
                "candidate_handover_status": (candidate.get("row") or {}).get("handover_status"),
                "candidate_state_at_read": state_at_read,
                "reason_code": reason,
                "reason_label": REASON_LABELS[reason],
                "visible": reason == REASON_VISIBLE,
                "explanation": explanation,
                "snapshot_row": rows.get(barcode),
            })

        reason_counts = {code: 0 for code in REASON_LABELS}
        for check in checks:
            reason_counts[check["reason_code"]] += 1

        results.append({
            "request_id": request_id,
            "session_id": request.get("session_id"),
            "seq": read_seq,
            "batch_id": request.get("batch_id", parsed.batch_id),
            "isolation": isolation,
            "isolation_label": ISOLATION_LABELS.get(isolation, isolation),
            "declared_snapshot_version": version,
            "bound_snapshot_seq": snapshot_seq,
            "current_commit_watermark_at_request": current_watermark,
            "snapshot_binding_ok": binding_ok,
            "metric": request.get("metric", "submitted_count"),
            "visible_barcodes": [row["barcode"] for row in visible_rows],
            "visible_rows": visible_rows,
            "row_checks": checks,
            "invisible_checks": [check for check in checks if not check["visible"]],
            "reason_counts": reason_counts,
            "summary": _summary(visible_rows, request.get("metric", "submitted_count")),
        })

    return results

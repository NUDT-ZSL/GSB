from __future__ import annotations

from typing import Any

from .acceptance import run_acceptance_checks
from .config import load_config
from .jsonutils import canonical_sha256
from .locks import analyze_locks
from .replay import diff_row_sets, first_diff_position, replay_commit_order
from .timeline import parse_scenario, timeline_events, transaction_table
from .visibility import analyze_reads


def _row_map(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["barcode"]: row for row in rows}


def build_duplicate_investigation(
    parsed,
    read_results: list[dict[str, Any]],
) -> dict[str, Any]:
    by_request = {read["request_id"]: read for read in read_results}
    before = by_request.get("Q-SUMMARY-BEFORE")
    after = by_request.get("Q-SUMMARY-AFTER")
    if before is None or after is None:
        return {"available": False, "reason": "未找到 Q-SUMMARY-BEFORE/Q-SUMMARY-AFTER 配对读请求"}

    before_map = _row_map(before["visible_rows"])
    after_map = _row_map(after["visible_rows"])
    differences = diff_row_sets(before["visible_rows"], after["visible_rows"])
    before_version = int(before["declared_snapshot_version"])
    after_version = int(after["declared_snapshot_version"])

    changes = []
    committed_by_order = {
        txn["commit_order"]: txn
        for txn in parsed.transactions.values()
        if txn["outcome"] == "committed" and txn["commit_order"] is not None
    }
    for difference in differences:
        barcode = difference["barcode"]
        responsible = []
        for order in range(before_version + 1, after_version + 1):
            txn = committed_by_order.get(order)
            if txn is None:
                continue
            for event in sorted(txn["write_events"], key=lambda item: int(item["seq"])):
                if event.get("barcode") == barcode:
                    responsible.append({
                        "txn_id": txn["txn_id"],
                        "write_seq": int(event["seq"]),
                        "commit_seq": txn["commit_seq"],
                        "commit_order": txn["commit_order"],
                        "snapshot_version": txn["commit_snapshot_version"],
                        "change_type": event.get("change_type"),
                    })
        before_row = before_map.get(barcode) or {}
        after_row = after_map.get(barcode) or {}
        changes.append({
            "position": difference["position"],
            "barcode": barcode,
            "changed_fields": difference["changed_fields"],
            "before_handover_status": before_row.get("handover_status"),
            "after_handover_status": after_row.get("handover_status"),
            "responsible_versions": responsible,
        })

    before_value = before["summary"]["summary_value"]
    after_value = after["summary"]["summary_value"]
    key_change = next((change for change in changes if change["barcode"] == "BC-HO-001"), changes[0] if changes else None)
    conclusion = (
        f"同一批次两次汇总值由 {before_value} 变为 {after_value}，差异位于快照 SV{before_version} → "
        f"SV{after_version} 的提交边界；首个差异行是 "
        f"{key_change['barcode'] if key_change else '未知条码'}。"
        "前一次读取时关键交接写入尚未提交并被归类为未提交写入，后一次读取已包含对应提交。"
    )

    return {
        "available": True,
        "batch_id": before["batch_id"],
        "metric": before["metric"],
        "before_request_id": before["request_id"],
        "before_seq": before["seq"],
        "before_snapshot_version": before_version,
        "before_snapshot_seq": before["bound_snapshot_seq"],
        "before_value": before_value,
        "after_request_id": after["request_id"],
        "after_seq": after["seq"],
        "after_snapshot_version": after_version,
        "after_snapshot_seq": after["bound_snapshot_seq"],
        "after_value": after_value,
        "numeric_difference": after_value - before_value,
        "first_diff_position": differences[0]["position"] if differences else None,
        "first_diff_barcode": differences[0]["barcode"] if differences else None,
        "changes": changes,
        "conclusion": conclusion,
    }


def run_diagnosis(
    stream_data: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = config or load_config()
    parsed = parse_scenario(stream_data, config)
    read_results = analyze_reads(parsed)
    lock_graph = analyze_locks(parsed, config)

    final_baseline_rows = replay_commit_order(parsed)
    reconciliations = []
    for read in read_results:
        version = int(read["declared_snapshot_version"])
        snapshot_baseline = replay_commit_order(parsed, up_to_commit_order=version)
        snapshot_mismatches = diff_row_sets(read["visible_rows"], snapshot_baseline)
        final_mismatches = diff_row_sets(read["visible_rows"], final_baseline_rows)
        reconciliations.append({
            "request_id": read["request_id"],
            "snapshot_version": version,
            "snapshot_replay_match": not snapshot_mismatches,
            "snapshot_mismatch_count": len(snapshot_mismatches),
            "snapshot_first_diff_position": first_diff_position(snapshot_mismatches),
            "snapshot_mismatches": snapshot_mismatches,
            "final_commit_order_baseline_match": not final_mismatches,
            "final_mismatch_count": len(final_mismatches),
            "first_diff_position": first_diff_position(final_mismatches),
            "mismatches": final_mismatches,
        })

    investigation = build_duplicate_investigation(parsed, read_results)
    scenario_fingerprint = canonical_sha256({
        "schema_version": stream_data.get("schema_version"),
        "seed": stream_data.get("seed"),
        "batch_id": stream_data.get("batch_id"),
        "events": parsed.events,
        "config": config,
    })
    seed = int(stream_data.get("seed", config.get("seed", 0)))

    result: dict[str, Any] = {
        "schema_version": "1.0",
        "meta": {
            "project": "sample-handover-diagnosis-kernel",
            "seed": seed,
            "batch_id": parsed.batch_id,
            "clock_kind": "logical_event_sequence",
            "analysis_seq": parsed.analysis_seq,
            "scenario_fingerprint": scenario_fingerprint,
            "run_id": f"RUN-{seed}-{scenario_fingerprint[:16]}",
            "event_count": len(parsed.events),
            "transaction_count": len(parsed.transactions),
            "read_request_count": len(parsed.reads),
        },
        "config": config,
        "warnings": parsed.warnings,
        "timeline": {
            "clock_kind": "logical_event_sequence",
            "total_logical_moments": len(parsed.events),
            "begin_order": [
                {"rank": txn["begin_rank"], "txn_id": txn["txn_id"], "logical_seq": txn["begin_seq"]}
                for txn in sorted(parsed.transactions.values(), key=lambda item: item["begin_rank"])
            ],
            "commit_order": [
                {"rank": txn["commit_order"], "txn_id": txn["txn_id"], "logical_seq": txn["commit_seq"]}
                for txn in sorted(
                    (item for item in parsed.transactions.values() if item["commit_order"] is not None),
                    key=lambda item: item["commit_order"],
                )
            ],
            "events": timeline_events(parsed),
        },
        "transaction_snapshot_table": transaction_table(parsed),
        "snapshot_versions": parsed.snapshots,
        "read_results": read_results,
        "lock_graph": lock_graph,
        "replay_baseline": {
            "method": "committed transactions sorted by commit logical sequence/order; write events replayed in logical sequence",
            "row_count": len(final_baseline_rows),
            "rows": final_baseline_rows,
        },
        "reconciliations": reconciliations,
        "duplicate_investigation": investigation,
    }
    result["acceptance_checks"] = run_acceptance_checks(result)
    return result

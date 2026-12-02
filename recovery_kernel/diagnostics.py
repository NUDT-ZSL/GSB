from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .db import quick_check, sha256_file, stats_from_path, write_json
from .recovery import RecoveryError


def _load_report(scenario: Path, run_id: str | None) -> tuple[Path, dict[str, Any]]:
    recoveries = scenario / "recoveries"
    if run_id:
        report_path = recoveries / run_id / "recovery_report.json"
    else:
        latest_path = recoveries / "latest.json"
        if not latest_path.exists():
            raise RecoveryError(
                "no recovery report found; run the recover command first"
            )
        with latest_path.open("r", encoding="utf-8") as handle:
            latest = json.load(handle)
        report_path = Path(str(latest["report_path"]))
    if not report_path.exists():
        raise RecoveryError(f"recovery report not found: {report_path}")
    with report_path.open("r", encoding="utf-8") as handle:
        report = json.load(handle)
    return report_path, report


def build_diagnostics(
    scenario: str | os.PathLike[str],
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    root = Path(scenario).resolve()
    report_path, report = _load_report(root, run_id)
    snapshot_path = Path(str(report["snapshot"]["path"]))
    if not snapshot_path.exists():
        raise RecoveryError(f"snapshot is missing: {snapshot_path}")

    actual_stats = stats_from_path(snapshot_path)
    integrity = quick_check(snapshot_path)
    table_views: list[dict[str, Any]] = []
    for item in report["tables"]:
        table = str(item["table"])
        actual = actual_stats[table]
        recalculated_match = (
            int(actual["row_count"]) == int(item["expected_row_count"])
            and str(actual["checksum"]) == str(item["expected_checksum"])
        )
        table_views.append(
            {
                "table": table,
                "row_count": int(actual["row_count"]),
                "expected_row_count": int(item["expected_row_count"]),
                "row_count_delta": int(actual["row_count"])
                - int(item["expected_row_count"]),
                "checksum": str(actual["checksum"]),
                "expected_checksum": str(item["expected_checksum"]),
                "checksum_match": str(actual["checksum"])
                == str(item["expected_checksum"]),
                "recalculated_match": recalculated_match,
                "conclusion": "一致" if recalculated_match else "存在偏差",
            }
        )

    deleted_events = list(report["deleted_events"])
    invalid_segments = list(report["invalid_segments"])
    all_tables_match = all(item["recalculated_match"] for item in table_views)
    can_continue = (
        all_tables_match
        and bool(report["validation"]["deleted_events_match_expected"])
        and integrity == "ok"
        and bool(report["validation"]["timeline_continuity_ok"])
    )
    diagnostics = {
        "format_version": 1,
        "scenario": str(root),
        "run_id": report["run_id"],
        "report_path": str(report_path),
        "snapshot": {
            "path": str(snapshot_path),
            "sha256": sha256_file(snapshot_path),
            "integrity_check": integrity,
        },
        "target": report["target"],
        "deletion": report["deletion"],
        "source_backup": report["source_backup"],
        "wal": {
            "end_segment_id": report["replay"]["wal_end_segment_id"],
            "hit_segment_id": report["replay"]["hit_segment_id"],
            "stop_reason": report["replay"]["stop_reason"],
            "overflow_segment_id": report["replay"]["overflow_segment_id"],
            "usable_segment_count": report["replay"]["usable_segment_count"],
            "unusable_segment_count": report["replay"]["unusable_segment_count"],
        },
        "tables": table_views,
        "deleted_event_count": len(deleted_events),
        "deleted_events": deleted_events,
        "invalid_segments": invalid_segments,
        "replay": {
            "last_applied_logical_time": report["replay"][
                "last_applied_logical_time"
            ],
            "last_applied_logical_time_iso": report["replay"].get(
                "last_applied_logical_time_iso"
            ),
            "last_applied_segment_id": report["replay"].get(
                "last_applied_segment_id"
            ),
            "committed_transaction_count": len(
                report["replay"]["committed_transactions"]
            ),
            "discarded_open_transaction_count": len(
                report["replay"]["discarded_open_transactions"]
            ),
            "rolled_back_transaction_count": len(
                report["replay"]["rolled_back_transactions"]
            ),
        },
        "validation": {
            "all_tables_match": all_tables_match,
            "deleted_events_match_expected": bool(
                report["validation"]["deleted_events_match_expected"]
            ),
            "snapshot_integrity_ok": integrity == "ok",
            "timeline_continuity_ok": bool(
                report["validation"]["timeline_continuity_ok"]
            ),
            "can_continue_analysis": can_continue,
        },
    }
    diagnostics_path = root / "diagnostics.json"
    diagnostics["diagnostics_path"] = str(diagnostics_path)
    write_json(diagnostics_path, diagnostics)
    text = render_diagnostics(diagnostics)
    text_path = root / "diagnostics.txt"
    text_path.write_text(text + "\n", encoding="utf-8")
    diagnostics["diagnostics_text_path"] = str(text_path)
    return diagnostics


def render_diagnostics(diagnostics: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("听觉实验事件恢复验证诊断")
    lines.append("=" * 78)
    lines.append(f"运行编号: {diagnostics['run_id']}")
    lines.append(
        f"目标逻辑时刻: {diagnostics['target']['logical_time']} "
        f"({diagnostics['target']['logical_time_iso']})"
    )
    lines.append(
        f"误删开始逻辑时刻: {diagnostics['deletion']['logical_time']} "
        f"({diagnostics['deletion']['logical_time_iso']})"
    )
    lines.append(
        f"WAL 终点段: {diagnostics['wal']['end_segment_id']}  "
        f"停止原因: {diagnostics['wal']['stop_reason']}"
    )
    lines.append(
        f"实际回放终点: {diagnostics['replay']['last_applied_logical_time']} "
        f"({diagnostics['replay'].get('last_applied_logical_time_iso')})  "
        f"段 {diagnostics['replay'].get('last_applied_segment_id')}"
    )
    lines.append(f"快照: {diagnostics['snapshot']['path']}")
    lines.append(f"快照完整性: {diagnostics['snapshot']['integrity_check']}")
    lines.append("")
    lines.append("表级核对")
    lines.append("-" * 78)
    lines.append(
        f"{'表名':<24}{'记录数':>8}{'基线':>8}{'偏差':>6}"
        f"{'校验和':>18}  结论"
    )
    for table in diagnostics["tables"]:
        lines.append(
            f"{table['table']:<24}{table['row_count']:>8}"
            f"{table['expected_row_count']:>8}{table['row_count_delta']:>6}"
            f"  {table['checksum'][:16]:>16}  {table['conclusion']}"
        )
    lines.append("")
    lines.append(
        f"误删窗口合法事件: {diagnostics['deleted_event_count']} 条"
    )
    lines.append("-" * 78)
    if diagnostics["deleted_events"]:
        for item in diagnostics["deleted_events"]:
            lines.append(
                f"  {item['terminal_id']}  {item['logical_time']:>10}  "
                f"{item['summary']}  (event_id={item['event_id']})"
            )
    else:
        lines.append("  （无）")
    lines.append("")
    lines.append(f"不可用 WAL 段: {len(diagnostics['invalid_segments'])}")
    lines.append("-" * 78)
    if diagnostics["invalid_segments"]:
        for segment in diagnostics["invalid_segments"]:
            lines.append(
                f"  segment-{segment['segment_id']:04d}.wal  "
                f"{'; '.join(segment['errors'])}"
            )
    else:
        lines.append("  （无）")
    lines.append("")
    lines.append(
        "恢复结论: "
        + ("可以继续实验分析" if diagnostics["validation"]["can_continue_analysis"]
           else "存在偏差，需人工复核")
    )
    return "\n".join(lines)

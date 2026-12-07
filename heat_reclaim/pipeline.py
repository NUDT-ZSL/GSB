"""端到端分析流水线：装载输入 -> 目录/闭包/过期/回收/完整性/对账 -> 落盘。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .bundle import InputBundle, load_input_bundle
from .catalog import normalize_catalog
from .closure import build_protection
from .expiry import evaluate_expiry
from .integrity import check_integrity
from .io_utils import write_json
from .ledger import DecisionLedger, now_iso
from .reclaim import build_reclaim_plan
from .reconcile import reconcile_push_records

REPORT_FILES = {
    "session_catalog.json": "session_catalog",
    "protection_closure.json": "protection_closure",
    "expired_sessions.json": "expired_sessions",
    "reclaim_plan.json": "reclaim_plan",
    "integrity_check.json": "integrity_check",
    "reconciliation.json": "reconciliation",
    "shard_decisions.json": "shard_decisions",
    "run_report.json": "run_report",
}


def analyze_bundle(bundle: InputBundle) -> dict[str, Any]:
    """对已装载输入执行完整分析，返回可序列化报告（不含台账写入）。"""
    catalog = normalize_catalog(bundle.reports)
    protection = build_protection(catalog, bundle.objects, bundle.policies_doc)
    expiry = evaluate_expiry(catalog, bundle.policies_doc, bundle.capacity_doc, protection)
    plan = build_reclaim_plan(catalog, protection, expiry, bundle.capacity_doc)
    integrity = check_integrity(
        catalog, bundle.objects, protection, plan.reclaim_ids
    )
    reconciliation = reconcile_push_records(catalog, plan, bundle.pushes)

    return assemble_report(bundle, catalog, protection, expiry, plan, integrity, reconciliation)


def assemble_report(
    bundle: InputBundle,
    catalog,
    protection,
    expiry,
    plan,
    integrity: dict[str, Any],
    reconciliation: dict[str, Any],
) -> dict[str, Any]:
    summary = {
        "session_count": len(catalog.sessions),
        "shard_count": len(catalog.shards),
        "catalog_total_bytes": sum(s.bytes for s in catalog.shards.values()),
        "protected_shard_count": len(protection.protected_shard_ids),
        "expired_session_count": len(expiry.expired_session_ids),
        "blocked_session_count": len(expiry.blocked_session_ids),
        "reclaimable_shard_count": len(plan.reclaim_ids),
        "reclaimable_bytes": plan.accounting["reclaimable_bytes"],
        "after_reclaim_used_bytes": plan.accounting["after_reclaim_used_bytes"],
        "capacity_bytes": plan.accounting["capacity_bytes"],
        "gap_bytes": plan.accounting["after_reclaim_gap_bytes"],
        "compliant_after_full_reclaim": plan.accounting["compliant_after_full_reclaim"],
        "gap_branch": plan.accounting["gap_branch"],
        "integrity_ok": integrity["ok"],
        "reconciliation_ok": reconciliation["ok"],
        "dangling_reference_count": len(protection.dangling_refs),
    }
    report = {
        "schema": "heat-reclaim/run-report/v1",
        "input_dir": str(bundle.input_dir),
        "input_fingerprints": bundle.fingerprints,
        "summary": summary,
        "session_catalog": catalog.to_dict(),
        "protection_closure": protection.to_dict(),
        "expired_sessions": expiry.to_dict(),
        "reclaim_plan": plan.to_dict(),
        "integrity_check": integrity,
        "reconciliation": reconciliation,
        "shard_decisions": plan.decisions,
    }
    state = build_state(bundle, report, plan, expiry)
    report["_state"] = state
    return report


def build_state(
    bundle: InputBundle,
    report: dict[str, Any],
    plan,
    expiry,
) -> dict[str, Any]:
    return {
        "schema": "heat-reclaim/analysis-state/v1",
        "input_fingerprints": bundle.fingerprints,
        "policies_doc": bundle.policies_doc,
        "capacity_doc": bundle.capacity_doc,
        "sessions_doc_sha": bundle.fingerprints.get("sessions"),
        "objects_doc_sha": bundle.fingerprints.get("objects"),
        "catalog_shards": [
            {
                "shard_id": d["shard_id"],
                "session_id": d["session_id"],
                "station_id": d["station_id"],
                "shard_index": d["shard_index"],
                "bytes": d["bytes"],
                "last_active_at": d["last_active_at"],
            }
            for d in sorted(report["shard_decisions"].values(), key=lambda x: x["shard_id"])
        ],
        "shard_records": report["shard_decisions"],
        "reclaim_ids": plan.reclaim_ids,
        "expired_session_ids": expiry.expired_session_ids,
        "accounting": plan.accounting,
    }


def write_run_outputs(output_dir: Path | str, report: dict[str, Any]) -> list[Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    state = report.pop("_state", None)
    written: list[Path] = []

    payloads = {
        "session_catalog.json": report["session_catalog"],
        "protection_closure.json": report["protection_closure"],
        "expired_sessions.json": report["expired_sessions"],
        "reclaim_plan.json": report["reclaim_plan"],
        "integrity_check.json": report["integrity_check"],
        "reconciliation.json": report["reconciliation"],
        "shard_decisions.json": {
            "schema": "heat-reclaim/shard-decisions/v1",
            "decisions": report["shard_decisions"],
        },
        "run_report.json": report,
    }
    for filename, payload in payloads.items():
        written.append(write_json(output_dir / filename, payload))

    if state is not None:
        state_dir = output_dir / "state"
        written.append(write_json(state_dir / "analysis_state.json", state))

    markdown = render_markdown(report)
    md_path = output_dir / "report.md"
    md_path.write_text(markdown, encoding="utf-8")
    written.append(md_path)
    return written


def run_pipeline(
    input_dir: Path | str,
    output_dir: Path | str,
    *,
    run_id: str | None = None,
    ledger_dir: Path | str | None = None,
    record_ledger: bool = True,
) -> dict[str, Any]:
    """CLI/演示统一入口：读输入、算结果、写报告、追加版本化台账。"""
    bundle = load_input_bundle(input_dir)
    report = analyze_bundle(bundle)
    run_id = run_id or f"run-{now_iso().replace(':', '').replace('-', '')}"
    recorded_at = now_iso()
    report["run_id"] = run_id
    report["recorded_at"] = recorded_at

    output_dir = Path(output_dir)
    write_run_outputs(output_dir, report)

    ledger_info = None
    if record_ledger:
        ledger_path = Path(ledger_dir) if ledger_dir is not None else output_dir / "ledger"
        ledger = DecisionLedger(ledger_path)
        ledger_info = ledger.append_run(
            run_id=run_id,
            recorded_at=recorded_at,
            input_dir=str(bundle.input_dir),
            input_fingerprints=bundle.fingerprints,
            capacity_account=report["reclaim_plan"]["capacity_accounting"],
            decisions=report["shard_decisions"],
        )
        report["ledger"] = {"dir": str(ledger_path), **ledger_info}
        write_json(output_dir / "run_report.json", report)
    return report


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines: list[str] = []
    lines.append("# 换热站分片回收裁决报告")
    lines.append("")
    lines.append(f"- 运行编号：`{report.get('run_id', '（未指定）')}`")
    lines.append(f"- 输入目录：`{report['input_dir']}`")
    lines.append(f"- 分片目录：{s['session_count']} 个会话 / {s['shard_count']} 个分片 / "
                 f"{s['catalog_total_bytes']:,} 字节")
    lines.append(f"- 保护闭包：{s['protected_shard_count']} 个受保护分片；"
                 f"过期会话 {s['expired_session_count']} 个（受阻 {s['blocked_session_count']} 个）")
    lines.append(f"- 可回收：{s['reclaimable_shard_count']} 个分片 / {s['reclaimable_bytes']:,} 字节；"
                 f"回收后占用 {s['after_reclaim_used_bytes']:,} / 上限 {s['capacity_bytes']:,}；"
                 f"缺口 {s['gap_bytes']:,} 字节；达标={s['compliant_after_full_reclaim']}")
    lines.append(f"- 引用完整性：{'PASS' if s['integrity_ok'] else 'FAIL'}；"
                 f"推送对账：{'PASS' if s['reconciliation_ok'] else 'ATTENTION'}")
    lines.append("")

    lines.append("## 过期会话清单（需求 3）")
    lines.append("")
    lines.append("| 会话 | 站点 | 最后活动(UTC) | 保留截止 | 窗口(h) | 处置 | 受阻分片 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for session in report["expired_sessions"]["expired_sessions"]:
        blocked = ", ".join(b["shard_id"] for b in session["blocked_shards"]) or "—"
        lines.append(
            f"| `{session['session_id']}` | {session['station_id'] or '—'} | "
            f"{session['last_active_at']} | {session['retention_deadline']} | "
            f"{session['window_hours']:g} | {session['disposition']} | {blocked} |"
        )
    lines.append("")

    lines.append("## 可回收清单（旧→新，需求 4）")
    lines.append("")
    lines.append("| 秩 | 分片 | 会话 | 字节 | 最后活动(UTC) | 累计字节 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for item in report["reclaim_plan"]["reclaim_list_ordered_oldest_first"]:
        lines.append(
            f"| {item['rank']} | `{item['shard_id']}` | `{item['session_id']}` | "
            f"{item['bytes']:,} | {item['last_active_at']} | {item['cumulative_reclaim_bytes']:,} |"
        )
    acc = report["reclaim_plan"]["capacity_accounting"]
    lines.append("")
    lines.append("**容量核算**："
                 f"当前占用 {acc['current_used_bytes']:,}；可回收 {acc['reclaimable_bytes']:,}；"
                 f"全量回收后 {acc['after_reclaim_used_bytes']:,}；上限 {acc['capacity_bytes']:,}；"
                 f"剩余缺口 {acc['after_reclaim_gap_bytes']:,}；"
                 f"是否达标 {acc['compliant_after_full_reclaim']}。")
    if acc["gap_branch"]:
        lines.append("")
        lines.append("**缺口分支占用构成（回收后剩余）**：")
        for name, bucket in report["reclaim_plan"]["remaining_occupancy_partition"].items():
            lines.append(f"- `{name}`：{bucket['shard_count']} 分片 / {bucket['bytes']:,} 字节 — {bucket['description']}")

    lines.append("")
    lines.append("## 受保护分片来源（需求 2，全量见 `protection_closure.json`）")
    lines.append("")
    lines.append("| 分片 | 保护来源（对象/策略@版本） |")
    lines.append("| --- | --- |")
    for shard_id, sources in report["protection_closure"]["shard_protection_sources"].items():
        labels = []
        for src in sources:
            if src["kind"] == "object":
                labels.append(f"对象 `{src['source_id']}`({src['relation']})")
            else:
                labels.append(f"策略 `{src['source_id']}@{src['version']}`")
        lines.append(f"| `{shard_id}` | {'；'.join(labels)} |")
    lines.append("")

    lines.append("## 引用完整性核对（需求 5）")
    lines.append("")
    lines.append(f"- 结论：{report['integrity_check']['conclusion']}")
    lines.append(f"- 严格不相交：{report['integrity_check']['disjoint_check']['strictly_disjoint']}；"
                 f"交集={report['integrity_check']['disjoint_check']['intersection']}")
    lines.append(f"- 对象声明引用 {report['integrity_check']['referential_check']['declared_reference_count']} 条，"
                 f"回收后仍存在 {report['integrity_check']['referential_check']['declared_shards_present_after_reclaim']} 条；"
                 f"冲突 {len(report['integrity_check']['conflicts'])} 个。")
    for conflict in report["integrity_check"]["conflicts"]:
        lines.append(f"  - 冲突：{conflict['reason']}")
    lines.append("")

    lines.append("## 推送记录对账")
    lines.append("")
    lines.append(f"- 结论：{report['reconciliation']['conclusion']}")
    for entry in report["reconciliation"]["entries"]:
        lines.append(f"- `{entry.get('push_id')}` [{entry['kind']}] {entry['status']}：{entry['detail']}")
    lines.append("")
    return "\n".join(lines)

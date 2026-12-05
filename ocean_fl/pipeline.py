"""端到端编排：场景消费 -> 估算 -> 调度 -> 关闭聚合 -> 容错裁决 -> 最终聚合
-> 账目 -> 独立核验 -> SQLite 快照；支持 stop_after 中断与 resume 续算。
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config as C
from .adjudication import HistoryTracker, summarize_adjudication, rule_update
from .aggregation import weighted_aggregate
from .estimation import estimate_round
from .ledger import build_round_ledger
from .model import Scenario, StationRoundRow, to_jsonable
from .persistence import (
    connect,
    init_schema,
    load_all_records,
    load_settled_rounds,
    reset_database,
    save_round_record,
)
from .scenario import event_stream_sha256
from .scheduler import schedule_round
from .verification import verify_all


@dataclass
class PipelineResult:
    records: list[dict[str, Any]]
    complete: bool
    stopped_after: int | None
    db_path: Path
    output_dir: Path
    verification: dict[str, Any] | None = None
    output_paths: dict[str, Path] = field(default_factory=dict)


def process_round(
    round_idx: int,
    scenario: Scenario,
    history: HistoryTracker,
    *,
    seed: int,
    scenario_hash: str,
) -> tuple[dict[str, Any], list[StationRoundRow]]:
    rc = scenario.rounds[round_idx]
    stations_by_id = scenario.station_map()
    events_by_id = scenario.event_map_for_round(round_idx)
    sizes = {c.station_id: c.update_size_bytes for c in rc.candidates}

    estimates = estimate_round(round_idx, stations_by_id, sizes)
    history_ratios = history.ratios()
    plan = schedule_round(rc, stations_by_id, estimates, history_ratios)
    exclusions_by_id = {e.station_id: e for e in plan.exclusions}
    allocations_by_id = {a.station_id: a for a in plan.allocations}

    rows: list[StationRoundRow] = []
    for candidate in rc.candidates:
        sid = candidate.station_id
        station = stations_by_id[sid]
        allocation = allocations_by_id.get(sid)
        exclusion = exclusions_by_id.get(sid)
        event = events_by_id.get(sid)
        hist_ratio = history.ratio(sid)
        ruling = rule_update(
            station_id=sid,
            event=event,
            selected=allocation is not None,
            plan_reason=exclusion.reason_code if exclusion is not None else None,
            hist_ratio=hist_ratio,
            agg_close_s=rc.agg_close_offset_s,
            late_cutoff_s=rc.late_cutoff_offset_s,
        )
        rows.append(StationRoundRow(
            round_idx=round_idx,
            station_id=sid,
            tier=station.tier,
            candidate=True,
            estimate=estimates[sid],
            selected=allocation is not None,
            plan_order=allocation.order if allocation is not None else None,
            assigned_start_s=allocation.assigned_start_s if allocation is not None else None,
            assigned_end_s=allocation.assigned_end_s if allocation is not None else None,
            plan_exclusion=exclusion.reason_code if exclusion is not None else None,
            plan_exclusion_detail=exclusion.reason_detail if exclusion is not None else None,
            allocated_bytes=allocation.allocated_bytes if allocation is not None else 0,
            event=event,
            ruling=ruling,
            included=ruling.included,
            vector=event.vector if event is not None else None,
        ))

    summary = summarize_adjudication(rows, rc.agg_close_offset_s)

    close_updates = [
        (row.station_id, row.vector, row.event.sample_weight)
        for row in rows
        if row.ruling is not None and row.ruling.disposition == C.DISP_ON_TIME and row.event is not None
    ]
    close_aggregate = weighted_aggregate(round_idx, "window_close", close_updates)

    final_updates = [
        (row.station_id, row.vector, row.event.sample_weight)
        for row in rows
        if row.included and row.event is not None
    ]
    final_aggregate = weighted_aggregate(round_idx, "adjudicated_final", final_updates)

    ledger = build_round_ledger(rc, plan, rows, close_aggregate, final_aggregate, summary)

    rows_dict: list[dict[str, Any]] = []
    for row in rows:
        row_dict = to_jsonable(row)
        row_dict["disposition"] = row.disposition
        row_dict["attribution"] = row.attribution
        rows_dict.append(row_dict)

    record = {
        "seed": seed,
        "scenario_hash": scenario_hash,
        "round_idx": round_idx,
        "round_config": to_jsonable(rc),
        "plan": to_jsonable(plan),
        "rows": rows_dict,
        "close_aggregate": to_jsonable(close_aggregate),
        "final_aggregate": to_jsonable(final_aggregate),
        "adjudication_summary": summary.to_dict(),
        "ledger": ledger,
    }
    return record, rows


def run_pipeline(
    scenario: Scenario,
    db_path: str | Path = C.DB_PATH,
    output_dir: str | Path = C.OUTPUT_DIR,
    *,
    resume: bool = False,
    stop_after: int | None = None,
    export: bool = True,
) -> PipelineResult:
    db_path = Path(db_path)
    output_dir = Path(output_dir)
    scenario_hash = event_stream_sha256(scenario.events)

    if not resume:
        reset_database(db_path)
    conn = connect(db_path)
    try:
        init_schema(conn, seed=scenario.seed, scenario_hash=scenario_hash,
                    n_rounds=len(scenario.rounds))
        settled = load_settled_rounds(conn) if resume else []
        if resume:
            records = load_all_records(conn)
            history = HistoryTracker.from_snapshot_records(scenario.stations, records)
        else:
            records = []
            history = HistoryTracker(scenario.stations)

        new_processed = 0
        stopped_after: int | None = None
        for round_idx in range(len(scenario.rounds)):
            if round_idx in settled:
                continue
            record, rows = process_round(
                round_idx, scenario, history,
                seed=scenario.seed, scenario_hash=scenario_hash,
            )
            save_round_record(conn, record)
            history.observe_rows(rows)
            records.append(record)
            new_processed += 1
            if stop_after is not None and new_processed >= stop_after:
                stopped_after = round_idx + 1
                break

        records.sort(key=lambda r: r["round_idx"])
        complete = len(records) == len(scenario.rounds)
    finally:
        conn.close()

    verification = None
    output_paths: dict[str, Path] = {}
    if export and complete:
        output_paths, verification = export_outputs(scenario, records, output_dir, db_path=db_path)

    return PipelineResult(
        records=records, complete=complete, stopped_after=stopped_after,
        db_path=db_path, output_dir=output_dir,
        verification=verification, output_paths=output_paths,
    )


def export_outputs(
    scenario: Scenario,
    records: list[dict[str, Any]],
    output_dir: str | Path,
    *,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Path], dict[str, Any]]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stations_dict = [to_jsonable(s) for s in scenario.stations]
    verification = verify_all(records, stations_dict)

    paths: dict[str, Path] = {}
    records_path = output_dir / "round_records.json"
    records_path.write_text(
        json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    paths["round_records"] = records_path

    verification_path = output_dir / "verification_report.json"
    verification_path.write_text(
        json.dumps(verification, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    paths["verification"] = verification_path

    stats_path = output_dir / "station_inclusion_stats.json"
    stats_path.write_text(
        json.dumps(
            {"station_stats": verification["station_inclusion_stats"],
             "tier_summary": verification["tier_inclusion_summary"]},
            ensure_ascii=False, indent=2,
        ) + "\n", encoding="utf-8",
    )
    paths["station_stats"] = stats_path

    csv_path = output_dir / "round_ledger.csv"
    ledger_columns = [
        ("round_idx", "轮次"),
        ("budget_quota_bytes", "预算额度(字节)"),
        ("allocated_bytes", "已分配额度(字节)"),
        ("actual_occupied_bytes", "实际占用额度(字节)"),
        ("budget_headroom_bytes", "预算余量(字节)"),
        ("participant_count", "参与站点数"),
        ("included_update_count", "纳入更新数"),
        ("not_included_count", "未纳入数"),
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in ledger_columns])
        for record in records:
            ledger = record["ledger"]
            writer.writerow([ledger[key] for key, _ in ledger_columns])
    paths["ledger_csv"] = csv_path

    stats_csv = output_dir / "station_inclusion_stats.csv"
    stat_columns = [
        ("station_id", "站点"), ("tier_label", "梯队"),
        ("candidate_rounds", "候选轮次"), ("selected_rounds", "授权轮次"),
        ("included_rounds", "纳入轮次"), ("inclusion_ratio", "纳入比例"),
        ("on_time_rounds", "准时纳入"), ("admitted_late_rounds", "迟到补入"),
        ("budget_rejected_rounds", "预算拒绝"), ("late_beyond_rounds", "迟到超窗"),
        ("payload_missing_rounds", "载荷缺失"), ("window_settled_rounds", "窗口已结算"),
    ]
    with stats_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in stat_columns])
        for stat in verification["station_inclusion_stats"]:
            writer.writerow([stat[key] for key, _ in stat_columns])
    paths["station_stats_csv"] = stats_csv

    estimation_csv = output_dir / "estimation_details.csv"
    station_by_id = {s.station_id: s for s in scenario.stations}
    est_columns = [
        ("round_idx", "轮次"), ("station_id", "站点"), ("tier_label", "梯队"),
        ("update_size_bytes", "更新大小(字节)"),
        ("link_rate_bps", "链路速率(B/s)"), ("avg_latency_s", "平均时延(s)"),
        ("transfer_seconds", "预计传输时长(s)"),
        ("earliest_start_s", "最早开始时刻(s)"),
        ("earliest_complete_s", "预计完成时刻(s)"),
        ("window_capacity_bytes", "在线窗口可传输量(字节)"),
        ("budget_occupy_bytes", "预算占用(字节)"),
        ("feasible", "本轮可行"), ("infeasible_reasons", "不可行原因"),
    ]
    with estimation_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in est_columns])
        for record in records:
            for row in record.get("rows", []):
                est = row.get("estimate") or {}
                station = station_by_id.get(row["station_id"])
                writer.writerow([
                    record["round_idx"], row["station_id"],
                    station.tier_label if station else row.get("tier", ""),
                    est.get("update_size_bytes"),
                    station.link_rate_bps if station else "",
                    station.avg_latency_s if station else "",
                    est.get("transfer_seconds"),
                    est.get("earliest_start_s"), est.get("earliest_complete_s"),
                    est.get("window_capacity_bytes"),
                    est.get("budget_occupy_bytes"),
                    "是" if est.get("feasible") else "否",
                    "；".join(est.get("infeasible_reasons", [])),
                ])
    paths["estimation_csv"] = estimation_csv

    station_rounds_csv = output_dir / "station_rounds.csv"
    sr_columns = [
        ("round_idx", "轮次"), ("station_id", "站点"), ("tier", "梯队"),
        ("selected", "入选"), ("plan_order", "窗口序号"),
        ("assigned_start_s", "分配开始(s)"), ("assigned_end_s", "分配完成(s)"),
        ("plan_exclusion", "计划排除依据"),
        ("allocated_bytes", "已分配(字节)"),
        ("event_start_s", "事件开始(s)"), ("event_complete_s", "事件完成(s)"),
        ("event_size_bytes", "事件大小(字节)"), ("lost", "丢失"),
        ("payload_valid", "载荷有效"), ("sample_weight", "样本权重"),
        ("disposition", "裁决状态"), ("attribution", "归因代码"),
        ("included", "纳入聚合"), ("lateness_s", "迟到幅度(s)"),
        ("hist_inclusion_ratio", "历史纳入比例"),
    ]
    with station_rounds_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in sr_columns])
        for record in records:
            for row in record.get("rows", []):
                event = row.get("event") or {}
                ruling = row.get("ruling") or {}
                flat = {
                    "round_idx": record["round_idx"],
                    "station_id": row["station_id"], "tier": row.get("tier"),
                    "selected": int(bool(row.get("selected"))),
                    "plan_order": row.get("plan_order"),
                    "assigned_start_s": row.get("assigned_start_s"),
                    "assigned_end_s": row.get("assigned_end_s"),
                    "plan_exclusion": row.get("plan_exclusion") or "",
                    "allocated_bytes": row.get("allocated_bytes"),
                    "event_start_s": event.get("event_start_s"),
                    "event_complete_s": event.get("event_complete_s"),
                    "event_size_bytes": event.get("size_bytes"),
                    "lost": int(bool(event.get("lost"))),
                    "payload_valid": int(bool(event.get("payload_valid"))),
                    "sample_weight": event.get("sample_weight"),
                    "disposition": row.get("disposition") or "",
                    "attribution": row.get("attribution") or "",
                    "included": int(bool(row.get("included"))),
                    "lateness_s": ruling.get("lateness_s"),
                    "hist_inclusion_ratio": ruling.get("hist_inclusion_ratio"),
                }
                writer.writerow([flat[key] for key, _ in sr_columns])
    paths["station_rounds_csv"] = station_rounds_csv

    summary = build_run_summary(scenario, records, verification, db_path)
    summary_path = output_dir / "run_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    paths["summary"] = summary_path

    report_path = output_dir / "report.md"
    report_path.write_text(
        render_report(scenario, records, verification, summary), encoding="utf-8"
    )
    paths["report"] = report_path
    return paths, verification


def build_run_summary(
    scenario: Scenario, records: list[dict], verification: dict,
    db_path: str | Path | None,
) -> dict[str, Any]:
    total_budget = sum(r["ledger"]["budget_quota_bytes"] for r in records)
    total_allocated = sum(r["ledger"]["allocated_bytes"] for r in records)
    total_actual = sum(r["ledger"]["actual_occupied_bytes"] for r in records)
    total_unreconciled = sum(
        r["ledger"]["budget_reconciliation"]["unreconciled_bytes"] for r in records
    )
    conservation_rounds = sum(
        1 for r in records if r["ledger"]["conservation_checks"]["conservation_ok"]
    )
    empty_rounds = [
        r["round_idx"] for r in records if r["final_aggregate"]["empty"]
    ]
    late_total = sum(r["adjudication_summary"]["late_count"] for r in records)
    arrived_valid_total = sum(
        r["adjudication_summary"]["arrived_valid_count"] for r in records
    )
    missing_total = sum(r["adjudication_summary"]["missing_count"] for r in records)
    candidate_total = sum(r["adjudication_summary"]["candidate_count"] for r in records)
    admitted_late_total = sum(
        r["adjudication_summary"]["admitted_late_count"] for r in records
    )
    return {
        "seed": scenario.seed,
        "scenario_hash": event_stream_sha256(scenario.events),
        "round_count": len(records),
        "station_count": len(scenario.stations),
        "event_count": len(scenario.events),
        "db_path": str(db_path) if db_path else None,
        "totals": {
            "budget_quota_bytes": total_budget,
            "allocated_bytes": total_allocated,
            "actual_occupied_bytes": total_actual,
            "unreconciled_bytes": total_unreconciled,
        },
        "conservation_rounds_ok": conservation_rounds,
        "empty_aggregation_rounds": empty_rounds,
        "overall_adjudication_rates": {
            "candidate_updates": candidate_total,
            "arrived_valid_updates": arrived_valid_total,
            "late_updates": late_total,
            "missing_updates": missing_total,
            "admitted_late_updates": admitted_late_total,
            "late_ratio": round(late_total / arrived_valid_total, 6) if arrived_valid_total else 0.0,
            "missing_ratio": round(missing_total / candidate_total, 6) if candidate_total else 0.0,
        },
        "verification_all_ok": verification["all_rounds_verified"],
        "verification_anomaly_count": verification["anomaly_count"],
        "max_kernel_vs_independent_abs_err": verification["max_kernel_vs_independent_abs_err"],
        "tier_inclusion_summary": verification["tier_inclusion_summary"],
    }


def render_report(scenario: Scenario, records: list[dict], verification: dict,
                  summary: dict) -> str:
    lines: list[str] = []
    lines.append("# 海洋观测网络夜间训练协调 — 运行报告")
    lines.append("")
    lines.append(f"- 固定种子：`{scenario.seed}`；事件流 SHA256：`{summary['scenario_hash']}`")
    lines.append(f"- 轮次数：{summary['round_count']}；站点数：{summary['station_count']}；事件数：{summary['event_count']}")
    lines.append(
        f"- 账目守恒轮次：{summary['conservation_rounds_ok']}/{summary['round_count']}；"
        f"对账不平字节合计：{summary['totals']['unreconciled_bytes']}"
    )
    lines.append(
        f"- 独立核算：{'全部通过' if summary['verification_all_ok'] else '存在偏差'}；"
        f"异常数：{summary['verification_anomaly_count']}；"
        f"内核-独立最大绝对误差：{summary['max_kernel_vs_independent_abs_err']:.3e}"
    )
    lines.append(f"- 空聚合轮次（显式标记，非零向量）：{summary['empty_aggregation_rounds'] or '无'}")
    rates = summary.get("overall_adjudication_rates", {})
    if rates:
        lines.append(
            f"- 全局容错指标：迟到 {rates['late_updates']}/{rates['arrived_valid_updates']} "
            f"= {rates['late_ratio']:.3f}（其中补入 {rates['admitted_late_updates']}）；"
            f"缺失 {rates['missing_updates']}/{rates['candidate_updates']} "
            f"= {rates['missing_ratio']:.3f}"
        )
    lines.append("")

    lines.append("## 逐轮预算与参与账目")
    lines.append("")
    lines.append("| 轮次 | 预算额度 | 已分配 | 实际占用 | 参与 | 纳入 | 未纳入 | 空聚合 | 对账不平 |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|:---:|---:|")
    for record in records:
        ledger = record["ledger"]
        empty = "是" if record["final_aggregate"]["empty"] else ""
        unrecon = ledger["budget_reconciliation"]["unreconciled_bytes"]
        lines.append(
            f"| {record['round_idx']} | {ledger['budget_quota_bytes']} | "
            f"{ledger['allocated_bytes']} | {ledger['actual_occupied_bytes']} | "
            f"{ledger['participant_count']} | {ledger['included_update_count']} | "
            f"{ledger['not_included_count']} | {empty} | {unrecon} |"
        )
    lines.append("")

    lines.append("## 逐轮归因计数")
    lines.append("")
    lines.append("| 轮次 | 准时纳入 | 迟到补入 | 迟到超窗 | 载荷缺失 | 窗口已结算 | 预算拒绝 | 迟到率 | 缺失率 |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for record in records:
        ac = record["ledger"]["attribution_counts"]
        rates = record["adjudication_summary"]
        inc = record["ledger"]["included_by_disposition"]
        lines.append(
            f"| {record['round_idx']} | {inc[C.DISP_ON_TIME]} | "
            f"{inc[C.DISP_ADMITTED_LATE]} | {ac[C.DISP_LATE_BEYOND]} | "
            f"{ac[C.DISP_PAYLOAD_MISSING]} | {ac[C.DISP_WINDOW_SETTLED]} | "
            f"{ac[C.DISP_BUDGET_REJECTED]} | {rates['late_ratio']:.3f} | "
            f"{rates['missing_ratio']:.3f} |"
        )
    lines.append("")

    lines.append("## 梯队纳入比例（偏远站点系统性排除复核）")
    lines.append("")
    lines.append("| 梯队 | 站点数 | 候选轮次 | 纳入轮次 | 平均纳入比例 | 最低站点比例 | 最高站点比例 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for tier in verification["tier_inclusion_summary"]:
        lines.append(
            f"| {tier['tier_label']}({tier['tier']}) | {tier['station_count']} | "
            f"{tier['candidate_rounds']} | {tier['included_rounds']} | "
            f"{tier['avg_inclusion_ratio']:.3f} | {tier['min_station_inclusion_ratio']:.3f} | "
            f"{tier['max_station_inclusion_ratio']:.3f} |"
        )
    lines.append("")

    lines.append("## 浮标级纳入统计")
    lines.append("")
    lines.append("| 站点 | 梯队 | 候选 | 授权 | 纳入 | 纳入比例 | 准时 | 补入 | 预算拒绝 | 超窗 | 载荷缺失 | 已结算 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for st in verification["station_inclusion_stats"]:
        lines.append(
            f"| {st['station_id']} | {st['tier_label']} | {st['candidate_rounds']} | "
            f"{st['selected_rounds']} | {st['included_rounds']} | {st['inclusion_ratio']:.3f} | "
            f"{st['on_time_rounds']} | {st['admitted_late_rounds']} | "
            f"{st['budget_rejected_rounds']} | {st['late_beyond_rounds']} | "
            f"{st['payload_missing_rounds']} | {st['window_settled_rounds']} |"
        )
    lines.append("")

    if verification["anomalies"]:
        lines.append("## 核验异常")
        lines.append("")
        for anomaly in verification["anomalies"]:
            lines.append(f"- {anomaly}")
        lines.append("")
    else:
        lines.append("## 核验结论")
        lines.append("")
        lines.append("- 独立纯 Python 核算与 NumPy 内核在所有轮次容差内一致。")
        lines.append("- 所有轮次预算约束、计划守恒、裁决守恒与对账守恒均通过。")
        lines.append("- 窗口裁剪 / 容错纳入 / 权重归一三类偏差来源已在 `verification_report.json` 逐轮量化。")
        lines.append("")
    return "\n".join(lines)

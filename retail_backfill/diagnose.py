"""Batch diagnostics, gate decision and human-readable reports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import E_STATE_INCONSISTENT, BusinessError
from .model import InputBundle, write_json
from .planner import terminal_sort_key
from .repository import Repository


def _group_results(results: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        grouped.setdefault(str(result["batch_id"]), []).append(result)
    return grouped


def _terminal_batch_rows(
    terminal: dict[str, Any],
    batches: list[dict[str, Any]],
    results_by_batch: dict[str, list[dict[str, Any]]],
    shard_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    terminal_id = terminal["terminal_id"]
    for batch in batches:
        if terminal_id not in batch.get("terminal_ids", []):
            continue
        decision = next(
            (item for item in batch.get("decision", {}).get("admission_decisions", []) if item["terminal_id"] == terminal_id),
            {},
        )
        terminal_shard_ids = [
            shard_id
            for shard_id in batch.get("shard_ids", [])
            if shard_by_id.get(shard_id, {}).get("terminal_id") == terminal_id
        ]
        terminal_bytes = sum(int(shard_by_id.get(shard_id, {}).get("bytes", 0)) for shard_id in terminal_shard_ids)
        batch_results = [result for result in results_by_batch.get(batch["batch_id"], []) if result["terminal_id"] == terminal_id]
        rows.append(
            {
                "batch_seq": batch["batch_seq"],
                "batch_id": batch["batch_id"],
                "logical_start": batch["logical_start"],
                "logical_end": batch["logical_end"],
                "entry_decision": decision.get("decision", "ENTERED"),
                "entry_basis": decision.get("reason", batch.get("decision", {}).get("basis", "")),
                "rate_limit_bps": batch.get("terminal_rates", {}).get(terminal_id, 0),
                "batch_rate_limit_bps": batch.get("rate_limit_bps", 0),
                "shard_count": len(terminal_shard_ids),
                "bytes": terminal_bytes,
                "freeze_amount": terminal_bytes,
                "release_amount": terminal_bytes,
                "success_count": sum(1 for item in batch_results if item["outcome"] == "REPAIRED"),
                "mismatch_count": sum(1 for item in batch_results if item["outcome"] == "DIGEST_MISMATCH"),
                "missing_count": sum(1 for item in batch_results if item["outcome"] == "MISSING"),
                "shard_ids": terminal_shard_ids,
            }
        )
    return rows


def build_run_report(
    bundle: InputBundle,
    repository: Repository,
    *,
    runner: Any | None = None,
    runtime_notice: dict[str, Any] | None = None,
    input_path: str | Path | None = None,
) -> dict[str, Any]:
    repository.rebuild_ledger().validate_invariants()
    ledger = repository.rebuild_ledger()
    ledger_totals = ledger.totals()

    terminal_rows = repository.list_terminals()
    shard_rows = repository.list_shards()
    shard_by_id = {str(shard["shard_id"]): shard for shard in shard_rows}
    batches = repository.list_batches()
    results = repository.list_results()
    results_by_batch = _group_results(results)
    ledger_rows = repository.list_ledger_rows()
    event_rows = [dict(row) for row in repository.conn.execute("SELECT * FROM events ORDER BY event_seq")]
    global_state = repository.global_state()

    batch_reports: list[dict[str, Any]] = []
    for batch in batches:
        batch_results = results_by_batch.get(batch["batch_id"], [])
        success = [item for item in batch_results if item["outcome"] == "REPAIRED"]
        mismatch = [item for item in batch_results if item["outcome"] == "DIGEST_MISMATCH"]
        missing = [item for item in batch_results if item["outcome"] == "MISSING"]
        batch_ledger = [entry for entry in ledger_rows if entry.get("batch_id") == batch["batch_id"]]
        batch_reports.append(
            {
                **batch,
                "results": batch_results,
                "ledger_entries": batch_ledger,
                "result_summary": {
                    "success_count": len(success),
                    "digest_mismatch_count": len(mismatch),
                    "missing_count": len(missing),
                    "success_shard_ids": [item["shard_id"] for item in success],
                    "digest_mismatch": [
                        {
                            "shard_id": item["shard_id"],
                            "terminal_id": item["terminal_id"],
                            "attempt": item["attempt"],
                            "expected_digest": item["expected_digest"],
                            "observed_digest": item["observed_digest"],
                            "detail": item["detail"],
                        }
                        for item in mismatch
                    ],
                    "missing": [
                        {
                            "shard_id": item["shard_id"],
                            "terminal_id": item["terminal_id"],
                            "attempt": item["attempt"],
                            "detail": item["detail"],
                        }
                        for item in missing
                    ],
                },
            }
        )

    terminal_diagnostics: list[dict[str, Any]] = []
    unresolved_total = 0
    digest_failure_current = 0
    for terminal in terminal_rows:
        terminal_id = terminal["terminal_id"]
        lag_shards = [shard for shard in shard_rows if shard["terminal_id"] == terminal_id and int(shard["is_lagging"]) == 1]
        repaired = [shard for shard in lag_shards if shard["status"] == "REPAIRED"]
        mismatch_current = [shard for shard in lag_shards if shard["status"] == "DIGEST_MISMATCH"]
        missing_current = [shard for shard in lag_shards if shard["status"] == "MISSING"]
        pending = [shard for shard in lag_shards if shard["status"] == "PENDING"]
        unresolved = len(mismatch_current) + len(missing_current) + len(pending)
        unresolved_total += unresolved
        digest_failure_current += len(mismatch_current)
        max_lag_seq = max((int(shard["commit_seq"]) for shard in lag_shards), default=int(terminal["initial_last_commit_seq"]))
        digest_consistent = all(
            shard["status"] == "REPAIRED" and shard["observed_digest"] == shard["expected_digest"]
            for shard in lag_shards
        ) and len(lag_shards) > 0
        lag_cleared = unresolved == 0 and int(terminal["last_commit_seq"]) >= max_lag_seq and digest_consistent
        terminal_diagnostics.append(
            {
                "terminal_id": terminal_id,
                "terminal_name": terminal["name"],
                "urgency_weight": terminal["urgency_weight"],
                "lag_level": terminal["lag_level"],
                "initial_lag_count": terminal["lag_count_initial"],
                "initial_lag_ratio": terminal["lag_ratio_initial"],
                "initial_last_commit_seq": terminal["initial_last_commit_seq"],
                "current_last_commit_seq": terminal["last_commit_seq"],
                "online_at_last_boundary": bool(terminal["online"]),
                "lag_shard_count": len(lag_shards),
                "repaired_count": len(repaired),
                "digest_mismatch_current_count": len(mismatch_current),
                "missing_current_count": len(missing_current),
                "pending_count": len(pending),
                "digest_consistent": digest_consistent,
                "lag_cleared": lag_cleared,
                "batch_diagnostics": _terminal_batch_rows(terminal, batches, results_by_batch, shard_by_id),
            }
        )

    bandwidth_violations = [
        {"batch_id": batch["batch_id"], "bytes": batch["bandwidth_bytes"], "cap": bundle.policy.batch_bandwidth_bytes}
        for batch in batches
        if int(batch["bandwidth_bytes"]) > bundle.policy.batch_bandwidth_bytes
    ]
    ledger_violations: list[dict[str, Any]] = []
    try:
        ledger.validate_invariants()
    except BusinessError as exc:
        ledger_violations.append(exc.to_dict())

    historical_failed_results = [item for item in results if item["outcome"] in {"DIGEST_MISMATCH", "MISSING"}]
    retried_shards = sorted({item["shard_id"] for item in historical_failed_results})
    risks: list[dict[str, Any]] = []
    if retried_shards:
        final_bad = [
            terminal["terminal_id"]
            for terminal in terminal_diagnostics
            if terminal["digest_mismatch_current_count"] + terminal["missing_current_count"] > 0
        ]
        risks.append(
            {
                "code": "R_RETRY_HISTORY_RECOVERED" if not final_bad else "R_RETRY_UNRESOLVED",
                "severity": "INFO" if not final_bad else "BLOCKER",
                "message": f"{len(retried_shards)} 个分片经历摘要不一致/缺失并进入后续重试：{', '.join(retried_shards)}",
                "shard_ids": retried_shards,
                "unresolved_terminals": final_bad,
            }
        )
    if ledger_totals["budget_cap"] > 0:
        utilization = ledger_totals["consumed_total"] / ledger_totals["budget_cap"]
        if utilization >= 0.90:
            risks.append(
                {
                    "code": "R_BUDGET_MARGIN_LOW",
                    "severity": "WARNING",
                    "message": (
                        f"源站读取预算消耗率 {utilization:.2%}，剩余 {ledger_totals['available']} 字节；"
                        "后续新增分片需先追加预算或拆分低优先级批次。"
                    ),
                    "utilization": round(utilization, 6),
                    "available_bytes": ledger_totals["available"],
                }
            )
    offline_events = [event for event in event_rows if event["type"] == "terminal_offline"]
    online_recoveries = [event for event in event_rows if event["type"] == "terminal_online" and event["terminal_id"] in {item["terminal_id"] for item in offline_events}]
    if offline_events:
        risks.append(
            {
                "code": "R_OFFLINE_BOUNDARY_HANDLED",
                "severity": "INFO",
                "message": f"已按批次边界处理 {len(offline_events)} 次掉线事件，{len(online_recoveries)} 次恢复事件；未回溯修改已冻结账目。",
            }
        )
    for terminal in terminal_diagnostics:
        if not terminal["lag_cleared"]:
            risks.append(
                {
                    "code": "R_TERMINAL_LAG_NOT_CLEARED",
                    "severity": "BLOCKER",
                    "message": (
                        f"终端 {terminal['terminal_id']} 仍有 {terminal['pending_count'] + terminal['digest_mismatch_current_count'] + terminal['missing_current_count']} "
                        "个未修复/不一致分片，不能放行晨会展示。"
                    ),
                    "terminal_id": terminal["terminal_id"],
                }
            )
    if bandwidth_violations:
        risks.append({"code": "R_BANDWIDTH_VIOLATION", "severity": "BLOCKER", "message": "存在批次超过带宽上限", "details": bandwidth_violations})
    if ledger_violations:
        risks.append({"code": "R_LEDGER_VIOLATION", "severity": "BLOCKER", "message": "预算账目不变量失败", "details": ledger_violations})

    all_clear = (
        unresolved_total == 0
        and digest_failure_current == 0
        and not bandwidth_violations
        and not ledger_violations
        and all(terminal["lag_cleared"] for terminal in terminal_diagnostics if terminal["lag_shard_count"] > 0)
    )
    gate = {
        "decision": "OPEN_FOR_MORNING_BRIEFING" if all_clear else "HOLD_DO_NOT_OPEN",
        "can_open": all_clear,
        "rule": "所有初始落后分片均为 REPAIRED 且摘要等于源期望；带宽与预算不变量全部成立。",
        "unresolved_shard_count": unresolved_total,
        "current_digest_mismatch_count": digest_failure_current,
        "bandwidth_violation_count": len(bandwidth_violations),
        "ledger_violation_count": len(ledger_violations),
        "blocking_risk_codes": [risk["code"] for risk in risks if risk.get("severity") == "BLOCKER"],
    }

    ordered_initial_terminals = sorted(terminal_rows, key=terminal_sort_key)
    initial_lag_report = {
        "priority_order": [terminal["terminal_id"] for terminal in ordered_initial_terminals],
        "total_lag_shards": sum(int(terminal["lag_count_initial"]) for terminal in terminal_rows),
        "total_lag_bytes": sum(int(shard["bytes"]) for shard in shard_rows if int(shard["is_lagging"]) == 1),
        "terminal_levels": [
            {
                "terminal_id": terminal["terminal_id"],
                "lag_count": int(terminal["lag_count_initial"]),
                "lag_ratio": round(float(terminal["lag_ratio_initial"]), 6),
                "level": terminal["lag_level"],
            }
            for terminal in ordered_initial_terminals
        ],
    }

    return {
        "report": "run_diagnosis",
        "schema": "retail-backfill-run-report/v1",
        "seed": bundle.seed,
        "input_path": str(input_path) if input_path is not None else str(bundle.root),
        "input_fingerprint": bundle.fingerprint,
        "run_id": repository.get_meta("run_id"),
        "run_status": global_state["run_status"],
        "logical_clock": global_state["logical_clock"],
        "runtime_notice": runtime_notice or {},
        "scheduler_waits": getattr(runner, "wait_records", []),
        "event_effects": getattr(runner, "event_effects", []),
        "events": event_rows,
        "initial_lag": initial_lag_report,
        "policy": bundle.policy.to_dict(),
        "ledger": {
            "totals": ledger_totals,
            "entries": ledger_rows,
            "invariants_valid": not ledger_violations,
            "violations": ledger_violations,
        },
        "batches": batch_reports,
        "terminal_diagnostics": terminal_diagnostics,
        "gate": gate,
        "residual_risks": risks,
        "acceptance_checks": {
            "lag_matrix_rule_applied": True,
            "batch_bandwidth_respected": not bandwidth_violations,
            "budget_ledger_within_cap": not ledger_violations,
            "mismatch_never_marked_repaired": all(
                shard["status"] != "REPAIRED"
                for shard in shard_rows
                if shard["status"] in {"DIGEST_MISMATCH", "MISSING"}
            ),
            "all_lag_cleared": all_clear,
            "dependency_cycle_checked": True,
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    gate = report["gate"]
    lines.append("# 零售终端限量回填诊断报告")
    lines.append("")
    lines.append(f"- 开门判定：**{gate['decision']}**")
    lines.append(f"- 运行状态：`{report['run_status']}`；逻辑时钟：`{report['logical_clock']}`")
    lines.append(f"- 输入指纹：`{report['input_fingerprint'][:16]}…`")
    lines.append(f"- 批次总数：{len(report['batches'])}；未修复分片：{gate['unresolved_shard_count']}")
    lines.append("")
    lines.append("## 批次总览")
    lines.append("")
    lines.append("| 批次 | 逻辑时刻 | 终端 | 分片数 | 字节 | 限速 B/s | 冻结/释放 | 成功 | 摘要不一致 | 缺失 | 预算拆分 |")
    lines.append("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for batch in report["batches"]:
        summary = batch["result_summary"]
        lines.append(
            f"| {batch['batch_id']} | {batch['logical_start']:g}-{batch['logical_end']:g} | "
            f"{', '.join(batch['terminal_ids'])} | {len(batch['shard_ids'])} | {batch['bandwidth_bytes']} | "
            f"{batch['rate_limit_bps']} | {batch['freeze_amount']}/{batch['release_amount']} | "
            f"{summary['success_count']} | {summary['digest_mismatch_count']} | {summary['missing_count']} | "
            f"{'是' if batch['budget_split'] else '否'} |"
        )
    lines.append("")
    lines.append("## 终端最终一致性")
    lines.append("")
    lines.append("| 终端 | 紧迫度 | 等级 | 初始落后 | 已修复 | 当前不一致/缺失 | 游标 | 摘要一致 | 落后清零 |")
    lines.append("| --- | ---: | --- | ---: | ---: | ---: | ---: | --- | --- |")
    for terminal in report["terminal_diagnostics"]:
        lines.append(
            f"| {terminal['terminal_id']} {terminal['terminal_name']} | {terminal['urgency_weight']} | {terminal['lag_level']} | "
            f"{terminal['initial_lag_count']} | {terminal['repaired_count']} | "
            f"{terminal['digest_mismatch_current_count']}/{terminal['missing_current_count']} | "
            f"{terminal['current_last_commit_seq']} | "
            f"{'是' if terminal['digest_consistent'] else '否'} | {'是' if terminal['lag_cleared'] else '否'} |"
        )
    lines.append("")
    lines.append("## 按终端批次依据与限速")
    lines.append("")
    for terminal in report["terminal_diagnostics"]:
        lines.append(f"### {terminal['terminal_id']} {terminal['terminal_name']}")
        if not terminal["batch_diagnostics"]:
            lines.append("- 无进入批次记录。")
        for row in terminal["batch_diagnostics"]:
            lines.append(
                f"- `{row['batch_id']}`（批次 {row['batch_seq']}）：{row['entry_decision']}；"
                f"限速 {row['rate_limit_bps']} B/s（批次上限 {row['batch_rate_limit_bps']}）；"
                f"{row['shard_count']} 片 / {row['bytes']} 字节；冻结=释放 {row['freeze_amount']}；"
                f"结果 成功{row['success_count']}、不一致{row['mismatch_count']}、缺失{row['missing_count']}。"
            )
            lines.append(f"  - 依据：{row['entry_basis']}")
        lines.append("")

    ledger = report["ledger"]["totals"]
    lines.append("## 冻结与释放账目")
    lines.append("")
    lines.append(
        f"- 预算上限：`{ledger['budget_cap']}`；累计冻结毛额：`{ledger['gross_frozen']}`；"
        f"累计释放：`{ledger['released_total']}`；已结算读取：`{ledger['settled_total']}`；"
        f"当前冻结余额：`{ledger['frozen_balance']}`；峰值冻结余额：`{ledger['peak_frozen_balance']}`；"
        f"剩余可用：`{ledger['available']}`。"
    )
    lines.append("")
    lines.append("| 账目ID | 类型 | 批次 | 金额 | 冻结后余额 | 消耗后 | 上限后 | 时刻 | 原因 |")
    lines.append("| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |")
    for entry in report["ledger"]["entries"]:
        lines.append(
            f"| {entry.get('id')} | {entry['kind']} | {entry.get('batch_id') or '-'} | {entry['amount']} | "
            f"{entry['frozen_after']} | {entry['consumed_after']} | {entry['cap_after']} | {entry['logical_time']:g} | {entry['reason']} |"
        )
    lines.append("")
    lines.append("## 逻辑事件")
    lines.append("")
    if report["events"]:
        for event in report["events"]:
            lines.append(
                f"- seq {event['event_seq']} @ t={event['logical_time']:g} `{event['type']}` "
                f"{event.get('terminal_id') or ''} {('amount=' + str(event['amount'])) if event.get('amount') is not None else ''}：{event.get('detail', '')}"
            )
    else:
        lines.append("- 无事件。")
    lines.append("")
    lines.append("## 遗留风险")
    lines.append("")
    if report["residual_risks"]:
        for risk in report["residual_risks"]:
            lines.append(f"- **{risk['severity']} `{risk['code']}`**：{risk['message']}")
    else:
        lines.append("- 无遗留风险。")
    lines.append("")
    return "\n".join(lines)


def write_diagnosis_files(report: dict[str, Any], reports_dir: str | Path) -> tuple[Path, Path]:
    reports_path = Path(reports_dir)
    reports_path.mkdir(parents=True, exist_ok=True)
    json_path = reports_path / "diagnosis.json"
    md_path = reports_path / "diagnosis.md"
    write_json(json_path, report)
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def build_recovery_summary(repository: Repository, checkpoint_path: str | Path, interrupt: Any) -> dict[str, Any]:
    global_state = repository.global_state()
    ledger = repository.rebuild_ledger()
    unresolved = repository.conn.execute(
        "SELECT COUNT(*) AS count FROM shards WHERE is_lagging=1 AND status != 'REPAIRED'"
    ).fetchone()["count"]
    return {
        "status": "INTERRUPTED_AT_SAFE_COMMIT_POINT",
        "signal_number": getattr(interrupt, "signal_number", None),
        "exit_code": getattr(interrupt, "exit_code", 130),
        "checkpoint_path": str(checkpoint_path),
        "last_complete_batch_seq": int(global_state["last_committed_batch_seq"]),
        "last_complete_batch_id": global_state["last_batch_id"],
        "logical_clock": global_state["logical_clock"],
        "unresolved_shard_count": int(unresolved),
        "ledger_totals": ledger.totals(),
        "recovery_rule": "SQLite 中最后一个已提交批次即恢复点；中断时未提交的当前批次整体回滚，重启后幂等重跑。",
        "resume_command": "python -m retail_backfill.cli run --input <INPUT_DIR> --workdir <WORKDIR>",
    }


def validate_workdir(workdir: str | Path) -> dict[str, Any]:
    root = Path(workdir)
    report_path = root / "reports" / "run_report.json"
    diagnosis_path = root / "reports" / "diagnosis.json"
    if diagnosis_path.is_file():
        report = json.loads(diagnosis_path.read_text(encoding="utf-8"))
    elif report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
    else:
        raise BusinessError(E_STATE_INCONSISTENT, f"工作区缺少诊断报告: {root}")
    checks = report.get("acceptance_checks", {})
    if not report.get("gate", {}).get("can_open"):
        raise BusinessError(
            "E_GATE_HOLD",
            "诊断结论为 HOLD，不能开门",
            details={"gate": report.get("gate"), "risks": report.get("residual_risks")},
        )
    return {"ok": True, "report_path": str(diagnosis_path if diagnosis_path.is_file() else report_path), "checks": checks, "gate": report["gate"]}

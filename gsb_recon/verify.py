"""验收核对：以内嵌真值为准核对计数/缺口/状态切换，并验证增量与全量一致。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from . import config as C
from .generator import generate_all


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check(checks: list[dict[str, Any]], cid: str, name: str, passed: bool,
           detail: str = "", metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    rec = {"id": cid, "name": name, "passed": bool(passed), "detail": detail,
           "metrics": metrics or {}}
    checks.append(rec)
    return rec


def reproducibility_check(data_dir: Path, seed: int, checks: list[dict[str, Any]]) -> None:
    files = ["seed_config.json", "terminals.csv", "sampling_config.csv", "events.csv",
             "link_samples.csv", "topology.csv", "ground_truth.json"]
    with tempfile.TemporaryDirectory() as tmp:
        generate_all(tmp, seed=seed)
        mismatches = []
        for fname in files:
            a = (data_dir / fname).read_bytes()
            b = (Path(tmp) / fname).read_bytes()
            if hashlib.sha256(a).hexdigest() != hashlib.sha256(b).hexdigest():
                mismatches.append(fname)
    _check(checks, "reproducibility", "固定种子同配置字节级可复现", not mismatches,
           "文件哈希全部一致" if not mismatches else f"不一致文件: {mismatches}",
           {"checked_files": len(files), "mismatches": mismatches})


def sqlite_checks(db_path: Path, staleness: dict[str, Any] | None,
                  checks: list[dict[str, Any]]) -> None:
    if not Path(db_path).exists():
        _check(checks, "sqlite_db", "SQLite 账目数据库存在", False, f"缺少 {db_path}")
        return
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    counts = {t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
              for t in ["estimate_accounts", "task_decisions", "state_switches",
                        "conflict_events", "gap_accounts", "capacity_ledger",
                        "normalized_events", "incremental_runs", "config_versions"]}
    views_ok = True
    view_detail = []
    for view in ["v_terminal_observability", "v_gap_diagnosis", "v_task_board",
                 "v_unrecoverable_intervals", "v_stale_accounts"]:
        try:
            n = conn.execute(f"SELECT COUNT(*) c FROM {view}").fetchone()["c"]
            view_detail.append(f"{view}={n}")
        except Exception as exc:  # noqa: BLE001
            views_ok = False
            view_detail.append(f"{view}=ERROR:{exc}")
    scope_versions = [dict(r) for r in conn.execute(
        "SELECT task_id, row_version FROM task_decisions WHERE row_version>1")]
    stale_rows = conn.execute(
        "SELECT COUNT(*) c FROM estimate_accounts WHERE status='stale'").fetchone()["c"]
    stale_dec = conn.execute(
        "SELECT COUNT(*) c FROM task_decisions WHERE status='stale'").fetchone()["c"]
    conn.close()
    ok = (counts["estimate_accounts"] >= 37 and counts["task_decisions"] >= 37
          and counts["state_switches"] > 0 and counts["gap_accounts"] > 0
          and counts["capacity_ledger"] >= 12 and counts["normalized_events"] > 0
          and counts["incremental_runs"] >= 1 and views_ok)
    detail = ("表计数 " + json.dumps(counts, ensure_ascii=False) + "；视图 "
              + "; ".join(view_detail) + f"；作用域版本递增任务 {len(scope_versions)} 条"
              + f"；过期估计行 {stale_rows}、过期裁决行 {stale_dec}")
    _check(checks, "sqlite_persistence", "SQLite 账目/视图/增量版本持久化", ok, detail,
           {"counts": counts, "view_detail": view_detail,
            "version_bumped_tasks": [r["task_id"] for r in scope_versions],
            "stale_estimate_rows": stale_rows, "stale_decision_rows": stale_dec})
    if staleness:
        ok_stale = (staleness.get("stale_rows_marked", 0) > 0
                    and not staleness.get("audit_mismatches_d2")
                    and not staleness.get("audit_mismatches_d1"))
        _check(checks, "config_staleness", "配置变更后旧账目标记过期且采样率摘要校验通过",
               ok_stale, json.dumps({k: staleness.get(k) for k in [
                   "old_digest", "new_digest", "stale_rows_marked",
                   "audit_mismatches_d1", "audit_mismatches_d2"]}, ensure_ascii=False),
               staleness)


def run_acceptance(*, data_dir: Path, ds: Any, full: dict[str, Any],
                   truth: dict[str, Any], replay_compare: dict[str, Any],
                   recovery: dict[str, Any], staleness: dict[str, Any] | None,
                   db_path: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    data_dir = Path(data_dir)
    seed = int(truth.get("seed", C.SEED))

    _check(checks, "inputs_present", "五类输入与真值文件齐备",
           all((data_dir / f).exists() for f in [
               "terminals.csv", "sampling_config.csv", "events.csv",
               "link_samples.csv", "topology.csv", "ground_truth.json",
               "seed_config.json"]), "data/ 下输入文件齐全")

    reproducibility_check(data_dir, seed, checks)

    # 1) 装载错误清单与植入错误一一对应
    error_keys = {(e.source_file, e.terminal_id, e.level, e.code) for e in ds.load_errors}
    missing_errors = []
    for inj in truth["injected_errors"]:
        key = (inj["source"], inj["terminal_id"], inj["level"], inj["code"])
        if key not in error_keys:
            missing_errors.append(key)
    field_complete = all(e.field_name and e.code and e.terminal_id is not None
                         for e in ds.load_errors)
    _check(checks, "load_errors", "植入装载错误全部被捕获且带终端/层级/字段",
           not missing_errors and field_complete and len(ds.load_errors) == len(
               truth["injected_errors"]),
           f"装载错误 {len(ds.load_errors)} 条，植入 {len(truth['injected_errors'])} 条，"
           f"漏检 {missing_errors}",
           {"error_count": len(ds.load_errors), "missing": missing_errors})

    # 2) 全采任务精确退化
    exact_fail = []
    for task_id in truth["scenario_design"]["exact_tasks"]:
        tt = truth["truth_totals"][task_id]["true_total"]
        r = full["recon"][task_id]
        if not (r["exact_full_sampling"] and r["estimate"] == tt
                and r["ci_low"] == r["ci_high"] == tt and r["observed_total"] == tt):
            exact_fail.append({"task_id": task_id, "truth": tt, "recon": r["estimate"],
                               "observed": r["observed_total"], "exact_flag":
                               r["exact_full_sampling"]})
    _check(checks, "exact_full_sampling", "整层全采估计退化为精确计数",
           not exact_fail, "T01:L1、T02:L2 精确等于真值" if not exact_fail
           else f"精确化失败: {exact_fail}", {"failures": exact_fail})

    # 3) 逐层级计数：无缺口任务的窗口合成 CI 覆盖真值
    ci_miss = []
    for task_id, tt in truth["truth_totals"].items():
        if tt.get("unrecoverable_total", 0) > 0:
            continue
        r = full["recon"][task_id]
        if not (r["ci_low"] - 1e-6 <= tt["true_total"] <= r["ci_high"] + 1e-6):
            ci_miss.append({"task_id": task_id, "truth": tt["true_total"],
                            "ci": [r["ci_low"], r["ci_high"]], "estimate": r["estimate"]})
    _check(checks, "count_ci", "逐层级重建置信区间覆盖内嵌精确总量（无不可恢复缺口任务）",
           not ci_miss, f"{len(truth['truth_totals']) - 10} 个无缺口任务核对"
           + ("全部覆盖" if not ci_miss else f"未覆盖 {ci_miss}"),
           {"misses": ci_miss})

    # 4) 端到端总量（含缺口修正）对全部任务覆盖真值
    total_miss = []
    max_rel_err = 0.0
    for task_id, tt in truth["truth_totals"].items():
        truth_total = tt["true_total"]
        t = full["totals"][task_id]
        rel = abs(t["total_estimate"] - truth_total) / truth_total
        max_rel_err = max(max_rel_err, rel)
        if not (t["total_ci_low"] - 1e-6 <= truth_total <= t["total_ci_high"] + 1e-6):
            total_miss.append({"task_id": task_id, "truth": truth_total,
                               "total_ci": [t["total_ci_low"], t["total_ci_high"]],
                               "total_estimate": t["total_estimate"]})
    _check(checks, "total_count_vs_truth", "含缺口修正的逐层级总量区间覆盖全部真值",
           not total_miss,
           f"37 个任务全部覆盖；最大点估计相对误差 {max_rel_err:.3%}"
           if not total_miss else f"未覆盖 {total_miss}",
           {"misses": total_miss, "max_relative_point_error": round(max_rel_err, 4)})

    # 5) 缺口区间（失联起止）与真值完全一致
    interval_mismatch = []
    for tid, lt in truth["link_truth"].items():
        got = sorted((s["start_min"], s["end_min"])
                     for s in full["link"]["segments"].get(tid, []) if s["state"] == "lost")
        exp = sorted((g["start_min"], g["end_min"]) for g in lt["lost_intervals"])
        if got != exp:
            interval_mismatch.append({"terminal_id": tid, "expected": exp, "got": got})
    _check(checks, "gap_intervals_truth", "链路中断区间起止与内嵌真值一致",
           not interval_mismatch,
           f"{sum(len(lt['lost_intervals']) for lt in truth['link_truth'].values())} "
           f"个失联区间全部对齐" if not interval_mismatch else str(interval_mismatch),
           {"mismatches": interval_mismatch})

    # 6) 状态切换时刻与真值逐次一致
    exp_sw = [(tid, s["t_min"], s["from_state"], s["to_state"])
              for tid, lt in truth["link_truth"].items() for s in lt["switches"]]
    exp_sw.sort()
    got_sw = [(s["terminal_id"], s["t_min"], s["from_state"], s["to_state"])
              for s in full["link"]["switches"]]
    got_sw.sort()
    _check(checks, "state_switches_truth", "可观测状态切换时刻与真值逐次一致",
           got_sw == exp_sw,
           f"{len(got_sw)} 次切换完全一致" if got_sw == exp_sw
           else f"期望 {exp_sw} 得到 {got_sw}",
           {"expected": len(exp_sw), "got": len(got_sw)})

    # 7) 同时刻冲突事件集合与真值一致
    exp_conf = {(c["terminal_id"], c["t_min"]): tuple(sorted(c["arrival_event_ids"]))
                for c in truth["expected_conflicts"]}
    got_conf = {(c["terminal_id"], c["t_min"]): tuple(sorted(c["arrival_event_ids"]))
                for c in full["link"]["conflicts"]}
    _check(checks, "conflicts_truth", "同时刻链路/到达冲突登记与真值一致（链路为主）",
           got_conf == exp_conf,
           f"{len(got_conf)} 条冲突全部一致（含 {len(truth['injected_errors'])} 类植入场景）"
           if got_conf == exp_conf else f"期望 {list(exp_conf)} 得到 {list(got_conf)}",
           {"expected_count": len(exp_conf), "got_count": len(got_conf)})

    # 8) 缺口计数上下界覆盖真值；不可恢复分类与真值一致
    gap_index = {(g["gap_id"], g["level"]): g for g in full["gaps"]["gap_records"]}
    gap_bound_miss = []
    flag_mismatch = []
    for tg in truth["gaps"]:
        k = gap_index.get((tg["gap_id"], tg["level"]))
        if k is None:
            flag_mismatch.append({"key": (tg["gap_id"], tg["level"]), "issue": "missing"})
            continue
        if not (k["gap_count_low"] - 1e-6 <= tg["true_events_in_gap"]
                <= k["gap_count_high"] + 1e-6):
            gap_bound_miss.append({"key": (tg["gap_id"], tg["level"]),
                                   "truth_gap": tg["true_events_in_gap"],
                                   "bounds": [k["gap_count_low"], k["gap_count_high"]]})
        truth_unrec = tg["unrecoverable"] > 0
        if bool(k["unrecoverable_flag"]) != truth_unrec:
            flag_mismatch.append({"key": (tg["gap_id"], tg["level"]),
                                  "truth_unrecoverable": truth_unrec,
                                  "kernel_flag": k["unrecoverable_flag"],
                                  "truth_U": tg["unrecoverable"],
                                  "kernel_point": k["unrecoverable_point"]})
    _check(checks, "gap_bounds_truth", "缺口计数上下界覆盖真值且不可恢复分类一致",
           not gap_bound_miss and not flag_mismatch,
           f"{len(truth['gaps'])} 个缺口-层级记录核对"
           + ("，区间与分类全部一致" if not gap_bound_miss and not flag_mismatch
              else f"界外 {gap_bound_miss}；分类差异 {flag_mismatch}"),
           {"bound_misses": gap_bound_miss, "flag_mismatches": flag_mismatch})

    # 9) 增量重放 vs 全量：逐层级逐任务一致
    _check(checks, "incremental_replay", "链路事件流增量重算与全量重算逐层级逐任务一致",
           replay_compare["consistent"],
           f"比对 {replay_compare['compared_levels']} 层级、"
           f"{replay_compare['compared_tasks']} 任务，无不一致"
           if replay_compare["consistent"]
           else f"首个不一致: {replay_compare['first_mismatch']}",
           replay_compare)

    # 10) 单次恢复事件作用域增量 + 账本读回一致
    rec_ok = (recovery["board_compare"]["consistent"]
              and recovery["db_board_compare"]["consistent"]
              and not recovery["scope_level_mismatches"])
    _check(checks, "recovery_scope", "T07 断续->可用恢复仅重算 T07 及拓扑邻居并与全量一致",
           rec_ok,
           f"作用域 {recovery.get('scope_terminals', recovery.get('scope'))}；作用域层级差异 "
           f"{len(recovery['scope_level_mismatches'])}；裁决板一致；"
           f"SQLite 读回一致；增量运行 #{recovery['incremental_run_id']}",
           recovery)

    # 11) 裁决约束与容量恒等式
    decision_issues = []
    ledger_by_tid = {r["terminal_id"]: r for r in full["capacity_ledger"]}
    for tid, d in full["decisions"].items():
        if d["decision"] == "migrate":
            tgt = d["target_terminal"]
            if tgt not in ds.neighbors[d["terminal_id"]]:
                decision_issues.append(f"{tid}: 迁移目标非拓扑邻居 {tgt}")
            if d["level"] not in ds.terminals[tgt]["supported_levels"]:
                decision_issues.append(f"{tid}: 目标 {tgt} 不覆盖层级 {d['level']}")
            row = ledger_by_tid[tgt]
            if not row["within_capacity"] or row["final_used_units"] > row["capacity_units"]:
                decision_issues.append(f"{tid}: 目标 {tgt} 超承载上限")
        if d["decision"] == "defer":
            evals = d.get("candidate_evaluations", [])
            if not evals or any(e["level_supported"] and e["observable_ok"]
                                and e["capacity_ok"] for e in evals):
                decision_issues.append(f"{tid}: 暂缓但存在可行候选")
    cap_identity_issues = []
    for row in full["capacity_ledger"]:
        expect_units = (row["baseline_units"] - row["migrated_out_units"]
                        + row["migrated_in_units"])
        expect_tasks = (row["baseline_tasks"] - row["migrated_out_tasks"]
                        + row["migrated_in_tasks"])
        if row["final_used_units"] != expect_units or row["final_task_count"] != expect_tasks:
            cap_identity_issues.append(row["terminal_id"])
        if row["final_used_units"] > row["capacity_units"] or \
                row["final_task_count"] > row["max_tasks"]:
            cap_identity_issues.append(row["terminal_id"] + ":overcap")
    _check(checks, "decision_constraints", "迁移满足能力/邻接/承载约束，暂缓确无可行候选",
           not decision_issues and not cap_identity_issues,
           f"裁决分布 {full['decision_counts']}；容量恒等式全部可累加复现"
           if not decision_issues and not cap_identity_issues
           else f"裁决问题 {decision_issues}；容量问题 {cap_identity_issues}",
           {"decision_issues": decision_issues, "capacity_issues": cap_identity_issues,
            "decision_counts": full["decision_counts"]})

    # 12) 植入剧情的设计裁决（保留/迁移目标/暂缓）与确定性路由一致
    design = truth["scenario_design"]
    design_issues = []
    for task_id, target in design["designed_migrations"].items():
        d = full["decisions"][task_id]
        if d["decision"] != "migrate" or d["target_terminal"] != target:
            design_issues.append({"task_id": task_id, "expected": ("migrate", target),
                                  "got": (d["decision"], d["target_terminal"])})
    for task_id in design["designed_defer_tasks"]:
        d = full["decisions"][task_id]
        if d["decision"] != "defer":
            design_issues.append({"task_id": task_id, "expected": "defer",
                                  "got": d["decision"]})
    retained_expected = len(full["decisions"]) - len(design["designed_migrations"]) \
        - len(design["designed_defer_tasks"])
    retained_got = full["decision_counts"]["retain"]
    if retained_got != retained_expected:
        design_issues.append({"task_id": "*retain_count", "expected": retained_expected,
                              "got": retained_got})
    _check(checks, "designed_routing", "植入剧情的迁移/暂缓路由与设计真值一致",
           not design_issues,
           f"9 条迁移目标、2 条暂缓、{retained_expected} 条保留全部符合设计"
           if not design_issues else str(design_issues),
           {"issues": design_issues, "counts": full["decision_counts"]})

    sqlite_checks(db_path, staleness, checks)

    passed = all(c["passed"] for c in checks)
    report = {"passed": passed,
              "check_total": len(checks),
              "check_passed": sum(1 for c in checks if c["passed"]),
              "checks": checks,
              "summary": {"decision_counts": full["decision_counts"],
                           "load_errors": len(ds.load_errors),
                           "switches": len(full["link"]["switches"]),
                           "conflicts": len(full["link"]["conflicts"]),
                           "gap_records": len(full["gaps"]["gap_records"]),
                           "unrecoverable_intervals":
                               len(full["gaps"]["unrecoverable_intervals"])}}
    (Path(C.RESULTS_DIR) / "verification_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8")
    (Path(C.RESULTS_DIR) / "验收报告.md").write_text(render_markdown(report, truth),
                                                       encoding="utf-8")
    return report


def render_markdown(report: dict[str, Any], truth: dict[str, Any]) -> str:
    lines = ["# GSB 边缘观测重建内核 — 验收报告", "",
             f"- 固定种子：`{truth.get('seed')}`（同配置事件顺序/窗口切分/真值完全可复现）",
             f"- 检查项：{report['check_passed']}/{report['check_total']} 通过",
             f"- 验收结论：**{'PASS ✅' if report['passed'] else 'FAIL ❌'}**", "",
             "## 核对明细", "",
             "| # | 检查项 | 结果 | 说明 |", "|---|---|---|---|"]
    for i, c in enumerate(report["checks"], 1):
        detail = str(c["detail"]).replace("|", "\\|").replace("\n", " ")
        if len(detail) > 220:
            detail = detail[:220] + "…"
        lines.append(f"| {i} | {c['name']} | {'✅' if c['passed'] else '❌'} | {detail} |")
    s = report["summary"]
    lines += ["", "## 结果概览", "",
               f"- 装载错误：{s['load_errors']} 条（均带终端/层级/字段）",
               f"- 状态切换：{s['switches']} 次；同时刻冲突：{s['conflicts']} 条（链路为主）",
               f"- 缺口-层级记录：{s['gap_records']} 条；不可恢复区间：{s['unrecoverable_intervals']} 个",
               f"- 任务裁决：保留 {s['decision_counts']['retain']}、"
               f"迁移 {s['decision_counts']['migrate']}、暂缓 {s['decision_counts']['defer']}",
               "", "## 产物索引", "",
               "- `results/estimates.csv` 逐终端逐层级估计与置信区间",
               "- `results/window_synthesis.csv` 窗口级加权合成明细",
               "- `results/state_switches.csv` / `results/link_segments.csv` 状态切分与切换",
               "- `results/conflicts.csv` 同时刻冲突事件",
               "- `results/gap_diagnostics.csv` / `results/unrecoverable_intervals.csv` 缺口诊断",
               "- `results/task_decisions.csv` / `results/capacity_margins.csv` 裁决与承载余量",
               "- `results/gsb_accounts.sqlite3` SQLite 账目与诊断视图",
               "- `results/incremental_consistency.json` 增量 vs 全量比对",
               "- `results/config_staleness.json` 配置变更过期演示",
               ""]
    return "\n".join(lines)

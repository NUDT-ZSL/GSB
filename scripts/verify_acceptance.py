#!/usr/bin/env python3
"""手工样本独立复算与端到端验收，仅使用 Python 标准库。"""
from __future__ import annotations

import json
import math
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from archive_failover.planning import build_analysis  # noqa: E402
from archive_failover.storage import get_run, list_runs, save_run  # noqa: E402
from archive_failover.validation import load_bundle  # noqa: E402

SCENARIO_PATH = ROOT / "data" / "scenarios" / "morning_peak.json"
CAPACITY_PATH = ROOT / "data" / "capacity" / "region_capacity.json"
POLICY_PATH = ROOT / "data" / "policy" / "decision_policy.json"
REPORT_PATH = ROOT / "artifacts" / "acceptance_report.json"

CHECKS: list[dict[str, object]] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    CHECKS.append({"name": name, "passed": bool(condition), "detail": detail})
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" :: {detail}" if detail and not condition else ""))


def close(actual: float, expected: float, abs_tol: float = 1e-8) -> bool:
    return math.isclose(float(actual), float(expected), rel_tol=1e-10, abs_tol=abs_tol)


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def main() -> int:
    scenario = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    capacity_doc = json.loads(CAPACITY_PATH.read_text(encoding="utf-8"))
    policy_doc = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    regions = {item["region_id"]: item for item in capacity_doc["regions"]}
    event = scenario["event"]
    monitoring = scenario["monitoring"]
    water = float(policy_doc["safe_load_ratio"])
    main_qps = float(event["inbound_query_qps"])

    # ---- 独立手工复算：容量折算、老化、整体切换 ----
    east_physical = float(regions["east"]["query_quota_qps"])
    east_scan_capacity = float(regions["east"]["scan_capacity_entries_per_second"])
    east_avg_scan = float(regions["east"]["avg_entries_scanned_per_query"])
    east_scan_quota = east_scan_capacity / east_avg_scan
    east_effective = min(east_physical, east_scan_quota)

    west_physical = float(regions["west"]["query_quota_qps"])
    west_scan_capacity = float(regions["west"]["scan_capacity_entries_per_second"])
    west_avg_scan = float(regions["west"]["avg_entries_scanned_per_query"])
    west_scan_quota = west_scan_capacity / west_avg_scan
    west_effective = min(west_physical, west_scan_quota)

    check("手工容量折算-东区有效配额", close(east_effective, 1050.0), east_effective)
    check("手工容量折算-西区有效配额", close(west_effective, 1260.0), west_effective)
    check(
        "手工条目守恒",
        sum(item["index_entries"] for item in capacity_doc["regions"])
        == capacity_doc["manifest"]["total_index_entries"]
        == 3_700_000,
    )

    west_samples = sorted(
        (item for item in monitoring["samples"] if item["region_id"] == "west"),
        key=lambda item: parse_iso(item["observed_at"]),
    )
    evaluation_at = parse_iso(event["evaluation_at"])
    latest_west = west_samples[-1]
    previous_west = west_samples[-2]
    elapsed_seconds = (evaluation_at - parse_iso(latest_west["observed_at"])).total_seconds()
    aging_intervals = elapsed_seconds / float(monitoring["sample_interval_seconds"])
    manual_west_current = max(
        0.0,
        float(latest_west["qps"])
        + (float(latest_west["qps"]) - float(previous_west["qps"])) * aging_intervals,
    )
    east_current = float(
        next(
            item["qps"]
            for item in monitoring["samples"]
            if item["region_id"] == "east"
            and item["observed_at"] == event["evaluation_at"]
        )
    )
    check("手工西区老化修正 QPS", close(manual_west_current, 1000.0), manual_west_current)
    check("手工东区当前采样 QPS", close(east_current, 820.0), east_current)

    manual_base_east_post = east_current + main_qps
    manual_base_west_post = manual_west_current
    manual_base_east_ratio = manual_base_east_post / east_effective
    manual_base_west_ratio = manual_base_west_post / west_effective
    manual_base_east_gap = max(0.0, manual_base_east_post - water * east_effective)
    manual_base_west_gap = max(0.0, manual_base_west_post - water * west_effective)
    check("手工整体切换-东区负载率", close(manual_base_east_ratio, 2.02 / 1.05), manual_base_east_ratio)
    check("手工整体切换-东区缺口", close(manual_base_east_gap, 1180.0), manual_base_east_gap)
    check("手工整体切换-西区负载率", close(manual_base_west_ratio, 1000 / 1260), manual_base_west_ratio)
    check("手工整体切换-西区缺口", close(manual_base_west_gap, 0.0), manual_base_west_gap)

    # ---- 独立手工复算：只读、限流、组合参数 ----
    read_only_cap = max(
        float(category["read_only_scan_entries"]) for category in event["request_categories"]
    )
    check("手工只读扫描上限", read_only_cap == 260.0, read_only_cap)
    ro_east_effective = min(east_physical, east_scan_capacity / read_only_cap)
    ro_west_effective = min(west_physical, west_scan_capacity / read_only_cap)
    check("手工只读东区有效配额", close(ro_east_effective, 2400.0), ro_east_effective)
    check("手工只读西区有效配额", close(ro_west_effective, 1750.0), ro_west_effective)
    check(
        "手工只读东区缺口",
        close(max(0.0, manual_base_east_post - water * ro_east_effective), 100.0),
    )
    check(
        "手工只读西区缺口",
        close(max(0.0, manual_base_west_post - water * ro_west_effective), 0.0),
    )

    normal_east_headroom = max(0.0, water * east_effective - east_current)
    normal_west_headroom = max(0.0, water * west_effective - manual_west_current)
    check("手工常规东区水头", close(normal_east_headroom, 20.0), normal_east_headroom)
    check("手工常规西区水头", close(normal_west_headroom, 8.0), normal_west_headroom)
    manual_rate_east = min(main_qps, normal_east_headroom)
    manual_rate_west = main_qps - manual_rate_east
    check("手工限流方案东区迁入", close(manual_rate_east, 20.0), manual_rate_east)
    check("手工限流方案西区溢出", close(manual_rate_west, 1180.0), manual_rate_west)
    check(
        "手工限流方案西区缺口",
        close(
            max(0.0, manual_west_current + manual_rate_west - water * west_effective),
            1172.0,
        ),
    )
    check("手工限流比例", close(manual_rate_east / main_qps, 1 / 60))
    check("手工溢出比例", close(manual_rate_west / main_qps, 59 / 60))
    check(
        "手工限流类别拆分",
        close(900 * manual_rate_east / main_qps, 15.0)
        and close(300 * manual_rate_east / main_qps, 5.0)
        and close(900 * manual_rate_west / main_qps, 885.0)
        and close(300 * manual_rate_west / main_qps, 295.0),
    )

    ro_east_headroom = max(0.0, water * ro_east_effective - east_current)
    ro_west_headroom = max(0.0, water * ro_west_effective - manual_west_current)
    total_ro_headroom = ro_east_headroom + ro_west_headroom
    manual_combined_east = main_qps * ro_east_headroom / total_ro_headroom
    manual_combined_west = main_qps - manual_combined_east
    check("手工组合东区限流迁入", close(manual_combined_east, 880.0), manual_combined_east)
    check("手工组合西区溢出", close(manual_combined_west, 320.0), manual_combined_west)
    check(
        "手工组合东区最终负载率",
        close((east_current + manual_combined_east) / ro_east_effective, 1700 / 2400),
    )
    check(
        "手工组合西区最终负载率",
        close((manual_west_current + manual_combined_west) / ro_west_effective, 1320 / 1750),
    )
    check("手工组合东区缺口", close(max(0, east_current + manual_combined_east - water * ro_east_effective), 0.0))
    check("手工组合西区缺口", close(max(0, manual_west_current + manual_combined_west - water * ro_west_effective), 0.0))
    check(
        "手工组合类别账目",
        close(900 * manual_combined_east / main_qps, 660.0)
        and close(300 * manual_combined_east / main_qps, 220.0)
        and close(900 * manual_combined_west / main_qps, 240.0)
        and close(300 * manual_combined_west / main_qps, 80.0),
    )

    # ---- 与引擎结果比对 ----
    bundle = load_bundle(SCENARIO_PATH)
    result = build_analysis(bundle)
    check("引擎状态为 ok", result["status"] == "ok", result.get("rejection_reasons"))
    check(
        "引擎推荐唯一组合方案",
        result["recommendation"]["selected_plan_code"] == "combined_readonly_rate_limit",
        result["recommendation"]["selected_plan_code"],
    )
    engine_base_east = result["baseline"]["regions"]["east"]
    engine_base_west = result["baseline"]["regions"]["west"]
    check("引擎东区整体负载率复算一致", close(engine_base_east["load_ratio"], manual_base_east_ratio))
    check("引擎东区整体缺口复算一致", close(engine_base_east["safe_gap_qps"], manual_base_east_gap))
    check("引擎西区整体负载率复算一致", close(engine_base_west["load_ratio"], manual_base_west_ratio))
    check("引擎西区整体缺口复算一致", close(engine_base_west["safe_gap_qps"], manual_base_west_gap))

    combined = result["plans"]["combined_readonly_rate_limit"]
    check("引擎组合东区参数一致", close(combined["parameters"]["east_migrated_rate_limit_qps"], 880.0))
    check("引擎组合西区参数一致", close(combined["parameters"]["overflow_routed_qps"], 320.0))
    check("引擎组合东区负载一致", close(combined["regions"]["east"]["load_ratio"], 1700 / 2400))
    check("引擎组合西区负载一致", close(combined["regions"]["west"]["load_ratio"], 1320 / 1750))
    check("引擎组合总缺口为零", close(combined["totals"]["residual_gap_qps"], 0.0))

    checklist = result["checklist"]
    migration_sum = sum(step["migrated_qps"] for step in checklist["steps"] if step["kind"] == "migration")
    check("分步迁移量之和等于主区 QPS", close(migration_sum, main_qps), migration_sum)
    check("分步账目守恒判定通过", checklist["conservation"]["passed"] is True)
    last_step = checklist["steps"][-1]
    check(
        "最后一步东区账目与一次性结果一致",
        close(last_step["after_regions"]["east"]["qps"], combined["regions"]["east"]["post_qps"])
        and close(last_step["after_regions"]["east"]["load_ratio"], combined["regions"]["east"]["load_ratio"]),
    )
    check(
        "最后一步西区账目与一次性结果一致",
        close(last_step["after_regions"]["west"]["qps"], combined["regions"]["west"]["post_qps"])
        and close(last_step["after_regions"]["west"]["load_ratio"], combined["regions"]["west"]["load_ratio"]),
    )

    # ---- 阈值来自配置且改变结论 ----
    temp_dir = Path(tempfile.mkdtemp(prefix="archive_acceptance_"))
    policy_090 = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy_090["safe_load_ratio"] = 0.90
    policy_090_path = temp_dir / "decision_policy_090.json"
    policy_090_path.write_text(json.dumps(policy_090, ensure_ascii=False, indent=2), encoding="utf-8")
    bundle_090 = load_bundle(SCENARIO_PATH, policy_path=policy_090_path)
    result_090_config = build_analysis(bundle_090)
    check(
        "配置阈值改为 0.90 后推荐翻为只读",
        result_090_config["recommendation"]["selected_plan_code"] == "read_only",
        result_090_config["recommendation"]["selected_plan_code"],
    )

    result_075 = build_analysis(bundle, 0.75)
    west_075 = result_075["baseline"]["regions"]["west"]
    check("临时水位 0.75 使西区整体结论翻转", west_075["over_safe"] is True and close(west_075["safe_gap_qps"], 55.0))
    check("临时水位 0.75 仍推荐组合", result_075["recommendation"]["selected_plan_code"] == "combined_readonly_rate_limit")

    # ---- 无效事件拒绝且不进入核算 ----
    invalid_cases = {
        "invalid_missing_fields.json": "缺少必填事件字段",
        "invalid_unknown_region.json": "不在副本清单中",
        "invalid_qps_over_peak.json": "超过其历史峰值",
        "invalid_time_monotonic.json": "时刻不单调",
    }
    reject_db = temp_dir / "rejected.db"
    for filename, expected_reason in invalid_cases.items():
        invalid_path = ROOT / "data" / "scenarios" / filename
        invalid_bundle = load_bundle(invalid_path)
        invalid_result = build_analysis(invalid_bundle)
        reasons = "\n".join(invalid_result.get("rejection_reasons", []))
        check(
            f"无效事件拒绝-{filename}",
            invalid_result["status"] == "rejected" and expected_reason in reasons and not invalid_result.get("plans"),
            reasons,
        )
        save_run(reject_db, invalid_result, session_id="acceptance")
    raw_conn = sqlite3.connect(str(reject_db))
    rejected_count = raw_conn.execute("SELECT COUNT(*) FROM runs WHERE event_valid = 0").fetchone()[0]
    raw_conn.close()
    check("四类无效事件均写入 SQLite 且无方案记录", rejected_count == 4, rejected_count)

    # ---- SQLite 追加、重复识别、不一致保留 ----
    main_db = temp_dir / "main_runs.db"
    saved_first = save_run(main_db, result, session_id="acceptance")
    saved_second = save_run(main_db, result, session_id="acceptance")
    saved_water = save_run(main_db, result_090_config, session_id="acceptance")
    check("首次运行标记 first_record", saved_first["comparison"]["status"] == "first_record")
    check("重复同结论标记 same_conclusion", saved_second["comparison"]["status"] == "same_conclusion")
    check("阈值变化标记 changed_conclusion", saved_water["comparison"]["status"] == "changed_conclusion")

    history_rows = list_runs(main_db, limit=10)
    check("SQLite 保留三条运行记录不覆盖", len(history_rows) == 3, len(history_rows))
    second_run = get_run(main_db, saved_second["run_id"])
    water_run = get_run(main_db, saved_water["run_id"])
    first_run = get_run(main_db, saved_first["run_id"])
    check("历史运行含四个方案中间值", second_run is not None and len(second_run["plans"]) == 4)
    check("历史运行含组合方案八步核对表", second_run is not None and len(second_run["checklist_steps"]) == 8)
    check("0.90 历史运行推荐只读且含六步表", water_run is not None and water_run["recommendation_code"] == "read_only" and len(water_run["checklist_steps"]) == 6)
    check("旧组合记录仍可按 run_id 回溯", first_run is not None and first_run["recommendation_code"] == "combined_readonly_rate_limit")

    raw_conn = sqlite3.connect(str(main_db))
    plan_count = raw_conn.execute("SELECT COUNT(*) FROM plan_records").fetchone()[0]
    step_count = raw_conn.execute("SELECT COUNT(*) FROM checklist_steps").fetchone()[0]
    run_count = raw_conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    raw_conn.close()
    check("SQLite 方案记录数=12", plan_count == 12, plan_count)
    check("SQLite 核对步骤数=22", step_count == 22, step_count)
    check("SQLite 运行记录数=3", run_count == 3, run_count)

    # ---- CLI 非交互与交互子进程 ----
    cli_db = temp_dir / "cli_noninteractive.db"
    cli_run = subprocess.run(
        [sys.executable, str(ROOT / "run_demo.py"), "--scenario", str(SCENARIO_PATH), "--db", str(cli_db), "--non-interactive"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        timeout=60,
    )
    check("CLI 非交互退出码为 0", cli_run.returncode == 0, cli_run.stderr[-1000:])
    for expected_text in ("推荐：组合方案", "东区限流 880.00 QPS", "溢出西区 320.00 QPS", "全部守恒通过", "SQLite 已追加运行记录"):
        check(f"CLI 输出包含 {expected_text}", expected_text in cli_run.stdout, cli_run.stdout[-500:])

    interactive_db = temp_dir / "cli_interactive.db"
    interactive_run = subprocess.run(
        [sys.executable, str(ROOT / "run_demo.py"), "--scenario", str(SCENARIO_PATH), "--db", str(interactive_db)],
        cwd=str(ROOT),
        input="1\n5\n",
        text=True,
        capture_output=True,
        timeout=60,
    )
    check("CLI 交互退出码为 0", interactive_run.returncode == 0, interactive_run.stderr[-1000:])
    for expected_text in ("采纳当前推荐", "已采纳 combined_readonly_rate_limit", "分步切换核对表", "演示结束"):
        check(f"CLI 交互输出包含 {expected_text}", expected_text in interactive_run.stdout, interactive_run.stdout[-500:])

    history_cli = subprocess.run(
        [sys.executable, str(ROOT / "run_demo.py"), "--history", "--db", str(interactive_db), "--limit", "5"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        timeout=30,
    )
    check("CLI history 可查询运行", history_cli.returncode == 0 and "RUN-" in history_cli.stdout, history_cli.stderr[-500:])

    failed = [item for item in CHECKS if not item["passed"]]
    report = {
        "status": "passed" if not failed else "failed",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "checks_total": len(CHECKS),
        "checks_passed": len(CHECKS) - len(failed),
        "checks_failed": len(failed),
        "manual_expected": {
            "east_effective_quota": east_effective,
            "west_effective_quota": west_effective,
            "west_aged_current_qps": manual_west_current,
            "baseline_east_post_qps": manual_base_east_post,
            "baseline_east_gap_qps": manual_base_east_gap,
            "baseline_west_ratio": manual_base_west_ratio,
            "read_only_scan_cap": read_only_cap,
            "rate_east_limit_qps": manual_rate_east,
            "rate_west_overflow_qps": manual_rate_west,
            "combined_east_limit_qps": manual_combined_east,
            "combined_west_overflow_qps": manual_combined_west,
            "combined_east_load_ratio": (east_current + manual_combined_east) / ro_east_effective,
            "combined_west_load_ratio": (manual_west_current + manual_combined_west) / ro_west_effective,
        },
        "runtime_databases": {
            "main_runs": str(main_db),
            "rejected_runs": str(reject_db),
            "cli_noninteractive": str(cli_db),
            "cli_interactive": str(interactive_db),
        },
        "checks": CHECKS,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 80)
    print(f"验收结果：{report['status']}；{report['checks_passed']}/{report['checks_total']} 项通过")
    print(f"报告已写入：{REPORT_PATH}")
    if failed:
        print("失败项：")
        for item in failed:
            print(f"  - {item['name']}: {item['detail']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

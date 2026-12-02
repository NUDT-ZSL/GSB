#!/usr/bin/env python3
"""任务验收脚本：核对生成器内嵌期望值、乱序一致性、冲突清单与 SQLite。"""

from __future__ import annotations

import contextlib
import io
import json
import random
import sqlite3
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.cli import main as cli_main
from canopy_kernel.comparison import compare_order_runs, first_field_difference
from canopy_kernel.generator import DEFAULT_SEED, generate_samples
from canopy_kernel.kernel import ReconciliationEngine
from canopy_kernel.parser import load_baseline, load_log_entries


def run_order(baseline, entries, order: str, seed: int = DEFAULT_SEED):
    ordered = list(entries)
    if order == "reverse":
        ordered.reverse()
    elif order == "shuffle":
        random.Random(seed).shuffle(ordered)
    return ReconciliationEngine(baseline).replay(ordered)


def main() -> int:
    failures: list[str] = []
    sample_paths = generate_samples(PROJECT_ROOT / "samples", seed=DEFAULT_SEED)
    expected = json.loads(sample_paths["expected"].read_text(encoding="utf-8"))
    baseline = load_baseline(sample_paths["baseline"])
    entries = load_log_entries(sample_paths["log"])

    result = ReconciliationEngine(baseline).replay(list(entries))
    expected_records = {
        (item["plot_id"], item["species_id"]): item
        for item in expected["expected_merged_records"]
    }

    field_checks = 0
    for record in result["merged_records"]:
        expected_record = expected_records[(record["plot_id"], record["species_id"])]
        if record["status"] != expected_record["status"]:
            failures.append(
                f"{record['object_key']} 状态不一致: {record['status']} != {expected_record['status']}"
            )
        if record["conflict_fields"] != expected_record["conflict_fields"]:
            failures.append(
                f"{record['object_key']} 冲突字段不一致: {record['conflict_fields']} != {expected_record['conflict_fields']}"
            )
        for field_name, expected_value in expected_record["values"].items():
            field_checks += 1
            actual_value = record["values"].get(field_name)
            if actual_value != expected_value:
                failures.append(
                    f"字段核对失败 {record['object_key']}.{field_name}: "
                    f"actual={actual_value!r}, expected={expected_value!r}"
                )

    decision_by_id = {item["entry_id"]: item for item in result["replay_decisions"]}
    for expected_decision in expected["expected_replay_relations"]:
        actual = decision_by_id[expected_decision["entry_id"]]
        if actual["relation"] != expected_decision["relation"]:
            failures.append(
                f"偏序判定失败 {expected_decision['entry_id']}: "
                f"{actual['relation']} != {expected_decision['relation']}"
            )
        if not isinstance(actual["candidate_version_vector"], dict):
            failures.append(f"{expected_decision['entry_id']} 缺少候选版本向量")

    expected_conflicts = {
        (item["plot_id"], item["species_id"], item["field_name"]): item
        for item in expected["expected_field_conflicts"]
    }
    if len(result["field_conflicts"]) != len(expected_conflicts):
        failures.append(
            f"冲突数量不一致: actual={len(result['field_conflicts'])} expected={len(expected_conflicts)}"
        )
    for conflict in result["field_conflicts"]:
        key = (conflict["plot_id"], conflict["species_id"], conflict["field_name"])
        expected_conflict = expected_conflicts.get(key)
        if expected_conflict is None:
            failures.append(f"出现未预期冲突: {key}")
            continue
        if conflict["conflict_relation"] != "concurrent":
            failures.append(f"{key} 冲突关系不是 concurrent: {conflict['conflict_relation']}")
        actual_pairs = {
            (candidate["site_id"], candidate["entry_id"], candidate["value"])
            for candidate in conflict["candidates"]
        }
        expected_pairs = {
            (candidate["site_id"], candidate["entry_id"], candidate["value"])
            for candidate in expected_conflict["candidates"]
        }
        if actual_pairs != expected_pairs:
            failures.append(f"{key} 双方候选不一致: {actual_pairs} != {expected_pairs}")

    manual_keys = [
        (item["plot_id"], item["species_id"], item["field_name"])
        for item in result["manual_confirmations"]
    ]
    if manual_keys != sorted(manual_keys):
        failures.append(f"人工清单未按样地/物种/字段排序: {manual_keys}")
    if set(manual_keys) != set(expected_conflicts):
        failures.append(f"人工清单与冲突清单不一致: {manual_keys} vs {list(expected_conflicts)}")

    runs = {
        order: run_order(baseline, entries, order)
        for order in ("input", "reverse", "shuffle")
    }
    order_report = compare_order_runs(runs)
    if not order_report["identical"]:
        failures.append(f"三序重放结果不一致: {json.dumps(order_report, ensure_ascii=False)}")
    for order in ("reverse", "shuffle"):
        difference = first_field_difference(runs["input"], runs[order])
        if difference is not None:
            failures.append(f"{order} 首个差异字段: {json.dumps(difference, ensure_ascii=False)}")

    acceptance_output = PROJECT_ROOT / "output" / "acceptance"
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        cli_code = cli_main(
            [
                "reconcile",
                "--baseline",
                str(sample_paths["baseline"]),
                "--logs",
                str(sample_paths["log"]),
                "--output-dir",
                str(acceptance_output),
                "--order",
                "input",
            ]
        )
    if cli_code != 0:
        failures.append(f"CLI 验收运行失败，退出码={cli_code}")
    else:
        db_path = acceptance_output / "canopy_reconciliation.db"
        if not db_path.exists():
            failures.append("SQLite 数据库未生成")
        else:
            conn = sqlite3.connect(db_path)
            try:
                expected_tables = {
                    "merged_records": 5,
                    "merged_fields": 15,
                    "value_sources": 13,
                    "field_conflicts": 2,
                    "conflict_candidates": 4,
                    "manual_confirmations": 2,
                    "replay_decisions": 12,
                    "duplicate_deliveries": 2,
                }
                for table, expected_count in expected_tables.items():
                    actual_count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    if actual_count != expected_count:
                        failures.append(f"SQLite 表 {table} 行数 {actual_count} != {expected_count}")
            finally:
                conn.close()

    with tempfile.TemporaryDirectory() as temp_dir:
        reproducible_paths = generate_samples(Path(temp_dir) / "samples", seed=DEFAULT_SEED)
        for name in ("baseline", "log", "expected", "manifest"):
            if sample_paths[name].read_bytes() != reproducible_paths[name].read_bytes():
                failures.append(f"生成器重复运行字节不一致: {name}")

    report = {
        "ok": not failures,
        "field_checks": field_checks,
        "orders_checked": ["input", "reverse", "shuffle"],
        "order_report": order_report,
        "counts": result["counts"],
        "manual_confirmation_keys": manual_keys,
        "failures": failures,
    }
    report_path = acceptance_output / "acceptance_report.json" if cli_code == 0 else PROJECT_ROOT / "acceptance_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if failures:
        print("ACCEPTANCE FAILED", file=sys.stderr)
        return 1
    print(f"ACCEPTANCE PASSED: {field_checks} field checks; report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

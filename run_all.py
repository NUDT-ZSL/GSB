#!/usr/bin/env python3
"""一键运行全部生成、五方案等价核验、深度注入、边界、性能与可复现检查。

用法：``python3 run_all.py``

产物：``data/`` 下字节流/清单/逐键账目/丢弃与错误记录，
``reports/`` 下各套件 JSON 报告、验收结论与 Markdown 报告。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from hydrologic import config
from hydrologic.acceptance import (
    evaluate_acceptance,
    write_acceptance,
    write_analyst_trace,
    write_verification_markdown,
)
from hydrologic.ledger import drop_record_rows, error_record_rows, write_jsonl
from hydrologic.pipeline import run_boundary_suite, run_correctness, run_depth_suite
from hydrologic.repro import run_repro_check


def main() -> int:
    config.ensure_dirs()
    started = time.perf_counter()

    print("[1/7] 生成主观测字节流并运行五方案等价矩阵 ...")
    correctness = run_correctness()
    corr_report = correctness["report"]
    print(f"      master {corr_report['stream_bytes']} bytes / "
          f"{corr_report['top_object_count']} tops / "
          f"schemes all_zero_diff={corr_report['all_schemes_zero_diff']}")

    print("[2/7] 超限深度注入样本 ...")
    depth = run_depth_suite()
    depth_report = depth["report"]
    print(f"      depth suite all_pass={depth_report['all_pass']}")

    print("[3/7] 五类边界输入 ...")
    boundary = run_boundary_suite()
    boundary_report = boundary["report"]
    print(f"      boundary all_pass={boundary_report['all_pass']}")

    print("[4/7] 100MiB 逐字节性能基准（子进程，含延迟直方图与 RSS）...")
    perf_proc = subprocess.run(
        [sys.executable, str(ROOT / "run_perf.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=900,
    )
    if perf_proc.stdout:
        print(perf_proc.stdout.strip())
    if perf_proc.returncode != 0:
        print(perf_proc.stderr.strip()[-2000:], file=sys.stderr)
    perf_report = None
    if config.PERF_REPORT_PATH.exists():
        perf_report = json.loads(config.PERF_REPORT_PATH.read_text(encoding="utf-8"))
    perf_ok = bool(perf_report and perf_report.get("all_pass")) and perf_proc.returncode == 0
    print(f"      perf pass={perf_ok}")

    print("[5/7] 固定种子跨目录逐字节复现检查 ...")
    repro_report = run_repro_check()
    print(f"      repro pass={repro_report['pass']} (files={repro_report['files_compared']})")

    print("[6/7] 汇总统一丢弃/错误台账与分析员回溯 ...")
    unified_error_rows = list(
        error_record_rows(correctness["reference"], batch="master", scheme=config.WHOLE_REFERENCE)
    )
    unified_error_rows.extend(
        error_record_rows(depth["reference"], batch="depth_injection", scheme=config.WHOLE_REFERENCE)
    )
    for case_id, result in boundary["references"].items():
        unified_error_rows.extend(
            error_record_rows(result, batch=f"boundary:{case_id}", scheme=config.WHOLE_REFERENCE)
        )
    write_jsonl(config.ERROR_RECORDS_PATH, unified_error_rows)

    unified_drop_rows = list(
        drop_record_rows(correctness["reference"], batch="master", scheme=config.WHOLE_REFERENCE)
    )
    for case_id, result in boundary["references"].items():
        unified_drop_rows.extend(
            drop_record_rows(result, batch=f"boundary:{case_id}", scheme=config.WHOLE_REFERENCE)
        )
    write_jsonl(config.DROP_RECORDS_PATH, unified_drop_rows)

    write_analyst_trace()

    print("[7/7] 验收判定与 Markdown 报告 ...")
    evaluation = evaluate_acceptance(
        corr_report, depth_report, boundary_report, perf_report, repro_report
    )
    write_acceptance(evaluation)
    write_verification_markdown(
        evaluation, corr_report, depth_report, boundary_report, perf_report, repro_report
    )

    elapsed = time.perf_counter() - started
    print("\n=== 验收项 ===")
    for key, meta in evaluation["criteria"].items():
        print(f"  [{'PASS' if meta['pass'] else 'FAIL'}] {key}")
    print(f"\n总体: {'ALL PASS' if evaluation['overall_pass'] else 'HAS FAILURES'}  "
          f"总耗时 {elapsed:.1f}s")
    print(f"报告: {config.VERIFICATION_MD_PATH.relative_to(ROOT)}")
    print(f"结论 JSON: {config.ACCEPTANCE_REPORT_PATH.relative_to(ROOT)}")
    return 0 if evaluation["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""海岸巡测缓存内核一键入口。

步骤：
  1. 固定种子生成确定性数据集到 data/（同种子逐字节一致）；
  2. 运行解析/键构造/LRU+TTL/版本失效/逐请求比对/SQLite 落库全链路到 output/；
  3. 以独立进程做 SQLite 重启恢复（匹配事件序列）与快照替换不匹配丢弃演示；
  4. 从 request_log.jsonl 独立复算三项指标并与运行时累加值逐项比对；
  5. 回写 run_summary.json。

用法: python3 run.py [--seed 20261203] [--data-dir DIR] [--output-dir DIR] [--no-generate]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from coast_cache.generator import generate_dataset  # noqa: E402
from coast_cache.metrics import run_recompute_check  # noqa: E402
from coast_cache.pipeline import run_pipeline  # noqa: E402
from coast_cache.spec import write_json  # noqa: E402

DEFAULT_SEED = 20261203


def _run_subprocess(command: list[str]) -> None:
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.returncode != 0:
        print(result.stderr.strip(), file=sys.stderr)
        raise SystemExit(f"子进程失败: {' '.join(command)} (exit={result.returncode})")


def main() -> int:
    parser = argparse.ArgumentParser(description="海岸巡测缓存内核全链路运行")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--root", default=ROOT, help="项目根目录（默认脚本所在目录）")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--no-generate", action="store_true",
                        help="跳过生成器，复用已有 data/ 数据集")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    data_dir = os.path.abspath(args.data_dir or os.path.join(root, "data"))
    output_dir = os.path.abspath(args.output_dir or os.path.join(root, "output"))
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    print("== 1/4 确定性样本生成 ==")
    if args.no_generate:
        print(f"跳过生成，复用 {data_dir}")
    else:
        summary = generate_dataset(data_dir, args.seed)
        print(
            f"区域 {summary['region_count']} / 终端 {summary['terminal_count']} / "
            f"版本事件 {summary['version_event_count']} / 请求 {summary['request_count']} / "
            f"键事件指纹 {summary['event_sequence_hash'][:22]}..."
        )

    print("== 2/4 缓存内核流水线 ==")
    run_summary = run_pipeline(data_dir, output_dir, seed=args.seed)
    counts = run_summary["run_counts"]
    metrics = run_summary["metrics"]
    print(
        f"请求 {counts['request_rows']} | 键 {counts['distinct_keys']} | "
        f"容量驱逐 {counts['capacity_evictions']} | TTL驱逐 {counts['ttl_evictions']} | "
        f"版本失效 {counts['invalidation_records']} | 差异 {counts['divergence_records']} | "
        f"驻留 {counts['final_resident_entries']}"
    )
    print(
        f"命中率 {metrics['hit_rate']:.4f} | 驱逐率 {metrics['eviction_rate']:.4f} | "
        f"重推理比例 {metrics['reinfer_ratio']:.4f} | 旧版本残留 {run_summary['residual_old_version_entries_at_end']}"
    )
    print(f"运维判定: {run_summary['diagnostic_decision']['clear_scope']} - "
          f"{run_summary['diagnostic_decision']['ops_decision']}")

    print("== 3/4 SQLite 重启恢复与快照替换演示（独立进程） ==")
    db_path = os.path.join(output_dir, "cache_state.db")
    events_path = os.path.join(data_dir, "version_events.json")
    _run_subprocess([
        sys.executable, os.path.join(ROOT, "restart_restore.py"),
        "--scenario", "restore", "--db", db_path, "--events", events_path,
        "--out", os.path.join(output_dir, "restart_restore.json"),
    ])
    _run_subprocess([
        sys.executable, os.path.join(ROOT, "restart_restore.py"),
        "--scenario", "mismatch", "--db", db_path, "--events", events_path,
        "--copy", os.path.join(output_dir, "cache_state_foreign.db"),
        "--out", os.path.join(output_dir, "restore_mismatch_report.json"),
    ])

    print("== 4/4 请求日志独立复算三项指标 ==")
    check = run_recompute_check(output_dir)
    print(f"逐项相等: {check['all_metrics_equal']}（NumPy 交叉核算: "
          f"{check['numpy_crosscheck_rates_equal']}）")
    if not check["all_metrics_equal"]:
        for item in check["items"]:
            if not item["equal"]:
                print(f"  MISMATCH {item['metric']}: runtime={item['runtime']} "
                      f"recomputed={item['recomputed_from_request_log']}")
        raise SystemExit(2)

    run_summary_path = os.path.join(output_dir, "run_summary.json")
    with open(run_summary_path, "r", encoding="utf-8") as handle:
        persisted_summary = json.load(handle)
    persisted_summary["metrics_recompute_check"] = {
        "all_metrics_equal": check["all_metrics_equal"],
        "numpy_crosscheck_rates_equal": check["numpy_crosscheck_rates_equal"],
    }
    persisted_summary["reports"] = {
        "restart_restore": "restart_restore.json",
        "restore_mismatch": "restore_mismatch_report.json",
        "metrics_recomputed": "metrics_recomputed.json",
        "metrics_check": "metrics_check.json",
        "diagnostics_csv": "diagnostics_view.csv",
        "diagnostics_md": "diagnostics_view.md",
        "key_distribution_csv": "key_distribution.csv",
    }
    write_json(run_summary_path, persisted_summary)
    print(f"完成。全部产物位于 {output_dir}")
    print("下一步运行验收: python3 verify.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

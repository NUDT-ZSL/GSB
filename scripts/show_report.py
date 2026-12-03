#!/usr/bin/env python3
"""查看最近一次运行的配置对比表、推荐与归因摘要。

用法：python3 scripts/show_report.py [run_id]
"""

from __future__ import annotations
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "output" / "runs"


def latest_run() -> Path:
    index = json.loads((ROOT / "output" / "runs_index.json").read_text(encoding="utf-8"))
    runs = index.get("runs", [])
    if not runs:
        raise SystemExit("未找到任何运行记录，请先执行 python3 run.py")
    return RUNS / runs[-1]["run_id"]


def main() -> int:
    run_dir = RUNS / sys.argv[1] if len(sys.argv) > 1 else latest_run()
    print(f"运行目录: {run_dir}")
    table = run_dir / "sweep" / "comparison_table.csv"
    rows = list(csv.DictReader(table.open(encoding="utf-8")))
    print(f"\n{'combo':28s} {'maxerr':>8s} {'rankmae':>8s} {'top1mm':>6s} "
          f"{'overT':>5s} {'sat':>4s} {'calls':>5s} {'bytes':>10s} {'cost':>8s}")
    for r in rows:
        print(f"{r['combo_id']:28s} {float(r['max_abs_err']):8.4f} "
              f"{float(r['rank_position_mae']):8.4f} {r['top1_mismatches']:>6s} "
              f"{r['n_over_tol_elements']:>5s} {r['saturation_events']:>4s} "
              f"{r['gemm_calls']:>5s} {int(r['logical_bytes_total']):>10d} "
              f"{float(r['recommend_cost']):8.4f}")

    rec = json.loads((run_dir / "sweep" / "recommendation.json").read_text(encoding="utf-8"))
    print(f"\n推荐 winner: {rec['winner_id']}")
    print(rec["rationale"])

    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    print("\n关键计数:")
    for k, v in manifest["counts"].items():
        print(f"  {k}: {v}")

    stress = json.loads((run_dir / "analysis" / "saturation_diagnostic_summary.json")
                        .read_text(encoding="utf-8"))
    if stress.get("enabled"):
        print(f"\n饱和压力诊断: events={stress.get('saturation_events')} "
              f"max_trunc={stress.get('max_truncation_real', 0):.3f} "
              f"labels={stress.get('artifact_label_counts')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

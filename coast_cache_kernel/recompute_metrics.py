#!/usr/bin/env python3
"""从请求日志独立复算三项指标并与运行时累加值逐项比对。

用法: python3 recompute_metrics.py --output-dir output
产出: metrics_recomputed.json 与 metrics_check.json
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from coast_cache.metrics import run_recompute_check  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="从请求日志独立复算缓存指标")
    parser.add_argument("--output-dir", default=os.path.join(ROOT, "output"))
    args = parser.parse_args()
    check = run_recompute_check(args.output_dir)
    print(f"[recompute] all_metrics_equal={check['all_metrics_equal']} "
          f"numpy_crosscheck={check['numpy_crosscheck_rates_equal']}")
    for item in check["items"]:
        if not item["equal"]:
            print(f"  MISMATCH {item['metric']}: runtime={item['runtime']} "
                  f"recomputed={item['recomputed_from_request_log']}")
    return 0 if check["all_metrics_equal"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

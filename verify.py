#!/usr/bin/env python3
"""验收入口：以样本构造器内嵌真值核对当前 outputs/ 下的裁决结果。

等价于 ``python3 run_sampling.py verify``，退出码 0 表示全部验收检查通过。
仅使用标准库。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from edge_sampler.pipeline import verify_from_outputs


def main() -> int:
    acceptance = verify_from_outputs(None)
    print("=" * 72)
    print(f"[verify.py] passed={acceptance['passed']}")
    for check in acceptance["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"  [{mark}] {check['id']}: {check['name']}")
        if not check["passed"]:
            print(f"         detail={check.get('detail')}")
    summary = acceptance.get("summary", {})
    print(
        f"[verify.py] cells={summary.get('cells')} "
        f"truth_events={summary.get('truth_total_events')} "
        f"stream_events={summary.get('stream_total_events')} "
        f"retained={summary.get('retained_total_events')} "
        f"unreconstructable={summary.get('unreconstructable_items')}"
    )
    return 0 if acceptance["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

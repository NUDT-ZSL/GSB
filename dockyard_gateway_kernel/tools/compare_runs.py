#!/usr/bin/env python3
"""对比两次运行（通常是同一种子/事件数、不同池参数）的复用效率账目。

用法：
    python tools/compare_runs.py <run_dir_a> <run_dir_b>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

METRICS = [
    ("assignments", "池判定数"),
    ("reuse_decisions", "复用判定"),
    ("create_decisions", "新建判定"),
    ("reuse_rate", "复用率"),
    ("avg_reuse_per_connection", "每连接均复用"),
    ("connections_closed_idle_timeout", "空闲回收数"),
    ("cap_touch_count", "并发触顶入队"),
    ("max_queue_wait_ms", "最长等待(ms)"),
    ("peak_open_conns", "峰值连接"),
    ("peak_total_concurrency", "峰值并发"),
    ("transfer_wait_max_ms", "转投最长等待(ms)"),
    ("cert_rejections_attributed", "归属证书拒绝"),
]


def load(run_dir: Path) -> dict:
    return {a["backend_id"]: a for a in json.loads((run_dir / "backend_accounts.json").read_text("utf-8"))}


def fmt(value):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="对比两次裁决运行的后端账目")
    parser.add_argument("run_a", help="基线运行目录（调整前）")
    parser.add_argument("run_b", help="调整后运行目录")
    args = parser.parse_args(argv)

    dir_a = Path(args.run_a)
    dir_b = Path(args.run_b)
    accounts_a = load(dir_a)
    accounts_b = load(dir_b)
    summary_a = json.loads((dir_a / "summary.json").read_text("utf-8"))
    summary_b = json.loads((dir_b / "summary.json").read_text("utf-8"))

    print(f"对比 A(调整前): {dir_a}")
    print(f"  seed={summary_a['seed']} events={summary_a['event_count']} params={summary_a['pool_params']}")
    print(f"对比 B(调整后): {dir_b}")
    print(f"  seed={summary_b['seed']} events={summary_b['event_count']} params={summary_b['pool_params']}")
    same_input = (
        summary_a["seed"] == summary_b["seed"]
        and summary_a["event_count"] == summary_b["event_count"]
    )
    print(f"输入序列一致（同种子同事件数）: {same_input}")
    print()

    header = f"{'后端':<16}{'指标':<22}{'A':>12}{'B':>12}{'Δ(B-A)':>12}"
    print(header)
    print("-" * len(header.encode("gbk", errors="ignore")) if False else "-" * 72)
    for bid in accounts_a:
        if bid not in accounts_b:
            continue
        a, b = accounts_a[bid], accounts_b[bid]
        for key, label in METRICS:
            va, vb = a.get(key), b.get(key)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                delta = vb - va
                delta_text = f"{delta:+.3f}" if isinstance(delta, float) else f"{delta:+d}"
            else:
                delta_text = "-"
            print(f"{bid:<16}{label:<22}{fmt(va):>12}{fmt(vb):>12}{delta_text:>12}")
        print(f"  主导诊断 A→B：{a['diagnosis']['primary_diagnosis']} → {b['diagnosis']['primary_diagnosis']}")
        print("-" * 72)

    totals_a = summary_a["counts"]
    totals_b = summary_b["counts"]
    print("全局计数对比：")
    for key, label in [
        ("reuse_decisions", "总复用判定"),
        ("create_decisions", "总新建判定"),
        ("queue_enqueues", "总触顶入队"),
        ("connections_idle_reclaimed", "总空闲回收"),
        ("transfers_redirected", "转投成功"),
        ("transfers_unreachable", "转投不可达"),
    ]:
        print(f"  {label:<16} A={totals_a[key]:<6} B={totals_b[key]:<6} Δ={totals_b[key] - totals_a[key]:+d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

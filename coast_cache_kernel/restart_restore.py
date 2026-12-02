#!/usr/bin/env python3
"""进程重启恢复入口：
  python3 restart_restore.py --scenario restore \
      --db output/cache_state.db --events data/version_events.json \
      --out output/restart_restore.json
  python3 restart_restore.py --scenario mismatch \
      --db output/cache_state.db --events data/version_events.json \
      --copy output/cache_state_foreign.db --out output/restore_mismatch_report.json
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from coast_cache.restart import mismatch_scenario, restore_scenario  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite 持久化恢复与版本序列匹配演示")
    parser.add_argument("--scenario", choices=["restore", "mismatch"], required=True)
    parser.add_argument("--db", required=True, help="缓存状态库路径")
    parser.add_argument("--events", required=True, help="version_events.json 路径")
    parser.add_argument("--out", required=True, help="恢复报告输出路径")
    parser.add_argument("--copy", help="mismatch 场景下被替换快照的副本路径")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    if args.scenario == "restore":
        report = restore_scenario(args.db, args.events, args.out)
    else:
        if not args.copy:
            parser.error("--scenario mismatch 需要 --copy")
        report = mismatch_scenario(args.db, args.events, args.copy, args.out)

    print(f"[restart_restore] scenario={args.scenario} status={report['status']} -> {args.out}")
    return 0 if report["status"] in ("RESTORED", "DISCARDED_OLD_OWNERSHIP") else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""运行入口：
  python3 main.py run                        全量计算并保存基线快照
  python3 main.py adjust [--beta 0.35] [--window 9]
                         [--add-event S2:arrival:260:15:24:70]
                         基于最新快照增量重算并保存新版本
  python3 main.py compare                    主实现 vs 参考实现逐秒比对
  python3 main.py accept                     运行全部验收项（默认）
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

import acceptance
from railflow.incremental import incremental_compute
from railflow.model import STATIONS, TrainEvent
from railflow.pipeline import Config, compute_all
from railflow.snapshots import list_snapshots, load_snapshot, save_snapshot

SNAP_ROOT = Path("out/snapshots")


def _print_summary(res, version: str) -> None:
    late = res.late_entries()
    print(f"版本 {version}: 消息 {len(res.messages)} 条，超时 {len(late)} 条")
    for e in late:
        ev = e["evidence"]
        print(
            f"  {e['mid']} {e['station']} 释放={e['release']}s "
            f"时限={e['deadline']:.0f}s 完成={e['completion']:.1f}s "
            f"瓶颈={e['bottleneck_link']} 原因={e['cause']} "
            f"(瓶颈跳估计={ev['hop_est_mbps']:.2f}Mbps "
            f"cwnd={ev['cwnd_at_tc']:.1f} 阶段={ev['phase_at_tc']})"
        )


def cmd_run(args) -> int:
    res = compute_all(Config())
    version = save_snapshot(res, SNAP_ROOT, note="基线全量计算")
    _print_summary(res, version)
    return 0


def _parse_event(spec: str) -> TrainEvent:
    parts = spec.split(":")
    if len(parts) != 6:
        raise SystemExit("事件格式: 站场:arrival|departure:开始秒:持续秒:车辆数:清单行数")
    station, kind, start, dur, cars, rows = parts
    if station not in STATIONS:
        raise SystemExit(f"未知站场 {station}")
    return TrainEvent(f"EVX{abs(hash(spec)) % 1000:03d}", station, kind,
                      int(start), int(dur), int(cars), int(rows))


def cmd_adjust(args) -> int:
    versions = list_snapshots(SNAP_ROOT)
    if not versions:
        print("尚无快照，请先执行: python3 main.py run")
        return 1
    prev = load_snapshot(SNAP_ROOT, versions[-1])
    cfg = prev.config
    if args.beta is not None:
        cfg = replace(cfg, congestion=replace(cfg.congestion, beta=args.beta))
    if args.recovery_hold is not None:
        cfg = replace(cfg, congestion=replace(cfg.congestion, recovery_hold=args.recovery_hold))
    if args.timeout_thresh is not None:
        cfg = replace(cfg, congestion=replace(cfg.congestion, timeout_thresh=args.timeout_thresh))
    if args.window is not None:
        cfg = replace(cfg, est_window=args.window)
    if args.add_event:
        cfg = replace(cfg, events=tuple(cfg.resolved_events()) + tuple(
            _parse_event(s) for s in args.add_event))
    if cfg == prev.config:
        print("未指定任何参数调整或事件变化")
        return 1

    res, report = incremental_compute(prev, cfg)
    version = save_snapshot(res, SNAP_ROOT, note=args.note or "增量重算")
    print(f"基于 {versions[-1]} 增量重算 -> {version}")
    print(f"  受影响链路: {report['affected_links'] or '无'}")
    print(f"  受影响站场: {report['affected_stations'] or '无'}")
    print(f"  沿用站场:   {report['reused_stations'] or '无'}")
    n_msg = len(report["affected_messages"])
    print(f"  受影响消息: {n_msg} 条 "
          f"{report['affected_messages'][:8]}{'...' if n_msg > 8 else ''}")
    _print_summary(res, version)
    return 0


def cmd_compare(args) -> int:
    diffs = acceptance.check_reference_cross()
    if diffs:
        print(f"发现 {len(diffs)} 处差异（前 20 条）：")
        for d in diffs[:20]:
            print(" ", d)
        return 1
    print("主实现与参考实现在带宽骤降 / 丢包突发 / 多站场拥塞样本上逐秒一致")
    return 0


def cmd_accept(args) -> int:
    return acceptance.main()


def main() -> int:
    parser = argparse.ArgumentParser(description="铁路货运站场链路复算与拥塞窗口分析")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="全量计算并保存基线快照")
    p_adj = sub.add_parser("adjust", help="参数/事件变化后的增量重算")
    p_adj.add_argument("--beta", type=float)
    p_adj.add_argument("--recovery-hold", type=int)
    p_adj.add_argument("--timeout-thresh", type=int)
    p_adj.add_argument("--window", type=int, help="带宽估计滑动窗口长度")
    p_adj.add_argument("--add-event", action="append",
                       help="站场:arrival|departure:开始:持续:车辆数:清单行数")
    p_adj.add_argument("--note", default="")
    sub.add_parser("compare", help="主实现 vs 参考实现逐秒比对")
    sub.add_parser("accept", help="运行全部验收项")
    args = parser.parse_args()

    handlers = {
        "run": cmd_run,
        "adjust": cmd_adjust,
        "compare": cmd_compare,
        "accept": cmd_accept,
        None: cmd_accept,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())

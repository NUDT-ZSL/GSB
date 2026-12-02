#!/usr/bin/env python3
"""权威重演内核命令行入口。

用法：
    python3 replay_tool.py [selftest] [--seed N]      运行验收自检（默认）
    python3 replay_tool.py run [--seed N] [--batch 名] [--out 目录]
        生成样本 -> 分桶 -> 全程重演 -> 快照 -> 注入分歧定位 -> 局部重演 -> 持久化
    python3 replay_tool.py view --batch 名 [--rev 版本] [--frames A:B] [--out 目录]
        渲染已持久化轨迹的诊断视图，高亮分歧字段
    python3 replay_tool.py verify-load --batch 名 --rev 版本 [--frames A:B] [--out 目录]
        校验批次目录的版本号与帧区间元数据
"""
from __future__ import annotations

import argparse
import sys

from replay_core.acceptance import run_acceptance
from replay_core.divergence import compare_trajectories
from replay_core.engine import Engine
from replay_core.events import bucket_events
from replay_core.generator import generate_sample
from replay_core.partial import partial_replay
from replay_core.persistence import PersistenceError, load_batch, save_batch
from replay_core.snapshots import take_snapshots
from replay_core.view import render_divergence_summary, render_trajectory

DEFAULT_OUT = "replay_data"


def _parse_frames(text: str):
    lo, hi = text.split(":", 1)
    return int(lo), int(hi)


def cmd_selftest(args) -> int:
    ok, results = run_acceptance(seed=args.seed)
    print("验收自检（种子=%d）" % args.seed)
    for name, passed, detail in results:
        print("  [%s] %s" % ("PASS" if passed else "FAIL", name))
        print("        %s" % detail)
    print("结论: %s" % ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


def cmd_run(args) -> int:
    sample = generate_sample(args.seed)
    buffer, flat = bucket_events(sample.events, sample.frame_ms)
    anomalies = [be for be in flat if be.anomaly]

    print("== 1. 输入事件分桶 ==")
    print("事件总数=%d，帧桶数=%d，异常事件=%d" % (len(flat), len(buffer), len(anomalies)))
    for be in anomalies:
        print(
            "  异常: 事件#%d %s m%d -> 推断帧 %d (%s)"
            % (be.event.seq, be.event.op, be.event.target, be.frame, be.anomaly)
        )

    engine = Engine(sample.table, sample.frame_ms)
    baseline = engine.run(buffer, sample.frame_count)
    snapshots = take_snapshots(baseline, sample.table, sample.snapshot_interval)
    print("\n== 2. 全程权威重演 (%s, 指纹=%s) ==" % (sample.table.version, sample.table.fingerprint()))
    print("帧数=%d，快照间隔=%d，快照数=%d" % (len(baseline.records), sample.snapshot_interval, len(snapshots)))

    divergent = engine.run(buffer, sample.frame_count, injections=sample.injections)
    div_report = compare_trajectories(baseline, divergent, snapshots)
    print("\n== 3. 注入分歧定位 ==")
    print(render_divergence_summary(div_report))

    full_engine = Engine(sample.revised_table, sample.frame_ms)
    full_replay = full_engine.run(buffer, sample.frame_count)
    partial = partial_replay(
        new_table=sample.revised_table,
        frame_ms=sample.frame_ms,
        frame_count=sample.frame_count,
        buffer=buffer,
        baseline=baseline,
        snapshots=snapshots,
        revised_mech_ids=sample.revised_mech_ids,
        full_replay=full_replay,
    )
    print("\n== 4. 条件表局部修订 (%s -> %s) 局部重演 ==" % (sample.table.version, sample.revised_table.version))
    print(
        "受影响机关=%s 线索=%s；受影响起点帧=%d；从快照帧=%s 恢复（版本迁移=%s）"
        % (
            partial.affected_mechs,
            partial.affected_clues,
            partial.affected_start,
            partial.restored_from_frame,
            partial.snapshot_version_transition,
        )
    )
    print(
        "局部重演帧段=[%d, %d]，与全量重演逐帧一致=%s，首个差异帧=%s"
        % (
            partial.trajectory.records[0].frame,
            partial.trajectory.records[-1].frame,
            partial.consistent_with_full,
            partial.first_diff_frame,
        )
    )

    report_payload = {
        "seed": args.seed,
        "divergence": div_report.to_dict() if div_report else None,
        "partial_replay": partial.to_dict(),
    }
    dir1 = save_batch(
        args.out, args.batch, sample.table, baseline, snapshots,
        div_report, report_payload, (0, sample.frame_count - 1),
    )
    rev2_snapshots = take_snapshots(full_replay, sample.revised_table, sample.snapshot_interval)
    dir2 = save_batch(
        args.out, args.batch, sample.revised_table, full_replay, rev2_snapshots,
        None, {"partial_replay": partial.to_dict()}, (0, sample.frame_count - 1),
    )
    print("\n== 5. 持久化 ==")
    print("已保存: %s" % dir1)
    print("已保存: %s" % dir2)

    if div_report is not None:
        lo = max(0, div_report.frame - 2)
        hi = div_report.frame + 2
        print("\n== 6. 分歧帧诊断视图（基准轨迹，帧 %d-%d） ==" % (lo, hi))
        print(render_trajectory(baseline, div_report, (lo, hi)))
        print("\n-- 重演（注入分歧）轨迹同区间 --")
        print(render_trajectory(divergent, div_report, (lo, hi)))
    return 0


def cmd_view(args) -> int:
    try:
        loaded = load_batch(
            args.out, args.batch, args.rev,
            _parse_frames(args.frames) if args.frames else None,
        )
    except PersistenceError as exc:
        print("加载被拒绝: %s" % exc, file=sys.stderr)
        return 1
    from replay_core.divergence import DivergenceReport, FieldDiff
    from replay_core.engine import FrameRecord, Trajectory
    from replay_core.model import BucketedEvent, InputEvent, MechState

    t = loaded["trajectory"]
    records = []
    for r in t["records"]:
        records.append(
            FrameRecord(
                frame=r["frame"],
                events=[
                    BucketedEvent(
                        event=InputEvent(e["seq"], e["timestamp"], e["op"], e["target"]),
                        frame=e["frame"],
                        anomaly=e["anomaly"],
                    )
                    for e in r["events"]
                ],
                mech_states={int(k): MechState(v) for k, v in r["mech_states"].items()},
                clue_reachable={int(k): v for k, v in r["clue_reachable"].items()},
                held_clues=frozenset(r["held_clues"]),
                eval_traces={int(k): v for k, v in r["eval_traces"].items()},
            )
        )
    traj = Trajectory(t["version"], t["frame_ms"], records)
    div = None
    if loaded["divergence"]:
        d = loaded["divergence"]
        div = DivergenceReport(
            frame=d["frame"],
            nearest_snapshot_frame=d["nearest_snapshot_frame"],
            diffs=[FieldDiff(x["field"], x["baseline"], x["replay"]) for x in d["diffs"]],
        )
    frame_range = _parse_frames(args.frames) if args.frames else None
    print(render_trajectory(traj, div, frame_range))
    if div:
        print()
        print(render_divergence_summary(div))
    return 0


def cmd_verify_load(args) -> int:
    try:
        loaded = load_batch(
            args.out, args.batch, args.rev,
            _parse_frames(args.frames) if args.frames else None,
        )
    except PersistenceError as exc:
        print("加载被拒绝: %s" % exc, file=sys.stderr)
        return 1
    meta = loaded["meta"]
    print(
        "校验通过: 批次=%s 版本=%s 指纹=%s 帧区间=%s 快照数=%d"
        % (
            meta["batch_id"],
            meta["table_version"],
            meta["table_fingerprint"],
            meta["frame_range"],
            len(loaded["snapshots"]),
        )
    )
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="replay_tool.py", description=__doc__)
    sub = parser.add_subparsers(dest="command")

    def add_common(p):
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--batch", default="demo")
        p.add_argument("--out", default=DEFAULT_OUT)

    p_self = sub.add_parser("selftest", help="运行验收自检")
    p_self.add_argument("--seed", type=int, default=42)
    p_self.set_defaults(func=cmd_selftest)

    p_run = sub.add_parser("run", help="完整重演流水线并持久化")
    add_common(p_run)
    p_run.set_defaults(func=cmd_run)

    p_view = sub.add_parser("view", help="渲染已持久化轨迹的诊断视图")
    add_common(p_view)
    p_view.add_argument("--rev", default="rev1")
    p_view.add_argument("--frames", default=None, help="帧区间，如 25:35")
    p_view.set_defaults(func=cmd_view)

    p_verify = sub.add_parser("verify-load", help="校验批次版本号与帧区间元数据")
    add_common(p_verify)
    p_verify.add_argument("--rev", default="rev1")
    p_verify.add_argument("--frames", default=None, help="需要的帧区间，如 0:59")
    p_verify.set_defaults(func=cmd_verify_load)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args = parser.parse_args(["selftest"] + (argv or []))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

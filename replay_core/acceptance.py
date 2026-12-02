"""验收自检：以固定种子样本与独立条件求值为依据逐项校验。"""
from __future__ import annotations

import shutil
import tempfile
from typing import Dict, List, Tuple

from .conditions import independent_eval
from .divergence import compare_trajectories
from .engine import Engine, SimState, Trajectory
from .events import bucket_events
from .generator import SampleCase, generate_sample
from .model import ACTIVE_STATES, MechState, OP_RESET, OP_TRIGGER
from .partial import partial_replay
from .persistence import PersistenceError, load_batch, save_batch
from .snapshots import state_from_snapshot, take_snapshots


def _independent_simulate(
    sample: SampleCase, buffer, table, injections=None
) -> Dict[int, Tuple[Dict[int, str], List[int], Dict[int, bool]]]:
    """独立重模拟：不复用引擎代码，仅共享独立条件求值器，用于交叉核对。"""
    mech_states = {mid: "untriggered" for mid in table.mechanisms}
    held = set()
    out = {}
    for frame in range(sample.frame_count):
        ops = {}
        for be in buffer.get(frame, []):
            ops.setdefault(be.event.target, []).append(be.event.op)
        for mid in sorted(table.mechanisms):
            mech = table.mechanisms[mid]
            cur = mech_states[mid]
            mech_ops = ops.get(mid, [])
            cond_states = {k: MechState(v) for k, v in mech_states.items()}
            if "reset" in mech_ops:
                mech_states[mid] = "reset"
            elif "trigger" in mech_ops:
                if cur in ("untriggered", "reset"):
                    if independent_eval(mech.condition, cond_states, held):
                        mech_states[mid] = "triggered"
                elif cur == "triggered":
                    mech_states[mid] = "held"
            elif "hold" in mech_ops:
                if cur == "triggered":
                    mech_states[mid] = "held"
            else:
                if cur == "triggered":
                    ok = independent_eval(mech.condition, cond_states, held)
                    mech_states[mid] = "held" if ok else "reset"
                elif cur == "held" and mech.auto_reset:
                    if not independent_eval(mech.condition, cond_states, held):
                        mech_states[mid] = "reset"
        reachable = {}
        for cid in sorted(table.clues):
            clue = table.clues[cid]
            ok = all(
                mech_states[m] in ("triggered", "held") for m in clue.requires_mechs
            ) and all(c in held for c in clue.requires_clues)
            if cid in held:
                ok = True
            reachable[cid] = ok
            if ok:
                held.add(cid)
        if injections and frame in injections:
            for mid, name in injections[frame].items():
                mech_states[int(mid)] = name
        out[frame] = (dict(mech_states), sorted(held), reachable)
    return out


class CheckFailure(AssertionError):
    pass


def _check(name: str, fn, results: List[Tuple[str, bool, str]]) -> None:
    try:
        detail = fn()
    except Exception as exc:  # noqa: BLE001
        results.append((name, False, "%s: %s" % (type(exc).__name__, exc)))
    else:
        results.append((name, True, detail))


def run_acceptance(seed: int = 42, keep_dir: str = None) -> Tuple[bool, List[Tuple[str, bool, str]]]:
    sample = generate_sample(seed)
    results: List[Tuple[str, bool, str]] = []
    work_root = keep_dir or tempfile.mkdtemp(prefix="replay_accept_")

    buffer, flat = bucket_events(sample.events, sample.frame_ms)

    def check_bucket_integrity():
        seqs = [be.event.seq for be in flat]
        expected = sorted(e.seq for e in sample.events)
        if seqs != expected:
            raise CheckFailure("事件丢失或重复: %r != %r" % (seqs, expected))
        for frame, evs in buffer.items():
            frame_seqs = [be.event.seq for be in evs]
            if frame_seqs != sorted(frame_seqs):
                raise CheckFailure("帧 %d 内事件未按序号升序" % frame)
            for be in evs:
                if be.frame != frame:
                        raise CheckFailure("事件 #%d 帧桶归属不一致" % be.event.seq)
        anomalies = [be for be in flat if be.anomaly]
        kinds = sorted({be.anomaly for be in anomalies})
        if kinds != ["missing_timestamp", "timestamp_duplicate", "timestamp_regression"]:
            raise CheckFailure("异常标记不完整: %r" % kinds)
        return "事件 %d 个全部入桶且无重复；异常事件 %d 个（缺失/回退/重复）均已标记" % (
            len(flat),
            len(anomalies),
        )

    _check("1.帧事件缓冲无丢失重复", check_bucket_integrity, results)

    engine = Engine(sample.table, sample.frame_ms)
    baseline = engine.run(buffer, sample.frame_count)

    def check_state_consistency():
        ref = _independent_simulate(sample, buffer, sample.table)
        for rec in baseline.records:
            exp_states, exp_held, exp_reach = ref[rec.frame]
            got_states = {k: v.value for k, v in rec.mech_states.items()}
            if got_states != exp_states:
                raise CheckFailure(
                    "帧 %d 机关状态不一致: %r != %r" % (rec.frame, got_states, exp_states)
                )
            if sorted(rec.held_clues) != exp_held:
                raise CheckFailure("帧 %d 持线集合不一致" % rec.frame)
            if dict(rec.clue_reachable) != exp_reach:
                raise CheckFailure("帧 %d 线索可达标记不一致" % rec.frame)
        conflict = ref[sample.frame_count - 1][2]
        if conflict.get(2):
            raise CheckFailure("样本应体现线索依赖冲突：c2 不应可达")
        return "独立重模拟 %d 帧逐字段一致；c2 因互斥依赖保持不可达" % len(
            baseline.records
        )

    _check("2.逐帧状态一致（独立求值交叉核对）", check_state_consistency, results)

    snapshots = take_snapshots(baseline, sample.table, sample.snapshot_interval)

    def check_snapshot_restore():
        if not snapshots:
            raise CheckFailure("未生成任何快照")
        for snap in snapshots:
            state = state_from_snapshot(
                snap,
                expected_version=sample.table.version,
                expected_fingerprint=sample.table.fingerprint(),
            )
            resumed = engine.run(
                buffer,
                sample.frame_count,
                start_frame=snap.frame + 1,
                state=state,
            )
            report = compare_trajectories(baseline, resumed)
            if report is not None:
                raise CheckFailure(
                    "从快照帧 %d 恢复后在帧 %d 出现分歧" % (snap.frame, report.frame)
                )
        wrong = snapshots[-1]
        try:
            state_from_snapshot(wrong, expected_version="rev999")
        except ValueError:
            pass
        else:
            raise CheckFailure("快照版本变化未被识别")
        return "%d 个快照恢复后续推进均与全程推进逐字段一致；版本变化可识别" % len(
            snapshots
        )

    _check("3.快照恢复后推进一致", check_snapshot_restore, results)

    def check_divergence_location():
        divergent = engine.run(
            buffer, sample.frame_count, injections=sample.injections
        )
        report = compare_trajectories(baseline, divergent, snapshots)
        if report is None:
            raise CheckFailure("注入分歧后未检出任何分歧")
        inject_frame = min(sample.injections)
        if report.frame != inject_frame:
            raise CheckFailure(
                "首次分歧帧 %d != 注入帧 %d" % (report.frame, inject_frame)
            )
        inject_mech = next(iter(sample.injections[inject_frame]))
        fields = {d.field for d in report.diffs}
        if "mech[%d]" % inject_mech not in fields:
            raise CheckFailure("分歧字段未包含注入机关 m%d: %r" % (inject_mech, fields))
        expected_snap = (inject_frame - 1) // sample.snapshot_interval * sample.snapshot_interval
        if report.nearest_snapshot_frame != expected_snap:
            raise CheckFailure("最近一致快照帧定位错误: %r" % report.nearest_snapshot_frame)
        return "首次分歧帧=%d，字段=%s，最近一致快照帧=%d" % (
            report.frame,
            sorted(fields),
            report.nearest_snapshot_frame,
        )

    _check("4.注入分歧帧定位准确", check_divergence_location, results)

    def check_partial_replay():
        full_engine = Engine(sample.revised_table, sample.frame_ms)
        full_replay = full_engine.run(buffer, sample.frame_count)
        result = partial_replay(
            new_table=sample.revised_table,
            frame_ms=sample.frame_ms,
            frame_count=sample.frame_count,
            buffer=buffer,
            baseline=baseline,
            snapshots=snapshots,
            revised_mech_ids=sample.revised_mech_ids,
            full_replay=full_replay,
        )
        if not result.consistent_with_full:
            raise CheckFailure(
                "局部重演与全量重演在帧 %s 不一致" % result.first_diff_frame
            )
        if result.restored_from_frame is None or result.restored_from_frame >= result.affected_start:
            raise CheckFailure("局部重演未从受影响起点之前的快照恢复")
        return (
            "受影响机关=%s 线索=%s；起点帧=%d，从快照帧=%s 恢复；"
            "局部与全量 %d 帧逐帧一致"
            % (
                result.affected_mechs,
                result.affected_clues,
                result.affected_start,
                result.restored_from_frame,
                len(result.trajectory.records),
            )
        )

    _check("5.局部重演与全量逐帧一致", check_partial_replay, results)

    def check_persistence():
        divergent = engine.run(buffer, sample.frame_count, injections=sample.injections)
        div_report = compare_trajectories(baseline, divergent, snapshots)
        out_dir = save_batch(
            work_root,
            "accept",
            sample.table,
            baseline,
            snapshots,
            div_report,
            {"checks": "acceptance"},
            (0, sample.frame_count - 1),
        )
        loaded = load_batch(
            work_root, "accept", "rev1", (0, sample.frame_count - 1)
        )
        if len(loaded["snapshots"]) != len(snapshots):
            raise CheckFailure("快照序列往返不一致")
        try:
            load_batch(work_root, "accept", "rev2", (0, 1))
        except PersistenceError as exc:
            if "版本" not in str(exc) and "version" not in str(exc):
                raise CheckFailure("版本不匹配报告缺少具体信息: %s" % exc)
        else:
            raise CheckFailure("版本不匹配未被拒绝")
        try:
            load_batch(work_root, "accept", "rev1", (0, sample.frame_count + 100))
        except PersistenceError as exc:
            if "frame_range" not in str(exc):
                raise CheckFailure("帧区间越界报告缺少具体信息: %s" % exc)
        else:
            raise CheckFailure("帧区间越界未被拒绝")
        return "批次目录 %s 读写校验通过；版本不匹配与帧区间越界均被拒绝" % out_dir

    _check("6.持久化版本与帧区间校验", check_persistence, results)

    if keep_dir is None:
        shutil.rmtree(work_root, ignore_errors=True)
    ok = all(r[1] for r in results)
    return ok, results

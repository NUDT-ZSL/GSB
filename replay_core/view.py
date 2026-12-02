"""状态轨迹与分歧帧诊断视图：逐帧展示机关状态、线索可达、输入事件与求值中间结果。"""
from __future__ import annotations

from typing import Dict, Iterable, Optional, Sequence, Set, Tuple

from .divergence import DivergenceReport
from .engine import Trajectory

STATE_ABBR = {
    "untriggered": "....",
    "triggered": "TRIG",
    "held": "HOLD",
    "reset": "RSET",
}


def _abbr(state) -> str:
    value = state.value if hasattr(state, "value") else str(state)
    return STATE_ABBR.get(value, value[:4].upper())


def _render_trace(node: dict, indent: str, lines: list) -> None:
    lines.append("%s%s => %s" % (indent, node["expr"], node["result"]))
    for child in node.get("children", []):
        _render_trace(child, indent + "  ", lines)


def render_trajectory(
    traj: Trajectory,
    divergence: Optional[DivergenceReport] = None,
    frame_range: Optional[Tuple[int, int]] = None,
    show_traces: bool = True,
) -> str:
    """渲染诊断视图；分歧帧中的不一致字段以 !! 高亮。"""
    diff_fields_by_frame: Dict[int, Set[str]] = {}
    if divergence is not None:
        diff_fields_by_frame[divergence.frame] = {d.field for d in divergence.diffs}

    lines = []
    header = "轨迹版本=%s 帧长=%dms 帧数=%d" % (
        traj.version,
        traj.frame_ms,
        len(traj.records),
    )
    lines.append(header)
    lines.append("=" * len(header))
    for rec in traj.records:
        if frame_range and not (frame_range[0] <= rec.frame <= frame_range[1]):
            continue
        marks = diff_fields_by_frame.get(rec.frame, set())
        tag = "  <== 首次分歧帧" if marks else ""
        lines.append("帧 %d%s" % (rec.frame, tag))
        if rec.events:
            for be in rec.events:
                anomaly = " [异常:%s]" % be.anomaly if be.anomaly else ""
                lines.append(
                    "  事件 #%d %s m%d (ts=%s)%s"
                    % (
                        be.event.seq,
                        be.event.op,
                        be.event.target,
                        be.event.timestamp,
                        anomaly,
                    )
                )
        else:
            lines.append("  事件: (无)")
        mech_cells = []
        for mid in sorted(rec.mech_states):
            cell = "m%d=%s" % (mid, _abbr(rec.mech_states[mid]))
            if "mech[%d]" % mid in marks:
                cell = "!!" + cell + "!!"
            mech_cells.append(cell)
        lines.append("  机关: " + "  ".join(mech_cells))
        clue_cells = []
        for cid in sorted(rec.clue_reachable):
            cell = "c%d=%d" % (cid, 1 if rec.clue_reachable[cid] else 0)
            if "clue[%d]" % cid in marks:
                cell = "!!" + cell + "!!"
            clue_cells.append(cell)
        held = "{" + ",".join(str(c) for c in sorted(rec.held_clues)) + "}"
        if "held_clues" in marks:
            held = "!!" + held + "!!"
        lines.append("  线索: " + "  ".join(clue_cells) + "  持有=" + held)
        if show_traces and rec.eval_traces:
            lines.append("  条件求值:")
            for mid in sorted(rec.eval_traces):
                trace_lines: list = []
                _render_trace(rec.eval_traces[mid], "    ", trace_lines)
                lines.append("    m%d:" % mid)
                lines.extend("  " + t for t in trace_lines)
    return "\n".join(lines)


def render_divergence_summary(divergence: Optional[DivergenceReport]) -> str:
    if divergence is None:
        return "未发现分歧：基准轨迹与重演轨迹在公共帧区间逐字段一致。"
    lines = [
        "首次分歧帧: %d" % divergence.frame,
        "最近一致快照帧: %s"
        % (
            divergence.nearest_snapshot_frame
            if divergence.nearest_snapshot_frame is not None
            else "(无)"
        ),
        "分歧字段:",
    ]
    for d in divergence.diffs:
        lines.append("  %s: 基准=%s 重演=%s" % (d.field, d.baseline, d.replay))
    return "\n".join(lines)

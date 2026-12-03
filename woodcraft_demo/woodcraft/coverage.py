"""步骤覆盖核对：连续区间、遗漏步骤与乱序步骤识别。"""
from __future__ import annotations

from typing import Any, Sequence

from .config import CoverageStatus


def coverage_from_index(index_rows: Sequence[dict[str, Any]], steps: Sequence[Any]) -> dict[str, Any]:
    """根据逐帧索引（frame_index -> step_no）与步骤表核对覆盖。

    判定：
    - 步骤表中的某步在索引中没有任何帧 -> missing（遗漏）；
    - 每步占有的帧应构成连续区间；
    - 各步区间起点按视频实际顺序排列，若与步骤表书写顺序不一致 ->
      对位置发生置换的步骤标记 out_of_order（乱序），返回涉及编号。
    """
    table_order = [s.step_no for s in steps]
    step_info = {s.step_no: s for s in steps}
    valid_ids = set(table_order)

    frames_by_step: dict[int, list[int]] = {no: [] for no in table_order}
    unattributed: list[dict[str, Any]] = []
    for row in index_rows:
        step_no = row.get("step_no")
        frame_index = int(row["frame_index"])
        if step_no is None or step_no == "" or int(step_no) not in valid_ids:
            unattributed.append({
                "frame_index": frame_index,
                "frame_no": int(row.get("frame_no", frame_index + 1)),
                "step_no": step_no,
            })
            continue
        frames_by_step[int(step_no)].append(frame_index)

    items: list[dict[str, Any]] = []
    present_order_by_start: list[int] = []
    fragmented_steps: list[int] = []

    for step_no in table_order:
        indices = sorted(frames_by_step[step_no])
        step = step_info[step_no]
        if not indices:
            items.append({
                "step_no": step_no,
                "tool_id": getattr(step, "tool_id", ""),
                "tool_name": getattr(step, "tool_name", ""),
                "status": CoverageStatus.MISSING,
                "start_frame_index": None,
                "end_frame_index": None,
                "start_frame_no": None,
                "end_frame_no": None,
                "frame_count": 0,
                "contiguous": False,
            })
            continue
        contiguous = indices == list(range(indices[0], indices[-1] + 1))
        if not contiguous:
            fragmented_steps.append(step_no)
        present_order_by_start.append(step_no)
        items.append({
            "step_no": step_no,
            "tool_id": getattr(step, "tool_id", ""),
            "tool_name": getattr(step, "tool_name", ""),
            "status": CoverageStatus.COVERED,
            "start_frame_index": indices[0],
            "end_frame_index": indices[-1],
            "start_frame_no": indices[0] + 1,
            "end_frame_no": indices[-1] + 1,
            "frame_count": len(indices),
            "contiguous": contiguous,
        })

    actual_order = sorted(
        (no for no in table_order if frames_by_step[no]),
        key=lambda no: min(frames_by_step[no]),
    )
    table_present_order = [no for no in table_order if frames_by_step[no]]
    table_rank = {no: i for i, no in enumerate(table_present_order)}
    video_rank = {no: i for i, no in enumerate(actual_order)}
    out_of_order_steps = sorted(
        no for no in table_present_order if table_rank[no] != video_rank[no]
    )
    for item in items:
        if item["step_no"] in out_of_order_steps:
            item["status"] = CoverageStatus.OUT_OF_ORDER

    missing_steps = [item["step_no"] for item in items if item["status"] == CoverageStatus.MISSING]
    ok = not missing_steps and not out_of_order_steps and not fragmented_steps and not unattributed
    return {
        "ok": ok,
        "table_order": table_order,
        "actual_interval_order": actual_order,
        "missing_steps": missing_steps,
        "out_of_order_steps": out_of_order_steps,
        "fragmented_steps": fragmented_steps,
        "unattributed_frames": unattributed,
        "items": items,
    }

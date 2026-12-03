"""验收情景夹具：解析错误文本、缺步视频、两步互换、漂移注入、元数据缺口。

所有夹具素材仍由确定性生成器/同一渲染器构造，期望值写入 scenario_truth.json，
供 woodcraft.verify 与 tests 逐项核对。
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional, Sequence

import numpy as np

from .calibration import calibrate_tool, calibrate_workpiece
from .coverage import coverage_from_index
from .evaluate import evaluate_sequence, write_curve_csv
from .latent import build_latent_trace, decode_positions
from .metadata import (
    build_index_rows,
    gap_report,
    load_index_csv,
    validate_index,
    write_index_csv,
    write_index_json,
)
from .parser import parse_process_text
from .pipeline import _write_json
from .renderer import render_frame_sequence
from .trajectories import build_all_trajectories, concatenate_reference


BAD_UNKNOWN_TOOL_TEXT = """# 错误样本 A：含未知工具名（用于 E_STEP_PARSE 行号/字段核对）
工件：实木木板，长 240 mm，宽 120 mm，厚 18 mm；接触面为上表面 Z=0。
工序步骤：
1. 动作：榫眼开凿；工具：榫凿；部位：木料左端榫眼（锚点 s=0.10,t=0.50）；主方向：沿 +X 轴；循环次数：4；单次行程：48 mm。
2. 动作：锯切修边；工具：手锯；部位：木料板边锯缝（锚点 s=0.50,t=0.08）；主方向：沿 +X 轴；循环次数：5；单次行程：90 mm。
3. 动作：精密切割；工具：激光切割机；部位：木料板面（锚点 s=0.50,t=0.50）；主方向：沿 +X 轴；循环次数：2；单次行程：30 mm。
"""

BAD_MISSING_CYCLES_TEXT = """# 错误样本 B：缺循环次数（用于 E_STEP_PARSE 行号/字段核对）
工件：实木木板，长 240 mm，宽 120 mm，厚 18 mm；接触面为上表面 Z=0。
工序步骤：
1. 动作：刨削找平；工具：木工刨；部位：木料板面全长（锚点 s=0.06,t=0.50）；主方向：沿 +X 轴；单次行程：230 mm。
2. 动作：打磨收光；工具：打磨块；部位：木料板面（锚点 s=0.50,t=0.50）；主方向：沿 +X 轴；循环次数：4；单次行程：80 mm。
"""

EXPECTED_PARSE_ISSUES = {
    "bad_unknown_tool.txt": [{"line_no": 6, "field": "工具名称", "code": "E_STEP_PARSE"}],
    "bad_missing_cycles.txt": [{"line_no": 4, "field": "循环次数", "code": "E_STEP_PARSE"}],
}


def build_parse_fixtures(base_dir: str) -> dict[str, str]:
    os.makedirs(base_dir, exist_ok=True)
    paths = {}
    for name, text in (
        ("bad_unknown_tool.txt", BAD_UNKNOWN_TOOL_TEXT),
        ("bad_missing_cycles.txt", BAD_MISSING_CYCLES_TEXT),
    ):
        path = os.path.join(base_dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        paths[name] = path
    _write_json(os.path.join(base_dir, "expected_parse_issues.json"), EXPECTED_PARSE_ISSUES)
    return paths


def run_custom_plan(
    *,
    sample_dir: str,
    out_dir: str,
    seed: int,
    block_order: Optional[Sequence[int]] = None,
    drop_steps: Optional[Sequence[int]] = None,
    overrides: Optional[dict[int, np.ndarray]] = None,
    tolerance_px: float = 10.0,
    scenario_name: str = "custom",
) -> dict[str, Any]:
    """按自定义块顺序/缺块/位置注入渲染一段“课堂演示视频”并完成评估与覆盖核对。"""
    frames_dir = os.path.join(out_dir, "frames")
    reports_dir = os.path.join(out_dir, "reports")
    os.makedirs(frames_dir, exist_ok=True)
    os.makedirs(reports_dir, exist_ok=True)

    text_path = os.path.join(sample_dir, "process.txt")
    workpiece_image = os.path.join(sample_dir, "workpiece.png")
    tool_dir = os.path.join(sample_dir, "tools")
    parse_result = parse_process_text(open(text_path, "r", encoding="utf-8").read())
    if not parse_result.ok:
        raise ValueError(f"情景样本文本解析失败: {parse_result.issues}")
    steps = parse_result.steps
    plane = calibrate_workpiece(workpiece_image, parse_result.workpiece)
    for tool_id in sorted({s.tool_id for s in steps}):
        calibrate_tool(os.path.join(tool_dir, f"tool_{tool_id}.png"), tool_id)
    trajs = build_all_trajectories(steps, plane)
    traj_by_no = {t.step.step_no: t for t in trajs}

    drop_set = set(drop_steps or [])
    table_order = [s.step_no for s in steps]
    if block_order is None:
        plan = [no for no in table_order if no not in drop_set]
    else:
        plan = [int(no) for no in block_order if int(no) not in drop_set]
    if sorted(plan) != sorted(no for no in table_order if no not in drop_set):
        raise ValueError(f"块顺序 {plan} 与保留步骤不一致")

    all_positions: list[tuple[float, float]] = []
    all_thetas: list[float] = []
    all_tools: list[str] = []
    all_step_no: list[int] = []
    ref_plan_parts: list[np.ndarray] = []
    block_ranges: list[dict[str, Any]] = []
    cursor = 0
    for step_no in plan:
        traj = traj_by_no[step_no]
        override = (overrides or {}).get(step_no)
        trace = build_latent_trace(traj, seed, mode="constrained", position_override=override)
        positions = decode_positions(traj, trace)
        start = cursor
        for j in range(traj.frame_count):
            all_positions.append((float(positions[j, 0]), float(positions[j, 1])))
            all_thetas.append(float(trace.theta[j]))
            all_tools.append(traj.step.tool_id)
            all_step_no.append(step_no)
        ref_plan_parts.append(traj.keyframes)
        cursor += traj.frame_count
        block_ranges.append({"step_no": step_no, "frame_start": start, "frame_end": cursor,
                             "frame_count": traj.frame_count})

    render_frame_sequence(all_positions, all_thetas, all_tools, workpiece_image, frames_dir)
    ref_plan = np.concatenate(ref_plan_parts, axis=0)
    evaluation = evaluate_sequence(
        frames_dir, ref_plan, all_step_no, steps, tolerance_px=tolerance_px
    )
    write_curve_csv(evaluation, os.path.join(reports_dir, "deviation_curve.csv"))
    index_rows = build_index_rows(evaluation, steps, frames_dir)
    index_csv = write_index_csv(index_rows, os.path.join(out_dir, "frame_index.csv"))
    write_index_json(index_rows, os.path.join(out_dir, "frame_index.json"))
    gaps = validate_index(index_rows, len(all_positions), table_order)
    coverage = coverage_from_index(index_rows, steps)
    report = {
        "scenario": scenario_name,
        "sample_dir": sample_dir,
        "seed": seed,
        "plan_order": plan,
        "dropped_steps": sorted(drop_set),
        "block_ranges": block_ranges,
        "total_frames": len(all_positions),
        "index_csv": index_csv,
        "meta_gaps": [g.to_dict() for g in gaps],
        "coverage": coverage,
        "evaluation": {
            "per_step": evaluation["per_step"],
            "drift_steps": evaluation["drift_steps"],
        },
    }
    _write_json(os.path.join(reports_dir, "scenario_report.json"), report)
    return report


def build_meta_gap_fixture(index_csv: str, n_frames: int, valid_step_nos: Sequence[int],
                           out_dir: str, bad_frame_index: int = 10) -> dict[str, Any]:
    """复制索引并把某帧的步骤归属清空，验证 E_META_GAP 能报出帧号。"""
    rows = load_index_csv(index_csv)
    for row in rows:
        if int(row["frame_index"]) == bad_frame_index:
            row["step_no"] = None
            row["step_id"] = ""
    bad_csv = os.path.join(out_dir, "frame_index_bad.csv")
    write_index_csv(rows, bad_csv)
    loaded = load_index_csv(bad_csv)
    gaps = validate_index(loaded, n_frames, valid_step_nos)
    report = gap_report(gaps)
    _write_json(os.path.join(out_dir, "meta_gap_report_fixture.json"), report)
    return {"bad_csv": bad_csv, "bad_frame_index": bad_frame_index,
            "bad_frame_no": bad_frame_index + 1, "report": report}

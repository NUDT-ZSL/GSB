"""全流程编排：解析 -> 标定 -> 轨迹 -> 潜变量生成 -> 评估 -> 元数据 -> 覆盖 -> 持久化。"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

import numpy as np

from .calibration import calibrate_tool, calibrate_workpiece
from .charts import draw_coverage_timeline, draw_deviation_curve
from .config import DEFAULT_SEED, DRIFT_TOL_PX, frame_file_name
from .coverage import coverage_from_index
from .evaluate import evaluate_sequence, write_curve_csv
from .latent import build_latent_trace, decode_positions
from .metadata import (
    build_index_rows,
    gap_report,
    validate_index,
    write_index_csv,
    write_index_json,
)
from .parser import parse_process_text
from .renderer import render_frame_sequence, write_contact_sheet
from .storage import Storage
from .trajectories import build_all_trajectories, concatenate_reference


def _write_json(path: str, payload: Any) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return path


def resolve_sample_inputs(sample_dir: str) -> dict[str, str]:
    return {
        "text_path": os.path.join(sample_dir, "process.txt"),
        "workpiece_image": os.path.join(sample_dir, "workpiece.png"),
        "tool_dir": os.path.join(sample_dir, "tools"),
        "sample_dir": sample_dir,
    }


def run_pipeline(
    *,
    out_dir: str,
    text_path: Optional[str] = None,
    workpiece_image: Optional[str] = None,
    tool_dir: Optional[str] = None,
    sample_dir: Optional[str] = None,
    seed: int = DEFAULT_SEED,
    sample_id: Optional[str] = None,
    db_path: Optional[str] = None,
    drift_tol: float = DRIFT_TOL_PX,
    mode: str = "constrained",
    write_db: bool = True,
    render_frames: bool = True,
    position_overrides: Optional[dict[int, np.ndarray]] = None,
) -> dict[str, Any]:
    """执行完整流水线，返回结构化结果。业务失败时返回 status 非 ok 且不写库。"""
    if sample_dir is not None:
        inputs = resolve_sample_inputs(sample_dir)
        text_path = inputs["text_path"]
        workpiece_image = inputs["workpiece_image"]
        tool_dir = inputs["tool_dir"]
        if sample_id is None:
            sample_id = os.path.basename(os.path.abspath(sample_dir))
    assert text_path and workpiece_image and tool_dir, "必须提供 sample_dir 或 text_path/workpiece_image/tool_dir"
    if sample_id is None:
        sample_id = f"run_seed_{seed}"
    if db_path is None:
        db_path = os.path.join(out_dir, "woodcraft.db")

    frames_dir = os.path.join(out_dir, "frames")
    reports_dir = os.path.join(out_dir, "reports")
    charts_dir = os.path.join(out_dir, "charts")
    latent_dir = os.path.join(out_dir, "latents")
    replay_dir = os.path.join(out_dir, "replay")
    for directory in (out_dir, frames_dir, reports_dir, charts_dir, latent_dir, replay_dir):
        os.makedirs(directory, exist_ok=True)

    # 1) 解析 -------------------------------------------------------------
    parse_result = parse_process_text(open(text_path, "r", encoding="utf-8").read())
    parse_report_path = _write_json(os.path.join(reports_dir, "parse_report.json"), parse_result.to_dict())
    if not parse_result.ok:
        return {
            "status": "parse_error",
            "code": "E_STEP_PARSE",
            "out_dir": out_dir,
            "parse_report_path": parse_report_path,
            "issues": parse_result.issues,
            "db_written": False,
        }
    steps = parse_result.steps
    if parse_result.workpiece is None:
        return {
            "status": "parse_error",
            "code": "E_STEP_PARSE",
            "out_dir": out_dir,
            "parse_report_path": parse_report_path,
            "issues": [{"code": "E_STEP_PARSE", "line_no": None, "field": "工件尺寸",
                        "message": "文本缺少工件长/宽/厚尺寸声明，无法标定平面尺度"}],
            "db_written": False,
        }

    # 2) 轮廓标定 ----------------------------------------------------------
    plane = calibrate_workpiece(workpiece_image, parse_result.workpiece)
    plane_path = _write_json(os.path.join(reports_dir, "plane_constraint.json"), plane.to_dict())

    tool_calibrations: dict[str, dict[str, Any]] = {}
    for tool_id in sorted({step.tool_id for step in steps}):
        tool_image = os.path.join(tool_dir, f"tool_{tool_id}.png")
        if not os.path.exists(tool_image):
            raise FileNotFoundError(f"缺少工具轮廓照片: {tool_image}")
        tool_calibrations[tool_id] = calibrate_tool(tool_image, tool_id)
    tool_cal_path = _write_json(os.path.join(reports_dir, "tool_calibration.json"), tool_calibrations)

    # 3) 关键帧轨迹 --------------------------------------------------------
    trajectories = build_all_trajectories(steps, plane)
    traj_payload = [traj.to_dict() for traj in trajectories]
    trajectories_path = _write_json(os.path.join(reports_dir, "trajectories.json"), traj_payload)
    ref_positions = concatenate_reference(trajectories)
    total_frames = int(ref_positions.shape[0])

    # 4) 条件潜变量 + 解码 -------------------------------------------------
    traces: dict[int, Any] = {}
    latent_summaries: list[dict[str, Any]] = []
    for stale in os.listdir(latent_dir):
        if stale.startswith("step_") and stale.endswith("_latent.npz"):
            os.remove(os.path.join(latent_dir, stale))
    all_positions: list[tuple[float, float]] = []
    all_thetas: list[float] = []
    all_tools: list[str] = []
    all_step_no: list[int] = []
    for traj in trajectories:
        override = None
        if position_overrides and traj.step.step_no in position_overrides:
            override = position_overrides[traj.step.step_no]
        trace = build_latent_trace(traj, seed, mode=mode, position_override=override)
        traces[traj.step.step_no] = trace
        trace.save_npz(os.path.join(latent_dir, f"step_{traj.step.step_no:02d}_latent.npz"))
        summary = trace.summary()
        latent_summaries.append(summary)
        positions = decode_positions(traj, trace)
        for j in range(traj.frame_count):
            all_positions.append((float(positions[j, 0]), float(positions[j, 1])))
            all_thetas.append(float(trace.theta[j]))
            all_tools.append(traj.step.tool_id)
            all_step_no.append(traj.step.step_no)

    # 5) 逐帧渲染 ----------------------------------------------------------
    frame_paths: list[str] = []
    if render_frames:
        frame_paths = render_frame_sequence(
            all_positions, all_thetas, all_tools, workpiece_image, frames_dir
        )

    # 6) 轨迹贴合度评估（在生成帧上重新定位端点） ---------------------------
    evaluation = evaluate_sequence(
        frames_dir, ref_positions, all_step_no, steps,
        tolerance_px=drift_tol, locate=render_frames,
        observed_positions=(np.asarray(all_positions) if not render_frames else None),
    )
    curve_csv = write_curve_csv(evaluation, os.path.join(reports_dir, "deviation_curve.csv"))
    curve_png = draw_deviation_curve(evaluation, os.path.join(charts_dir, "deviation_curve.png"))
    eval_report = {
        "tolerance_px": evaluation["tolerance_px"],
        "total_frames": evaluation["total_frames"],
        "per_step": evaluation["per_step"],
        "drift_steps": evaluation["drift_steps"],
    }
    eval_path = _write_json(os.path.join(reports_dir, "evaluation.json"), eval_report)

    # 7) 逐帧元数据索引 + E_META_GAP 校验 ---------------------------------
    index_rows = build_index_rows(evaluation, steps, frames_dir)
    index_csv = write_index_csv(index_rows, os.path.join(out_dir, "frame_index.csv"))
    index_json = write_index_json(index_rows, os.path.join(out_dir, "frame_index.json"))
    gaps = validate_index(index_rows, total_frames, [step.step_no for step in steps])
    if gaps:
        gap_payload = gap_report(gaps)
        gap_path = _write_json(os.path.join(reports_dir, "meta_gap_report.json"), gap_payload)
        return {
            "status": "meta_gap", "code": "E_META_GAP", "out_dir": out_dir,
            "meta_gap_report_path": gap_path, "gaps": gap_payload["frames"],
            "db_written": False,
        }

    # 8) 步骤覆盖核对 ------------------------------------------------------
    coverage = coverage_from_index(index_rows, steps)
    coverage_path = _write_json(os.path.join(reports_dir, "coverage.json"), coverage)
    timeline_png = draw_coverage_timeline(
        coverage, total_frames, os.path.join(charts_dir, "coverage_timeline.png")
    )

    # 9) 每步联系表（课堂快速定位） ---------------------------------------
    sheet_paths: dict[int, str] = {}
    if render_frames:
        for step in steps:
            step_frame_paths = [
                os.path.join(frames_dir, frame_file_name(idx))
                for idx in range(step.frame_start, step.frame_end)
            ]
            sheet_paths[step.step_no] = write_contact_sheet(
                step_frame_paths, os.path.join(replay_dir, f"step_{step.step_no:02d}_sheet.png")
            )

    # 10) SQLite 事务持久化（全部成功才写） -------------------------------
    db_written = False
    if write_db:
        with Storage(db_path) as storage:
            storage.save_run(
                sample_id=sample_id, seed=int(seed), text_path=text_path,
                text_sha256=parse_result.text_sha256, steps=steps,
                plane_dict=plane.to_dict(), trajectories=trajectories,
                latent_summaries=latent_summaries, evaluation=evaluation,
                index_rows=index_rows,
            )
        db_written = True

    report = {
        "status": "ok",
        "sample_id": sample_id,
        "seed": int(seed),
        "mode": mode,
        "out_dir": out_dir,
        "text_path": text_path,
        "workpiece_image": workpiece_image,
        "tool_dir": tool_dir,
        "total_frames": total_frames,
        "frame_count_rendered": len(frame_paths),
        "step_count": len(steps),
        "steps": [step.to_dict() for step in steps],
        "plane": plane.to_dict(),
        "tool_calibrations": tool_calibrations,
        "latent_summaries": latent_summaries,
        "evaluation": eval_report,
        "coverage": coverage,
        "artifacts": {
            "frames_dir": frames_dir,
            "frame_index_csv": index_csv,
            "frame_index_json": index_json,
            "parse_report": parse_report_path,
            "plane_constraint": plane_path,
            "tool_calibration": tool_cal_path,
            "trajectories": trajectories_path,
            "evaluation": eval_path,
            "deviation_curve_csv": curve_csv,
            "deviation_curve_png": curve_png,
            "coverage": coverage_path,
            "coverage_timeline_png": timeline_png,
            "latent_dir": latent_dir,
            "replay_dir": replay_dir,
            "db": db_path if db_written else None,
        },
        "db_written": db_written,
    }
    report_path = _write_json(os.path.join(reports_dir, "pipeline_report.json"), report)
    report["pipeline_report_path"] = report_path
    return report

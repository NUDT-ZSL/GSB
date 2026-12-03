"""确定性工序样本生成器（固定整数种子，无外部数据/权重/服务）。

产出目录：
- process.txt            工序文本（含工件尺寸头与编号步骤行）
- workpiece.png           工件轮廓图（斜投影木板：顶面 + 侧面）
- tools/tool_<id>.png     各工具零件轮廓照片（含端点标定圆点）
- truth.json             真值：相机/平面法向/端点真值/每步关键帧/期望覆盖

真值轨迹与流水线共用 trajectories.build_all_trajectories，仅几何输入不同
（真值用生成相机的精确四边形，流水线用图像标定恢复的四边形）。
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw

from .config import (
    BG_TOOL_RGB,
    BG_WORKPIECE_RGB,
    FRAME_H,
    FRAME_W,
    GRAIN_RGB,
    SIDE_FACE_A_RGB,
    SIDE_FACE_B_RGB,
    TOP_FACE_RGB,
    TOOL_H,
    TOOL_W,
)
from .calibration import PlaneConstraint
from .geometry import quad_map
from .model import Step
from .parser import expected_frame_count, frames_per_stroke
from .tool_art import render_tool_photo
from .trajectories import build_all_trajectories

# 固定斜投影相机：W 工件坐标（mm）-> 像素。AX/AY/AZ 为各轴每毫米像素向量。
CAMERA_AX = (1.55, 0.42)    # +X 板长：向右下
CAMERA_AY = (0.42, -1.18)    # +Y 板宽：向右上
CAMERA_AZ = (0.0, -0.72)     # +Z 法向（向上）：图像 v 减小
CAMERA_ORIGIN = (150.0, 296.0)

DIAG_XY = (0.7071067811865476, 0.7071067811865476, 0.0)


def _axis_dir(axis: str, sign: float = 1.0) -> tuple[tuple[float, float, float], str]:
    vec = [0.0, 0.0, 0.0]
    idx = {"X": 0, "Y": 1, "Z": 2}[axis]
    vec[idx] = sign
    label = f"沿 {'+' if sign > 0 else '-'}{axis} 轴"
    return tuple(vec), label  # type: ignore[return-value]


def _diag_dir() -> tuple[tuple[float, float, float], str]:
    return DIAG_XY, "斜向 (0.7071, 0.7071, 0)"


def build_step_specs(seed: int, *, force_core: bool = False,
                     board_length_mm: Optional[int] = None) -> list[dict[str, Any]]:
    """按种子构造 4..7 道工序的规格（与文本格式一一对应）。"""
    rng = np.random.default_rng(np.random.SeedSequence([int(seed) & 0xFFFFFFFF, 9137]))

    def cyc(lo: int, hi: int) -> int:
        return int(rng.integers(lo, hi + 1))

    def pick(values):
        return values[int(rng.integers(0, len(values)))]

    chisel_dir, chisel_label = _axis_dir("X", 1.0)
    saw_dir, saw_label = _axis_dir("X", 1.0)
    plane_dir, plane_label = _axis_dir("X", 1.0)
    sand_choice = pick([_axis_dir("X", 1.0), _axis_dir("Y", 1.0), _diag_dir()])
    sand_dir, sand_label = sand_choice

    core_chisel = {
        "verb": "榫眼开凿", "tool_id": "mortise_chisel", "tool_name": "榫凿",
        "part_text": "木料左端榫眼", "anchor": (0.10, 0.50),
        "direction_w": chisel_dir, "direction_text": chisel_label,
        "cycles": cyc(3, 5), "stroke_mm": float(pick([40, 48, 56])),
    }
    core_saw = {
        "verb": "锯切修边", "tool_id": "hand_saw", "tool_name": "手锯",
        "part_text": "木料板边锯缝", "anchor": (0.50, 0.08),
        "direction_w": saw_dir, "direction_text": saw_label,
        "cycles": cyc(3, 6), "stroke_mm": float(pick([70, 90, 110])),
    }
    # 刨削走全长：行程刻意超出平面可见范围，用于触发裁剪记录
    if board_length_mm is not None:
        plane_stroke = float(board_length_mm + int(pick([20, 30, 40])))
    else:
        plane_stroke = float(pick([220, 235, 250]))
    core_plane = {
        "verb": "刨削找平", "tool_id": "hand_plane", "tool_name": "木工刨",
        "part_text": "木料板面全长找平", "anchor": (0.06, 0.50),
        "direction_w": plane_dir, "direction_text": plane_label,
        "cycles": cyc(2, 4), "stroke_mm": plane_stroke,
    }
    core_sander = {
        "verb": "打磨收光", "tool_id": "sanding_block", "tool_name": "打磨块",
        "part_text": "木料板面打磨区", "anchor": (0.52, 0.52),
        "direction_w": sand_dir, "direction_text": sand_label,
        "cycles": cyc(3, 6), "stroke_mm": float(pick([60, 80, 100])),
    }

    specs = [core_chisel, core_saw, core_plane, core_sander]
    if force_core:
        return specs

    tail_dir = pick([_axis_dir("Y", -1.0), _diag_dir()])
    extra_pool = [
        {
            "slot": "front",
            "spec": {
                "verb": "划线定位", "tool_id": "marking_knife", "tool_name": "划线刀",
                "part_text": "木料端部榫位划线", "anchor": (0.10, 0.50),
                "direction_w": _axis_dir("X", 1.0)[0], "direction_text": _axis_dir("X", 1.0)[1],
                "cycles": cyc(1, 2), "stroke_mm": float(pick([60, 80, 90])),
            },
        },
        {
            "slot": "after_chisel",
            "spec": {
                "verb": "榫眼开凿", "tool_id": "mortise_chisel", "tool_name": "榫凿",
                "part_text": "木料右端榫眼", "anchor": (0.90, 0.50),
                "direction_w": _axis_dir("X", -1.0)[0], "direction_text": _axis_dir("X", -1.0)[1],
                "cycles": cyc(3, 5), "stroke_mm": float(pick([40, 48, 56])),
            },
        },
        {
            "slot": "tail",
            "spec": {
                "verb": "打磨收光", "tool_id": "sanding_block", "tool_name": "打磨块",
                "part_text": "木料板面细磨区", "anchor": (0.50, 0.50),
                "direction_w": tail_dir[0],
                "direction_text": tail_dir[1],
                "cycles": cyc(2, 4), "stroke_mm": float(pick([50, 70, 90])),
            },
        },
    ]
    extra_count = int(rng.integers(0, 4))  # 0..3 -> 总步数 4..7
    chosen_idx = rng.choice(len(extra_pool), size=extra_count, replace=False)
    chosen = {int(i) for i in chosen_idx}

    ordered: list[dict[str, Any]] = []
    if 0 in chosen:
        ordered.append(extra_pool[0]["spec"])
    ordered.append(core_chisel)
    if 1 in chosen:
        ordered.append(extra_pool[1]["spec"])
    ordered.extend([core_saw, core_plane, core_sander])
    if 2 in chosen:
        ordered.append(extra_pool[2]["spec"])
    return ordered


def build_camera(seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(np.random.SeedSequence([int(seed) & 0xFFFFFFFF, 4242]))
    origin = (
        CAMERA_ORIGIN[0] + float(rng.uniform(-14.0, 14.0)),
        CAMERA_ORIGIN[1] + float(rng.uniform(-10.0, 10.0)),
    )
    length_mm = int(rng.choice([220, 240, 260]))
    width_mm = int(rng.choice([100, 120, 140]))
    thickness_mm = 18
    return {
        "origin_px": [round(origin[0], 3), round(origin[1], 3)],
        "AX_px_per_mm": list(CAMERA_AX),
        "AY_px_per_mm": list(CAMERA_AY),
        "AZ_px_per_mm": list(CAMERA_AZ),
        "dims_mm": {"length_x": length_mm, "width_y": width_mm, "thickness_z": thickness_mm},
        "canvas": [FRAME_W, FRAME_H],
    }


def project_point(camera: dict[str, Any], x: float, y: float, z: float) -> tuple[float, float]:
    ox, oy = camera["origin_px"]
    ax = camera["AX_px_per_mm"]
    ay = camera["AY_px_per_mm"]
    az = camera["AZ_px_per_mm"]
    u = ox + x * ax[0] + y * ay[0] + z * az[0]
    v = oy + x * ax[1] + y * ay[1] + z * az[1]
    return (u, v)


def true_quad(camera: dict[str, Any]) -> list[list[float]]:
    d = camera["dims_mm"]
    L, W = d["length_x"], d["width_y"]
    return [
        list(project_point(camera, 0, 0, 0)),
        list(project_point(camera, L, 0, 0)),
        list(project_point(camera, L, W, 0)),
        list(project_point(camera, 0, W, 0)),
    ]


def true_bottom_quad(camera: dict[str, Any]) -> list[list[float]]:
    d = camera["dims_mm"]
    L, W, T = d["length_x"], d["width_y"], d["thickness_z"]
    return [
        list(project_point(camera, 0, 0, -T)),
        list(project_point(camera, L, 0, -T)),
        list(project_point(camera, L, W, -T)),
        list(project_point(camera, 0, W, -T)),
    ]


def render_workpiece_image(camera: dict[str, Any], quad: list[list[float]],
                           bottom: list[list[float]], seed: int, path: str) -> None:
    image = Image.new("RGB", (FRAME_W, FRAME_H), BG_WORKPIECE_RGB)
    draw = ImageDraw.Draw(image)
    q00, q10, q11, q01 = [tuple(p) for p in quad]
    b00, b10, b11, b01 = [tuple(p) for p in bottom]
    draw.polygon([q00, q10, b10, b00], fill=SIDE_FACE_A_RGB)
    draw.polygon([q10, q11, b11, b10], fill=SIDE_FACE_B_RGB)
    draw.polygon(quad, fill=TOP_FACE_RGB)

    grng = np.random.default_rng(np.random.SeedSequence([int(seed) & 0xFFFFFFFF, 6161]))
    for _ in range(16):
        t = float(grng.uniform(0.08, 0.92))
        p_a = quad_map(quad, 0.04, t)
        p_b = quad_map(quad, 0.96, min(0.98, max(0.02, t + float(grng.uniform(-0.012, 0.012)))))
        draw.line([p_a, p_b], fill=GRAIN_RGB, width=1)
    for _ in range(3):
        s = float(grng.uniform(0.2, 0.8))
        t = float(grng.uniform(0.2, 0.8))
        cx, cy = quad_map(quad, s, t)
        draw.ellipse([cx - 11, cy - 4, cx + 11, cy + 4], fill=(190, 150, 96))
    draw.line(quad + [quad[0]], fill=(122, 86, 50), width=2)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    image.save(path, format="PNG")


def render_process_text(seed: int, specs: list[dict[str, Any]], camera: dict[str, Any]) -> str:
    d = camera["dims_mm"]
    lines = [
        f"# 木作工序确定性样本（seed={seed}，由 woodcraft.generator 按固定种子生成）",
        "# 配套 workpiece.png、tools/ 与 truth.json；不依赖外部数据集、在线服务或预训练权重。",
        f"工件：实木木板，长 {d['length_x']} mm，宽 {d['width_y']} mm，厚 {d['thickness_z']} mm；"
        "接触面为工件坐标系上表面（Z=0，法向 +Z）。",
        "工序步骤（按书写顺序编号，每行一道工序；循环含工作行程与空程返回）：",
    ]
    for no, spec in enumerate(specs, start=1):
        s, t = spec["anchor"]
        lines.append(
            f"{no}. 动作：{spec['verb']}；工具：{spec['tool_name']}；"
            f"部位：{spec['part_text']}（锚点 s={s:.2f},t={t:.2f}）；"
            f"主方向：{spec['direction_text']}；循环次数：{spec['cycles']}；"
            f"单次行程：{spec['stroke_mm']:g} mm。"
        )
    return "\n".join(lines) + "\n"


def _spec_to_step(no: int, spec: dict[str, Any]) -> Step:
    f_stroke = frames_per_stroke(float(spec["stroke_mm"]))
    return Step(
        step_no=no, declared_no=no, line_no=0, raw_text="",
        verb=spec["verb"], tool_id=spec["tool_id"], tool_name=spec["tool_name"],
        part_text=spec["part_text"], anchor=tuple(spec["anchor"]),
        anchor_source="text", direction_w=tuple(spec["direction_w"]),
        direction_label=spec["direction_text"], cycles=int(spec["cycles"]),
        stroke_mm=float(spec["stroke_mm"]),
        frames_per_stroke=f_stroke,
        expected_frames=expected_frame_count(int(spec["cycles"]), float(spec["stroke_mm"])),
    )


def generate_sample(seed: int, out_dir: str, *, force_core: bool = False) -> dict[str, Any]:
    """生成一个完整确定性样本并落盘，返回 truth 字典。"""
    os.makedirs(out_dir, exist_ok=True)
    tools_dir = os.path.join(out_dir, "tools")
    os.makedirs(tools_dir, exist_ok=True)

    camera = build_camera(seed)
    specs = build_step_specs(
        seed, force_core=force_core, board_length_mm=camera["dims_mm"]["length_x"]
    )

    text = render_process_text(seed, specs, camera)
    text_path = os.path.join(out_dir, "process.txt")
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write(text)

    quad = true_quad(camera)
    bottom = true_bottom_quad(camera)
    wp_path = os.path.join(out_dir, "workpiece.png")
    render_workpiece_image(camera, quad, bottom, seed, wp_path)

    # 工具照片（每种工具一张，角度由种子决定）
    tool_truth: dict[str, Any] = {}
    tool_rng = np.random.default_rng(np.random.SeedSequence([int(seed) & 0xFFFFFFFF, 7001]))
    used_tool_ids = []
    for spec in specs:
        if spec["tool_id"] not in used_tool_ids:
            used_tool_ids.append(spec["tool_id"])
    for tool_id in used_tool_ids:
        angle = float(tool_rng.uniform(-0.6, 0.6))
        image, tip, scale = render_tool_photo(tool_id, angle, BG_TOOL_RGB, TOOL_W, TOOL_H)
        rel_path = os.path.join("tools", f"tool_{tool_id}.png")
        image.save(os.path.join(out_dir, rel_path), format="PNG")
        tool_truth[tool_id] = {
            "image": rel_path,
            "photo_size": [TOOL_W, TOOL_H],
            "photo_angle_rad": round(angle, 6),
            "photo_scale": round(float(scale), 6),
            "endpoint_px": [round(tip[0], 3), round(tip[1], 3)],
        }

    # 真值轨迹：用精确相机四边形构造 PlaneConstraint，复用流水线轨迹函数
    dims = camera["dims_mm"]
    plane_truth = PlaneConstraint(
        quad_px=quad,
        board_mm=(dims["length_x"], dims["width_y"], dims["thickness_z"]),
        ax_px_per_mm=tuple(camera["AX_px_per_mm"]),  # type: ignore[arg-type]
        ay_px_per_mm=tuple(camera["AY_px_per_mm"]),  # type: ignore[arg-type]
        normal_projection_px=[0.0, -1.0],
        thickness_shift_px=[0.0, round(abs(camera["AZ_px_per_mm"][1]) * dims["thickness_z"], 3)],
        fit_diagnostics={"source": "generator_ground_truth"},
    )
    steps = [_spec_to_step(no, spec) for no, spec in enumerate(specs, start=1)]
    trajs = build_all_trajectories(steps, plane_truth)

    truth_steps = []
    for step, traj, spec in zip(steps, trajs, specs):
        td = traj.to_dict()
        truth_steps.append({
            "step_no": step.step_no,
            "tool_id": step.tool_id,
            "tool_name": step.tool_name,
            "verb": step.verb,
            "part_text": step.part_text,
            "anchor": list(spec["anchor"]),
            "direction_w": list(spec["direction_w"]),
            "direction_label": spec["direction_text"],
            "cycles": step.cycles,
            "stroke_mm": step.stroke_mm,
            "frames_per_stroke": step.frames_per_stroke,
            "expected_frames": step.expected_frames,
            "frame_start": step.frame_start,
            "frame_end": step.frame_end,
            **{k: td[k] for k in (
                "start_px", "direction_img_unit", "dir_scale_px_per_mm",
                "stroke_required_px", "travel_max_px", "stroke_effective_px",
                "crop_px", "crop_mm", "crop_record", "keyframes",
            )},
        })

    total_frames = sum(s.expected_frames for s in steps)
    truth = {
        "sample_id": f"sample_seed_{seed}",
        "seed": int(seed),
        "generator": "woodcraft.generator.generate_sample",
        "text_file": "process.txt",
        "workpiece_image": "workpiece.png",
        "camera": camera,
        "workpiece": {
            "dims_mm": dims,
            "plane_normal_w": [0.0, 0.0, 1.0],
            "plane_equation_w": "0*x + 0*y + 1*z + 0 = 0",
            "quad_px": [[round(v, 3) for v in p] for p in quad],
            "bottom_quad_px": [[round(v, 3) for v in p] for p in bottom],
        },
        "tools": tool_truth,
        "steps": truth_steps,
        "total_frames": total_frames,
        "expected_coverage": {
            "status": "all_covered",
            "table_order": list(range(1, len(steps) + 1)),
            "actual_interval_order": list(range(1, len(steps) + 1)),
            "missing_steps": [],
            "out_of_order_steps": [],
        },
        "expected_evaluation": {"tolerance_px": 10.0, "all_steps_within_tolerance": True},
    }
    truth_path = os.path.join(out_dir, "truth.json")
    with open(truth_path, "w", encoding="utf-8") as handle:
        json.dump(truth, handle, ensure_ascii=False, indent=2)
    return truth


def load_truth(sample_dir: str) -> dict[str, Any]:
    with open(os.path.join(sample_dir, "truth.json"), "r", encoding="utf-8") as handle:
        return json.load(handle)

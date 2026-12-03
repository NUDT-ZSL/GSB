"""生成流水线：投影基准 -> 光学条件 -> 潜变量渲染 -> 逐帧核验 -> 导出。"""

from __future__ import annotations

import json
import os

import numpy as np

from .camera import CameraModel, default_camera
from .config import JOINTS, RunConfig
from .generator import GestureSample, generate_sample, inject_degradation
from .localize import relocate_joints
from .optics import compare_optics, condition_intensity, reference_intensity
from .renderer import evolve_latents, render_frame, write_png


def compute_baseline(
    sample: GestureSample, camera: CameraModel, config: RunConfig
) -> list:
    """业务要求 1：把逐关节轨迹投影为逐帧屏幕坐标基准。"""
    screen, depth = camera.project(sample.trajectory)  # (frames, joints, 2)
    baseline = []
    for f in range(config.frames):
        joints = []
        for j, name in enumerate(JOINTS):
            x, y = float(screen[f, j, 0]), float(screen[f, j, 1])
            in_frame = bool(
                np.isfinite(x)
                and np.isfinite(y)
                and 0.0 <= x < config.width
                and 0.0 <= y < config.height
                and depth[f, j] > 0
            )
            joints.append(
                {
                    "joint": name,
                    "screen_x": x,
                    "screen_y": y,
                    "depth": float(depth[f, j]),
                    "in_frame": in_frame,
                }
            )
        baseline.append({"frame": f, "joints": joints})
    return baseline


def check_smoothness(baseline: list, config: RunConfig) -> list:
    """业务要求 3：相邻帧关节屏幕位移须落在平滑阈值内。"""
    violations = []
    for f in range(1, len(baseline)):
        for j, name in enumerate(JOINTS):
            prev, cur = baseline[f - 1]["joints"][j], baseline[f]["joints"][j]
            if not (prev["in_frame"] and cur["in_frame"]):
                continue
            disp = float(
                np.hypot(
                    cur["screen_x"] - prev["screen_x"],
                    cur["screen_y"] - prev["screen_y"],
                )
            )
            if disp > config.smooth_threshold:
                violations.append({"frame": f, "joint": name, "displacement": disp})
    return violations


def check_optics_monotonicity() -> dict:
    """业务要求 2：同距离处衰减与散射强度随浑浊度单调变化。"""
    taus = np.linspace(0.0, 5.0, 26)
    dist = np.full_like(taus, 2.0)
    light = np.ones_like(taus)
    cond = condition_intensity(taus, dist, light)
    atten_diff = np.diff(cond["attenuation"], axis=0)  # 应全部 <= 0
    scatter_diff = np.diff(cond["backscatter"], axis=0)  # 应全部 >= 0
    return {
        "attenuation_monotonic_decreasing": bool(np.all(atten_diff <= 1e-12)),
        "backscatter_monotonic_increasing": bool(np.all(scatter_diff >= -1e-12)),
    }


def run_pipeline(
    config: RunConfig,
    out_dir: str,
    sample: GestureSample | None = None,
    camera: CameraModel | None = None,
    degrade: str | None = None,
    write_frames: bool = True,
) -> dict:
    """执行完整生成与核验流程，返回核验清单字典。"""
    config.validate()
    camera = camera or default_camera(config.seed, config.width, config.height)
    sample = sample or generate_sample(config)
    if degrade:
        sample = inject_degradation(sample, degrade, config)
    sample.validate(config)
    config.gesture = sample.gesture

    os.makedirs(out_dir, exist_ok=True)
    frames_dir = os.path.join(out_dir, "frames")
    if write_frames:
        os.makedirs(frames_dir, exist_ok=True)

    baseline = compute_baseline(sample, camera, config)
    cond = condition_intensity(sample.turbidity, sample.distance, sample.light)
    ref = reference_intensity(sample.turbidity, sample.distance, sample.light)

    latents = evolve_latents(config.seed, config.frames, config.latent_dim)

    joint_records = []
    deviation_alerts = []
    visibility_alerts = []
    frame_paths = []
    pixels_for_return = [] if not write_frames else None

    for f in range(config.frames):
        joints_screen = np.array(
            [[j["screen_x"], j["screen_y"]] for j in baseline[f]["joints"]]
        )
        in_frame = np.array([j["in_frame"] for j in baseline[f]["joints"]])
        optics_row = {
            "attenuation": cond["attenuation"][f],
            "backscatter": cond["backscatter"][f],
            "light": sample.light[f],
            "distance": sample.distance[f],
        }
        pixels = render_frame(
            latents[f],
            optics_row,
            joints_screen,
            in_frame,
            config.width,
            config.height,
            config.seed,
            f,
        )
        frame_path = os.path.join(frames_dir, f"frame_{f:04d}.png")
        if write_frames:
            write_png(frame_path, pixels)
            frame_paths.append(frame_path)
        else:
            pixels_for_return.append(pixels)
            frame_paths.append(frame_path)

        # 业务要求 4：重新定位关节并与投影基准比对
        detected = relocate_joints(pixels, joints_screen, in_frame)
        visibility = float(cond["visibility"][f])
        for j, name in enumerate(JOINTS):
            base = baseline[f]["joints"][j]
            det = detected[j]
            deviation = None
            if det["detected"]:
                deviation = float(
                    np.hypot(
                        det["detected_screen_x"] - base["screen_x"],
                        det["detected_screen_y"] - base["screen_y"],
                    )
                )
                if deviation > config.deviation_threshold:
                    deviation_alerts.append(
                        {
                            "frame": f,
                            "joint": name,
                            "gesture": sample.gesture,
                            "deviation": deviation,
                        }
                    )
            record = {
                "frame": f,
                "gesture": sample.gesture,
                "joint": name,
                # 与投影基准一致的字段名
                "screen_x": base["screen_x"],
                "screen_y": base["screen_y"],
                "in_frame": base["in_frame"],
                "detected": det["detected"],
                "detected_screen_x": det["detected_screen_x"],
                "detected_screen_y": det["detected_screen_y"],
                "deviation": deviation,
                "visibility": visibility,
                "visibility_ok": visibility >= config.visibility_threshold,
                "turbidity": float(sample.turbidity[f]),
                "attenuation": cond["attenuation"][f].tolist(),
                "backscatter": cond["backscatter"][f].tolist(),
                "distance": float(sample.distance[f]),
                "frame_path": frame_path,
            }
            joint_records.append(record)

        # 业务要求 5：可见度不足（手势被淹没）帧
        if visibility < config.visibility_threshold:
            visibility_alerts.append(
                {
                    "frame": f,
                    "gesture": sample.gesture,
                    "turbidity": float(sample.turbidity[f]),
                    "attenuation": cond["attenuation"][f].tolist(),
                    "distance": float(sample.distance[f]),
                    "visibility": visibility,
                }
            )

    # 业务要求 7：独立参考公式核对
    optics_violations = compare_optics(cond, ref, config.optics_rel_tol)
    max_rel_dev = 0.0
    for key in ("attenuation", "backscatter", "intensity"):
        denom = np.maximum(np.abs(ref[key]), 1e-12)
        max_rel_dev = max(
            max_rel_dev, float(np.max(np.abs(cond[key] - ref[key]) / denom))
        )
    smoothness_violations = check_smoothness(baseline, config)
    monotonicity = check_optics_monotonicity()

    checklist = {
        "seed": config.seed,
        "gesture": sample.gesture,
        "frames": config.frames,
        "resolution": [config.width, config.height],
        "turbidity_base": config.turbidity,
        "checks": {
            "input_validation": {"passed": True},
            "optics_monotonicity": {
                "passed": all(monotonicity.values()),
                **monotonicity,
            },
            "smoothness": {
                "passed": len(smoothness_violations) == 0,
                "threshold_px": config.smooth_threshold,
                "violations": smoothness_violations,
            },
            "joint_deviation": {
                "passed": len(deviation_alerts) == 0,
                "threshold_px": config.deviation_threshold,
                "alert_count": len(deviation_alerts),
                "alerts": deviation_alerts,
            },
            "visibility": {
                "passed": True,
                "threshold": config.visibility_threshold,
                "insufficient_count": len(visibility_alerts),
                "insufficient_frames": visibility_alerts,
            },
            "optics_reference": {
                "passed": len(optics_violations) == 0,
                "rel_tol": config.optics_rel_tol,
                "max_relative_deviation": max_rel_dev,
                "violations": optics_violations,
            },
        },
    }

    _write_json(os.path.join(out_dir, "config.json"), config.to_dict())
    _write_json(os.path.join(out_dir, "camera.json"), camera.to_dict())
    _write_json(os.path.join(out_dir, "projection_baseline.json"), baseline)
    _write_json(os.path.join(out_dir, "checklist.json"), checklist)
    # 业务要求 2/3：逐帧生成条件向量（光学强度 + 潜变量）
    _write_json(
        os.path.join(out_dir, "conditions.json"),
        [
            {
                "frame": f,
                "turbidity": float(sample.turbidity[f]),
                "light": float(sample.light[f]),
                "distance": float(sample.distance[f]),
                "attenuation": cond["attenuation"][f].tolist(),
                "backscatter": cond["backscatter"][f].tolist(),
                "intensity": cond["intensity"][f].tolist(),
                "visibility": float(cond["visibility"][f]),
                "latent": latents[f].tolist(),
            }
            for f in range(config.frames)
        ],
    )
    _write_json(
        os.path.join(out_dir, "clip_manifest.json"),
        {
            "gesture": sample.gesture,
            "frames": config.frames,
            "resolution": [config.width, config.height],
            "frame_paths": frame_paths,
        },
    )
    with open(os.path.join(out_dir, "joints.jsonl"), "w", encoding="utf-8") as fh:
        for rec in joint_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    np.savez_compressed(
        os.path.join(out_dir, "latents.npz"),
        latents=latents,
        turbidity=sample.turbidity,
        light=sample.light,
        distance=sample.distance,
    )
    result = {"checklist": checklist, "records": joint_records, "latents": latents}
    if pixels_for_return is not None:
        result["pixels"] = pixels_for_return
    return result


def _write_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)

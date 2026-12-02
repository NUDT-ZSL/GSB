"""确定性红外夜间连拍生成器。

固定 :class:`~irburst.config.GeneratorConfig` 的种子后，重复调用会产出
逐字节相同的灰度 PNG 与真值样本（JSON + 轮廓掩码 PNG）。所有随机数都
来自同一个 ``numpy.random.default_rng(seed)``，调用顺序固定。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

from .config import GeneratorConfig
from .utils import save_png, to_uint8, write_json, sha256_array


@dataclass(frozen=True)
class FrameTruth:
    frame_id: str
    event_id: str
    camera_id: str
    tick: int
    index_in_event: int
    # 相机微抖全局位移真值（相位相关核对目标），像素
    global_shift_y: float
    global_shift_x: float
    # 兽类质心在参考帧（首帧）坐标系下的位置
    animal_cy_ref: float
    animal_cx_ref: float
    # 兽类相对首帧的解析整数位移真值
    shift_y: int
    shift_x: int
    defocus: float
    motion_blur_steps: int

    def to_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "event_id": self.event_id,
            "camera_id": self.camera_id,
            "tick": self.tick,
            "index_in_event": self.index_in_event,
            "global_shift_y": round(self.global_shift_y, 6),
            "global_shift_x": round(self.global_shift_x, 6),
            "animal_cy_ref": round(self.animal_cy_ref, 6),
            "animal_cx_ref": round(self.animal_cx_ref, 6),
            "shift_y": self.shift_y,
            "shift_x": self.shift_x,
            "defocus": round(self.defocus, 6),
            "motion_blur_steps": self.motion_blur_steps,
        }


def _build_background(cfg: GeneratorConfig, rng: np.random.Generator) -> np.ndarray:
    """细尺度、与暗角低频带分离的地面纹理（含灌木/土坡等静态结构）。"""
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    background = (
        cfg.base_level
        + 0.08 * np.sin(xx / 6.0)
        + 0.06 * np.cos(yy / 5.0)
        + 0.04 * np.sin((xx + yy) / 9.0)
    )
    # 几块静态亮斑/暗斑，位置由种子确定但跨帧不变
    for _ in range(6):
        cy = rng.uniform(10, cfg.height - 10)
        cx = rng.uniform(10, cfg.width - 10)
        ry = rng.uniform(3, 7)
        rx = rng.uniform(4, 9)
        amp = rng.uniform(-0.08, 0.08)
        background += amp * np.exp(
            -(((yy - cy) / ry) ** 2 + ((xx - cx) / rx) ** 2)
        )
    return np.clip(background, 0.05, 0.95)


def vignette_gain(cfg: GeneratorConfig) -> np.ndarray:
    """偏心径向暗角增益场真值（均值归一化为 1）。"""
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    xn = (xx - cfg.width / 2.0) / (cfg.width / 2.0)
    yn = (yy - cfg.height / 2.0) / (cfg.height / 2.0)
    r2 = (xn - cfg.vignette_center_x) ** 2 + (yn - cfg.vignette_center_y) ** 2
    gain = 1.0 - cfg.vignette_strength * r2
    return gain / gain.mean()


def _ellipse(canvas: np.ndarray, cy: float, cx: float,
             ry: float, rx: float) -> np.ndarray:
    yy, xx = np.mgrid[0:canvas.shape[0], 0:canvas.shape[1]].astype(np.float64)
    return ((yy - cy) / ry) ** 2 + ((xx - cx) / rx) ** 2 <= 1.0


def animal_contour(cfg: GeneratorConfig, cy: float, cx: float,
                   facing: int) -> np.ndarray:
    """解析兽类轮廓：椭圆身体 + 圆头 + 两只足迹，全部为确定性几何。"""
    mask = np.zeros((cfg.height, cfg.width), dtype=bool)
    mask |= _ellipse(mask, cy, cx, 7.0, 12.0)
    head_x = cx + facing * 11.0
    mask |= _ellipse(mask, cy - 1.0, head_x, 4.5, 4.5)
    # 两只前足印记，帮助巡护员判断朝向
    mask |= _ellipse(mask, cy + 7.0, head_x - facing * 3.0, 2.2, 2.6)
    mask |= _ellipse(mask, cy + 7.0, head_x + facing * 3.0, 2.2, 2.6)
    return mask


def _defocus_blur(scene: np.ndarray, sigma: float) -> np.ndarray:
    from .utils import gaussian_blur
    return gaussian_blur(scene, sigma)


def generate_dataset(output_dir: str,
                     cfg: GeneratorConfig | None = None) -> dict:
    """生成完整连拍数据集与真值样本，返回清单字典。"""
    cfg = cfg or GeneratorConfig()
    rng = np.random.default_rng(cfg.seed)
    frames_dir = os.path.join(output_dir, "frames")
    truth_dir = os.path.join(output_dir, "truth")
    mask_dir = os.path.join(truth_dir, "masks")
    os.makedirs(frames_dir, exist_ok=True)
    os.makedirs(mask_dir, exist_ok=True)

    background = _build_background(cfg, rng)
    gain = vignette_gain(cfg)
    # 传感器固定模式噪声：随场景一起平移（不锁定相关峰到原点），
    # 背景板与所有连拍帧共享同一实现，保证配准可对齐。
    pattern_noise = rng.normal(0.0, cfg.pattern_sigma, background.shape)
    frame_records: list[dict] = []
    truth_records: list[dict] = []
    plate_paths: dict[str, str] = {}

    for event_index, (camera_id, start_tick, x0, y0, dx, dy) in enumerate(cfg.events):
        event_id = f"EV{event_index + 1:02d}"
        facing = 1 if dx >= 0 else -1

        # 无兽类静态背景板：背景 + 固定模式噪声 + 暗角，作为配准基准。
        plate = np.clip(
            (background + pattern_noise) * gain * cfg.gain_level,
            0.0, 1.0,
        )
        plate_path = os.path.join(frames_dir, f"{event_id}_plate.png")
        save_png(plate_path, to_uint8(plate))
        plate_paths[event_id] = os.path.relpath(plate_path, output_dir)

        for frame_index in range(cfg.frames_per_event):
            frame_id = f"{event_id}_F{frame_index:02d}"
            jitter_y, jitter_x = cfg.jitter[frame_index]
            # 兽类在参考帧坐标系下的位置与位移真值
            cx_ref = x0 + dx * frame_index
            cy_ref = y0 + dy * frame_index
            shift_x = dx * frame_index
            shift_y = dy * frame_index

            # 世界坐标系（无相机抖动）下：运动拖影沿本帧位移方向做子步叠加
            blur_steps = max(2, int(round(abs(dx) / 4.0)) + 2)
            scene = background.copy()
            for sub in range(blur_steps):
                frac = sub / max(1, blur_steps - 1)
                sub_cx = x0 + dx * (frame_index - 1.0 + frac)
                sub_cy = y0 + dy * (frame_index - 1.0 + frac)
                contour = animal_contour(cfg, sub_cy, sub_cx, facing)
                scene[contour] = cfg.animal_gray
            # 当前位置的清晰解析轮廓再叠一次，保证最清晰帧可被选出
            sharp_contour = animal_contour(cfg, cy_ref, cx_ref, facing)
            scene[sharp_contour] = cfg.animal_gray
            scene = _defocus_blur(scene, cfg.defocus[frame_index])

            # 相机微抖只做有界整数平移；背景本身固定，兽类在固定背景上独立
            # 行走。固定模式噪声随整幅场景一起平移，相位相关负责估计/补偿
            # 该微抖，兽类运动留给残差掩码。
            from .utils import warp_translate
            scene = warp_translate(scene, float(jitter_y), float(jitter_x))
            # 固定模式噪声随场景平移后，再叠加偏心暗角与逐帧热噪声
            shifted_pattern = warp_translate(
                pattern_noise, float(jitter_y), float(jitter_x))
            raw = (scene + shifted_pattern) * gain * cfg.gain_level
            thermal = rng.normal(0.0, cfg.thermal_sigma, raw.shape)
            raw = np.clip(raw + thermal, 0.0, 1.0)
            raw_u8 = to_uint8(raw)

            frame_path = os.path.join(frames_dir, f"{frame_id}.png")
            save_png(frame_path, raw_u8)

            # 真值轮廓：参考帧坐标系下的解析轮廓（含本帧位置），单独落盘
            truth_contour = animal_contour(cfg, cy_ref, cx_ref, facing)
            mask_path = os.path.join(mask_dir, f"{frame_id}_mask.png")
            save_png(mask_path, truth_contour.astype(np.uint8) * 255)

            truth = FrameTruth(
                frame_id=frame_id, event_id=event_id, camera_id=camera_id,
                tick=start_tick + cfg.tick_step * frame_index,
                index_in_event=frame_index,
                global_shift_y=float(jitter_y),
                global_shift_x=float(jitter_x),
                animal_cy_ref=float(cy_ref), animal_cx_ref=float(cx_ref),
                shift_y=int(shift_y), shift_x=int(shift_x),
                defocus=float(cfg.defocus[frame_index]),
                motion_blur_steps=int(blur_steps),
            )
            record = truth.to_dict()
            record.update({
                "frame_png": os.path.relpath(frame_path, output_dir),
                "mask_png": os.path.relpath(mask_path, output_dir),
                "frame_sha256": sha256_array(raw_u8),
            })
            truth_records.append(record)
            frame_records.append(record)

    manifest = {
        "schema": "irburst.truth.v1",
        "seed": cfg.seed,
        "height": cfg.height,
        "width": cfg.width,
        "gain_peak": round(float(gain.max()), 6),
        "gain_mean": round(float(gain.mean()), 6),
        "gain_level": cfg.gain_level,
        "thermal_sigma": cfg.thermal_sigma,
        "vignette": {
            "center_x": cfg.vignette_center_x,
            "center_y": cfg.vignette_center_y,
            "strength": cfg.vignette_strength,
        },
        "background_plates": plate_paths,
        "frames": truth_records,
    }
    write_json(os.path.join(truth_dir, "truth_manifest.json"), manifest)
    return manifest

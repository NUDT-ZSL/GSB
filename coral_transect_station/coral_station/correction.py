"""施加增益与散射基线完成颜色恢复，并核验中性色板收敛与通道顺序。"""

from __future__ import annotations

import numpy as np

from .config import Config, ProjectPaths
from .utils import load_json, load_rgb01, save_rgb_png


def _box_slices(box: list[int]) -> tuple[slice, slice]:
    x, y, w, h = box
    return slice(y, y + h), slice(x, x + w)


def correct_image(raw: np.ndarray, baseline: np.ndarray, gain: np.ndarray) -> np.ndarray:
    """先扣除背向散射基线，再乘通道增益（负值截断为 0，饱和由保存阶段截断）。"""
    restored = (raw - baseline[None, None, :]) * gain[None, None, :]
    return np.clip(restored, 0.0, 1.0)


def correct_all(cfg: Config, paths: ProjectPaths, validation: dict,
                parameters: dict, recompute_quads: set[str] | None = None) -> dict:
    neutral_annotations = load_json(paths.neutral_json)
    checks: dict[str, dict] = {}
    recompute_quads = set(recompute_quads or [])

    for record in validation["quadrats"]:
        qid = record["quad_id"]
        if not record["valid"]:
            checks[qid] = {"quad_id": qid, "valid": False,
                           "issues": record["issues"]}
            continue
        detail = parameters[qid]
        if qid in recompute_quads or not paths.quad_cache_npy(qid).exists():
            raw = load_rgb01(paths.raw_png(qid))
            baseline = np.asarray(detail["baseline"], dtype=np.float64)
            gain = np.asarray(detail["gain"], dtype=np.float64)
            corrected = correct_image(raw, baseline, gain)
            np.save(paths.quad_cache_npy(qid), corrected)
            save_rgb_png(paths.corrected_png(qid), corrected, bits=cfg.output_bits)
        else:
            corrected = np.load(paths.quad_cache_npy(qid))
        raw = load_rgb01(paths.raw_png(qid))

        box = neutral_annotations[qid]["box_xywh"]
        before = raw[_box_slices(box)].reshape(-1, 3).mean(axis=0)
        after = corrected[_box_slices(box)].reshape(-1, 3).mean(axis=0)
        before_spread = float(before.max() - before.min())
        after_spread = float(after.max() - after.min())
        clamped = bool(detail.get("clamp_flags"))
        order_before = np.argsort(before).tolist()
        order_after = np.argsort(after).tolist()
        # 中性板真值三通道反射率相等。通道顺序混叠定义为：未限幅样方校正后
        # 仍出现超过 3 个码值的通道倒置（池化 LS 的量化残差小于该门限）。
        alias_tolerance = 5.0 / cfg.max_value
        channel_aliased = bool(
            (not clamped)
            and order_before != order_after
            and float(np.abs(np.diff(np.sort(after))).max()) > alias_tolerance)
        checks[qid] = {
            "quad_id": qid,
            "valid": True,
            "depth_bin": record["depth_bin"],
            "clamped": clamped,
            "neutral_mean_before": before.tolist(),
            "neutral_mean_after": after.tolist(),
            "neutral_spread_before": before_spread,
            "neutral_spread_after": after_spread,
            "spread_narrowed": after_spread < before_spread,
            "channel_order_before": order_before,
            "channel_order_after": order_after,
            "channel_order_aliased": channel_aliased,
            "channel_order_alias_tolerance": alias_tolerance,
            "saturated_pixel_fraction": float(
                np.mean(np.any(corrected >= 1.0, axis=2))),
        }

    summary = {
        "checks": checks,
        "all_valid_narrowed": all(
            item["spread_narrowed"] for item in checks.values() if item["valid"]),
        "aliased_quadrats": [
            qid for qid, item in checks.items()
            if item.get("valid") and item["channel_order_aliased"]],
        "not_narrowed_quadrats": [
            qid for qid, item in checks.items()
            if item.get("valid") and not item["spread_narrowed"]],
    }
    from .utils import dump_json
    dump_json(paths.correction_check_json, summary)
    return summary

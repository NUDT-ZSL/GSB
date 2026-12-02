"""本地确定性样本生成器。

产出一个样本包目录：
    sample.npz      全部整数矩阵与真值数组
    manifest.json   通道标识、位深、几何对齐、区域坐标、真值声明

物理模型（与估计/解混模块严格对应）::

    y_c[p] = dark_c + sum_k A[c, k] * x_k[p] + n_c[p]
    A      = diag(gain) @ T
    T      非负、行和为 1，对角占优，非对角为非对称泄漏

同一 seed 下仅 ``leak_strength`` 不同的阶梯样本共享完全相同的场景、
噪声实现与色卡反射率，从而把分级变化干净地归因于泄漏强度。
"""

from __future__ import annotations

import json
import os
from typing import Any

import numpy as np

from .imaging import (
    gaussian_blur2d,
    label_components,
    segment_masks,
    shift_array,
)


SAMPLE_SCHEMA = "tunnel-scan-sample/v1"


def build_crosstalk_matrix(n_channels: int, leak_strength: float, seed: int,
                           distance_power: float = 1.4) -> np.ndarray:
    """构造非负、行和归一、带非对称相邻泄漏的真实串扰矩阵 T。"""
    rng = np.random.default_rng(seed + 100)
    raw = rng.random((n_channels, n_channels))
    np.fill_diagonal(raw, 0.0)
    for c in range(n_channels):
        for k in range(n_channels):
            if c != k:
                raw[c, k] /= abs(c - k) ** distance_power
    off_rowsum = raw.sum(axis=1, keepdims=True)
    off = raw / np.where(off_rowsum > 0, off_rowsum, 1.0)
    diagonal = max(1.0 - leak_strength, 1e-6)
    matrix = np.eye(n_channels) * diagonal + off * leak_strength
    matrix = matrix / matrix.sum(axis=1, keepdims=True)
    return matrix


def _native(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, dict):
        return {k: _native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_native(v) for v in value]
    return value


def _build_scene(cfg: dict):
    sample_cfg = cfg["sample"]
    h, w = (int(v) for v in sample_cfg["shape"])
    channels = sample_cfg["channels"]
    c_count = len(channels)
    seed = int(cfg["seed"])
    max_value = int(2 ** int(sample_cfg["bit_depth"]) - 1)

    rng_scene = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]

    shading = gaussian_blur2d(rng_scene.normal(0.0, 1.0, (h, w)), 12.0) * 260.0
    illumination_gradient = 120.0 * (xx / w - 0.5) + 90.0 * (yy / h - 0.5)
    tex_shared = gaussian_blur2d(rng_scene.normal(0.0, 1.0, (h, w)), 1.2) * 34.0

    spec = np.array([float(ch["spec_albedo"]) for ch in channels])
    concrete_level = float(sample_cfg["concrete_level"])
    clean_signal = np.zeros((c_count, h, w), dtype=float)
    for c in range(c_count):
        tex_independent = gaussian_blur2d(
            rng_scene.normal(0.0, 1.0, (h, w)), 0.9) * 26.0
        clean_signal[c] = (
            concrete_level * spec[c]
            + shading * spec[c]
            + illumination_gradient * spec[c]
            + tex_shared * (0.6 + 0.4 * spec[c])
            + tex_independent
        )

    # 裂缝折线（种子驱动的随机游走，自上而下贯穿画面中部）
    crack_rng = np.random.default_rng(seed + 7)
    n_segments = int(sample_cfg["crack_segments"])
    n_anchors = n_segments + 1
    anchor_y = np.linspace(-8.0, h + 8.0, n_anchors)
    anchor_x = float(w) * 0.52 + np.cumsum(crack_rng.normal(0.0, 12.0, n_anchors))
    anchor_x = (
        anchor_x - np.linspace(anchor_x[0], anchor_x[-1], n_anchors)
        + np.linspace(w * 0.47, w * 0.53, n_anchors)
    )
    polyline = [[float(anchor_y[i]), float(anchor_x[i])] for i in range(n_anchors)]

    seg_masks = segment_masks(
        polyline, h, w,
        core_radius=float(sample_cfg["crack_core_radius_px"]),
        band_radius=float(sample_cfg["edge_band_radius_px"]),
    )
    crack_core = np.zeros((h, w), dtype=bool)
    edge_band = np.zeros((h, w), dtype=bool)
    for core, band, _bbox in seg_masks:
        crack_core |= core
        edge_band |= band

    # 渗水渍：裂缝中段附近若干高斯斑块取并集
    water_rng = np.random.default_rng(seed + 11)
    water_field = np.zeros((h, w), dtype=float)
    for _ in range(4):
        cy = h * 0.42 + water_rng.uniform(-26.0, 26.0)
        cx = w * 0.5 + water_rng.uniform(-40.0, 40.0)
        radius = water_rng.uniform(15.0, 32.0)
        blob = np.exp(-(((yy - cy) ** 2 + (xx - cx) ** 2)
                        / (2.0 * (radius * 0.55) ** 2)))
        water_field = np.maximum(water_field, blob)
    water_field = gaussian_blur2d(water_field, 2.0)
    water_mask = water_field > 0.35

    crack_depth = np.array([float(ch["crack_depth"]) for ch in channels])
    water_depth = np.array([float(ch["water_depth"]) for ch in channels])
    water_amplitude = float(sample_cfg["water_amplitude"])
    for c in range(c_count):
        clean_signal[c] -= crack_depth[c] * crack_core
        clean_signal[c] -= water_depth[c] * water_field * water_amplitude

    clean_signal = np.clip(clean_signal, 0.0, float(max_value))

    noise_sigma = np.array([float(ch["noise_sigma"]) for ch in channels])
    clean_rng = np.random.default_rng(seed + 303)
    clean = np.clip(
        np.round(clean_signal
                 + clean_rng.normal(0.0, 1.0, (c_count, h, w))
                 * noise_sigma[:, None, None]),
        0, max_value,
    ).astype(np.uint16)

    # 平坦区标记（角落三块混凝土区域，与裂缝/水渍严格分离）
    flat_bboxes = [
        [int(h * 0.05), int(w * 0.05), int(h * 0.24), int(w * 0.26)],
        [int(h * 0.05), int(w * 0.74), int(h * 0.24), int(w * 0.95)],
        [int(h * 0.76), int(w * 0.06), int(h * 0.95), int(w * 0.32)],
    ]
    flat_mask = np.zeros((h, w), dtype=bool)
    regions: list[dict[str, Any]] = []
    for i, bbox in enumerate(flat_bboxes):
        y0, x0, y1, x1 = bbox
        flat_mask[y0:y1, x0:x1] = True
        regions.append({
            "id": f"flat_{i}", "kind": "flat", "index": i, "bbox": bbox,
        })

    overlap = int((flat_mask & (edge_band | water_mask)).sum())
    if overlap != 0:
        raise RuntimeError(f"平坦区标记与裂缝边缘带/水渍重叠 {overlap} 像素，"
                           "请调整样本几何参数")

    # 裂缝边缘带片段（沿折线分段，带坐标范围）
    for s, (_core, _band, bbox) in enumerate(seg_masks):
        regions.append({
            "id": f"edge_E{s:02d}", "kind": "edge_band", "index": s,
            "bbox": bbox,
            "polyline": [polyline[s], polyline[s + 1]],
        })

    # 水渍连通区域
    water_components = label_components(water_mask, min_area=max(120, h * w // 500))
    for i, comp in enumerate(water_components[:6]):
        regions.append({
            "id": f"water_W{i:02d}", "kind": "water", "index": i,
            "bbox": comp["bbox"], "area": comp["area"],
        })
    water_mask = np.zeros((h, w), dtype=bool)
    for comp in water_components[:6]:
        water_mask |= comp["mask"]

    return {
        "h": h, "w": w, "max_value": max_value,
        "clean_signal": clean_signal, "clean": clean,
        "noise_sigma": noise_sigma,
        "crack_core": crack_core, "edge_band": edge_band,
        "water_mask": water_mask, "flat_mask": flat_mask,
        "polyline": polyline, "regions": regions,
    }


def _build_card(cfg: dict, matrix_true: np.ndarray, gain: np.ndarray,
                dark: np.ndarray, scene: dict):
    sample_cfg = cfg["sample"]
    seed = int(cfg["seed"])
    h, w = scene["h"], scene["w"]
    c_count = len(sample_cfg["channels"])
    patch_count = int(sample_cfg["card_patch_count"])
    rows, cols = (int(v) for v in sample_cfg["card_layout"])
    if rows * cols != patch_count:
        raise ValueError("card_layout 行列乘积必须等于 card_patch_count")

    card_rng = np.random.default_rng(seed + 21)
    reflectance = np.clip(card_rng.uniform(0.08, 0.92, (patch_count, c_count)), 0.02, 1.0)
    chromatic = [
        np.array([0.75, 0.25, 0.18, 0.35]),
        np.array([0.18, 0.70, 0.25, 0.40]),
        np.array([0.20, 0.25, 0.72, 0.55]),
        np.array([0.62, 0.60, 0.58, 0.66]),
    ]
    for p in range(0, patch_count, 4):
        reflectance[p] = chromatic[0]
        if p + 1 < patch_count:
            reflectance[p + 1] = chromatic[1]
        if p + 2 < patch_count:
            reflectance[p + 2] = chromatic[2]
        if p + 3 < patch_count:
            reflectance[p + 3] = chromatic[3]
    card_ref = np.round(reflectance * float(sample_cfg["card_white_level"])).astype(np.int32)

    top, left = 26, 52
    area_h = h - top - 22
    area_w = w - left - 40
    pitch_y = area_h / rows
    pitch_x = area_w / cols
    patch_h = max(8, int(pitch_y - 7))
    patch_w = max(8, int(pitch_x - 9))
    bboxes = []
    for r in range(rows):
        for col in range(cols):
            y0 = int(round(top + r * pitch_y + 3))
            x0 = int(round(left + col * pitch_x + 4))
            y1 = min(h, y0 + patch_h)
            x1 = min(w, x0 + patch_w)
            bboxes.append([y0, x0, y1, x1])

    spec = np.array([float(ch["spec_albedo"]) for ch in sample_cfg["channels"]])
    card_bg = np.round(260.0 * spec).astype(float)
    card_clean = np.empty((c_count, h, w), dtype=float)
    for c in range(c_count):
        card_clean[c] = card_bg[c]
    for p, bbox in enumerate(bboxes):
        y0, x0, y1, x1 = bbox
        for c in range(c_count):
            card_clean[c, y0:y1, x0:x1] = card_ref[p, c]

    mixing = np.einsum("ck,khw->chw", np.diag(gain) @ matrix_true, card_clean)
    card_float = mixing + dark[:, None, None]
    card_float += card_rng.normal(
        0.0, float(sample_cfg["card_noise_sigma"]), (c_count, h, w))

    dy, dx = (int(v) for v in sample_cfg["align_offset_px"])
    observed_bg = dark + (np.diag(gain) @ matrix_true) @ card_bg
    card_shifted = np.empty_like(card_float)
    for c in range(c_count):
        card_shifted[c] = shift_array(card_float[c], dy, dx, fill=observed_bg[c])

    max_value = scene["max_value"]
    card = np.clip(np.round(card_shifted), 0, max_value).astype(np.uint16)
    clipped = int(((card_shifted < 0) | (card_shifted > max_value)).sum())
    return card, card_ref, bboxes, clipped, (dy, dx)


def generate_bundle(cfg: dict, bundle_dir: str | os.PathLike) -> dict:
    """生成完整样本包并写入磁盘，返回 manifest 字典。"""
    bundle_dir = os.fspath(bundle_dir)
    os.makedirs(bundle_dir, exist_ok=True)
    sample_cfg = cfg["sample"]
    seed = int(cfg["seed"])
    channels = sample_cfg["channels"]
    c_count = len(channels)
    bit_depth = int(sample_cfg["bit_depth"])
    max_value = int(2 ** bit_depth - 1)

    scene = _build_scene(cfg)
    matrix_true = build_crosstalk_matrix(
        c_count, float(sample_cfg["leak_strength"]), seed,
        float(sample_cfg.get("leak_distance_power", 1.4)),
    )
    gain = np.array([float(ch["gain"]) for ch in channels], dtype=float)
    dark = np.array([int(ch["dark"]) for ch in channels], dtype=np.int64)

    scan_mixing = np.einsum(
        "ck,khw->chw", np.diag(gain) @ matrix_true, scene["clean_signal"])
    scan_rng = np.random.default_rng(seed + 101)
    scan_float = scan_mixing + dark[:, None, None]
    scan_float += scan_rng.normal(
        0.0, 1.0, (c_count, scene["h"], scene["w"])) * scene["noise_sigma"][:, None, None]
    scan = np.clip(np.round(scan_float), 0, max_value).astype(np.uint16)
    scan_clipped = int(((scan_float < 0) | (scan_float > max_value)).sum())

    card, card_ref, card_bboxes, card_clipped, offset = _build_card(
        cfg, matrix_true, gain, dark, scene)

    channel_ids = [ch["id"] for ch in channels]
    manifest = {
        "schema": SAMPLE_SCHEMA,
        "seed": seed,
        "generator": {
            "module": "tunnel_unmix.sample_generator",
            "version": "1.0.0",
            "model": "y_c = dark_c + sum_k (gain_c * T[c,k]) * x_k + n_c",
        },
        "bit_depth": bit_depth,
        "bit_depth_max": max_value,
        "shape": [scene["h"], scene["w"]],
        "channel_ids": channel_ids,
        "channels": [
            {
                "id": ch["id"],
                "index": c,
                "wavelength_nm": int(ch["wavelength_nm"]),
                "bit_depth": bit_depth,
                "gain": float(ch["gain"]),
                "dark": int(ch["dark"]),
                "noise_sigma": float(ch["noise_sigma"]),
                "spec_albedo": float(ch["spec_albedo"]),
                "water_depth": float(ch["water_depth"]),
                "crack_depth": float(ch["crack_depth"]),
            }
            for c, ch in enumerate(channels)
        ],
        "geometry": {
            "coordinate_frame": "scan_grid",
            "scan_shape": [scene["h"], scene["w"]],
            "card_shape": [scene["h"], scene["w"]],
            "card_to_scan_offset_px": [int(offset[0]), int(offset[1])],
            "offset_order": "[dy, dx]：沿行(y)、沿列(x) 的整数平移像素",
            "align_tolerance_px": float(sample_cfg["align_tolerance_px"]),
            "align_search_px": int(sample_cfg["align_search_px"]),
            "align_consistency_px": float(sample_cfg["align_consistency_px"]),
            "card_patch_layout": [int(v) for v in sample_cfg["card_layout"]],
            "card_patch_bboxes": card_bboxes,
        },
        "dark_readings": {cid: int(dark[c]) for cid, c in zip(channel_ids, range(c_count))},
        "gains_true": gain.tolist(),
        "matrix_true": matrix_true.tolist(),
        "leak": {
            "strength": float(sample_cfg["leak_strength"]),
            "scale": float(cfg.get("_leak_scale", 1.0)),
            "distance_power": float(sample_cfg.get("leak_distance_power", 1.4)),
        },
        "regions": scene["regions"],
        "masks": {
            "crack_core": "crack_mask",
            "edge_band": "edge_band_mask",
            "water": "water_mask",
            "flat": "flat_mask",
        },
        "arrays": {
            "scan": "scan",
            "card": "card",
            "card_ref": "card_ref",
            "dark": "dark",
            "clean": "clean",
            "clean_signal": "clean_signal",
            "noise_sigma": "noise_sigma",
            "crack_mask": "crack_mask",
            "edge_band_mask": "edge_band_mask",
            "water_mask": "water_mask",
            "flat_mask": "flat_mask",
        },
        "generation_stats": {
            "scan_clipped_pixels": scan_clipped,
            "card_clipped_pixels": card_clipped,
            "water_regions": sum(1 for r in scene["regions"] if r["kind"] == "water"),
            "edge_segments": int(sample_cfg["crack_segments"]),
        },
    }

    np.savez(
        os.path.join(bundle_dir, "sample.npz"),
        scan=scan,
        card=card,
        card_ref=card_ref,
        dark=dark,
        gain_true=gain,
        matrix_true=matrix_true,
        clean=scene["clean"],
        clean_signal=scene["clean_signal"],
        noise_sigma=scene["noise_sigma"],
        crack_mask=scene["crack_core"],
        edge_band_mask=scene["edge_band"],
        water_mask=scene["water_mask"],
        flat_mask=scene["flat_mask"],
    )
    with open(os.path.join(bundle_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(_native(manifest), handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest

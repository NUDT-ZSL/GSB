"""样本包装载与声明校验。

校验顺序对应任务要求：
1. 通道标识数量/唯一性/一致性 -> E_CHAN
2. 位深声明与像素取值范围   -> E_DEPTH
3. 几何尺寸与色卡-扫描偏移  -> E_ALIGN
所有错误信息都指明具体通道或字段。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import numpy as np

from .errors import AlignError, BundleIOError, ChanError, DepthError
from .imaging import sobel_magnitude


@dataclass
class SampleData:
    bundle_dir: str
    manifest: dict
    scan: np.ndarray          # uint16 (C,H,W)
    card: np.ndarray          # uint16 (C,H,W)
    card_ref: np.ndarray      # int32 (P,C)
    dark: np.ndarray          # int64 (C,)
    channel_ids: list[str]
    bit_depth: int
    max_value: int
    shape: tuple[int, int]
    truth: dict = field(default_factory=dict)
    offset_measured: tuple[int, int] = (0, 0)
    offset_score: float = 0.0
    validation_checks: list[dict] = field(default_factory=list)


def _load_manifest(bundle_dir: str) -> tuple[dict, np.lib.npyio.NpzFile]:
    manifest_path = os.path.join(bundle_dir, "manifest.json")
    npz_path = os.path.join(bundle_dir, "sample.npz")
    if not os.path.isfile(manifest_path):
        raise BundleIOError(f"样本清单缺失: {manifest_path}", field="manifest.json")
    if not os.path.isfile(npz_path):
        raise BundleIOError(f"样本矩阵缺失: {npz_path}", field="sample.npz")
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        raise BundleIOError(f"manifest.json 无法读取: {exc}", field="manifest.json") from exc
    try:
        archive = np.load(npz_path, allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise BundleIOError(f"sample.npz 无法读取: {exc}", field="sample.npz") from exc
    return manifest, archive


def _check_channels(manifest: dict, scan: np.ndarray, card: np.ndarray,
                    dark: np.ndarray) -> list[str]:
    channels = manifest.get("channels")
    if not isinstance(channels, list) or len(channels) == 0:
        raise ChanError("manifest.channels 缺失或为空", field="channels")
    ids: list[str] = []
    for i, ch in enumerate(channels):
        if not isinstance(ch, dict):
            raise ChanError(f"channels[{i}] 不是对象", field=f"channels[{i}]")
        cid = ch.get("id")
        if cid is None or not isinstance(cid, str) or not cid.strip():
            raise ChanError(
                f"channels[{i}].id 标识缺失或为空（通道序号 {i}）",
                field=f"channels[{i}].id")
        ids.append(cid.strip())
    seen: dict[str, int] = {}
    for i, cid in enumerate(ids):
        if cid in seen:
            raise ChanError(
                f"通道标识重复: '{cid}' 同时出现在 channels[{seen[cid]}] 与 channels[{i}]",
                field=f"channels[{i}].id", details={"duplicate_id": cid})
        seen[cid] = i

    c_count = len(ids)
    if scan.ndim != 3:
        raise ChanError(
            f"扫描图必须是三维 (C,H,W) 矩阵，实际 ndim={scan.ndim}",
            field="scan")
    if scan.shape[0] != c_count:
        raise ChanError(
            f"通道数量不一致: manifest 声明 {c_count} 个通道 {ids}，"
            f"但 scan 矩阵有 {scan.shape[0]} 个通道层",
            field="channels vs scan.shape[0]",
            details={"declared": c_count, "actual": int(scan.shape[0])})
    if card.ndim != 3 or card.shape[0] != c_count:
        raise ChanError(
            f"色卡通道数与标识不一致: 声明 {c_count} 个通道 {ids}，"
            f"card 形状={getattr(card, 'shape', None)}",
            field="channels vs card.shape[0]")
    if dark.shape[0] != c_count:
        raise ChanError(
            f"暗场读数数量 {dark.shape[0]} 与通道标识数量 {c_count} 不一致",
            field="dark")
    dark_readings = manifest.get("dark_readings")
    if isinstance(dark_readings, dict):
        for cid in ids:
            if cid not in dark_readings:
                raise ChanError(
                    f"通道 '{cid}' 缺少暗场读数（dark_readings.{cid}）",
                    field=f"dark_readings.{cid}")
    elif dark_readings is not None:
        raise ChanError("dark_readings 必须是按通道 id 索引的对象",
                        field="dark_readings")
    return ids


def _check_depth(manifest: dict, ids: list[str], scan: np.ndarray,
                 card: np.ndarray) -> tuple[int, int]:
    bit_depth = manifest.get("bit_depth")
    if not isinstance(bit_depth, int) or bit_depth not in (8, 10, 12, 16):
        raise DepthError(
            f"位深声明非法: bit_depth={bit_depth!r}，支持 8/10/12/16",
            field="bit_depth")
    declared_max = int(2 ** bit_depth - 1)
    manifest_max = manifest.get("bit_depth_max")
    if manifest_max is not None and int(manifest_max) != declared_max:
        raise DepthError(
            f"bit_depth_max={manifest_max} 与 bit_depth={bit_depth} 应有的上限 "
            f"{declared_max} 不符", field="bit_depth_max")
    for name, cube in (("scan", scan), ("card", card)):
        if not np.issubdtype(cube.dtype, np.integer):
            raise DepthError(
                f"{name} 像素矩阵不是整数类型（dtype={cube.dtype}），"
                f"与 {bit_depth}bit 整数声明不符", field=name)
        for c, cid in enumerate(ids):
            channel = cube[c]
            cmin = int(channel.min()) if channel.size else 0
            cmax = int(channel.max()) if channel.size else 0
            if cmin < 0 or cmax > declared_max:
                raise DepthError(
                    f"{name} 通道 '{cid}'(index={c}) 取值范围 "
                    f"[{cmin}, {cmax}] 超出 {bit_depth}bit 声明范围 [0, {declared_max}]",
                    field=f"{name}[{c}] ({cid})",
                    details={"channel": cid, "min": cmin, "max": cmax,
                             "declared_max": declared_max})
    return bit_depth, declared_max


def _edge_map(cube: np.ndarray) -> np.ndarray:
    """多通道平均 Sobel 边缘能量并二值化，用于偏移配准。"""
    edge_energy = np.zeros(cube.shape[1:], dtype=float)
    for c in range(cube.shape[0]):
        edge_energy += sobel_magnitude(cube[c].astype(float))
    edge_energy /= max(1, cube.shape[0])
    threshold = np.percentile(edge_energy, 82)
    return edge_energy > max(threshold, 1e-9)


def _nominal_card_edges(bboxes: list[list[int]], h: int, w: int) -> np.ndarray:
    """按声明的色卡斑块布局构造名义边缘图。"""
    nominal = np.zeros((h, w), dtype=float)
    for bbox in bboxes:
        y0, x0, y1, x1 = bbox
        nominal[y0:y1, x0] = 1.0
        nominal[y0:y1, x1 - 1] = 1.0
        nominal[y0, x0:x1] = 1.0
        nominal[y1 - 1, x0:x1] = 1.0
    return nominal > 0


def measure_card_offset(card: np.ndarray,
                        bboxes: list[list[int]], search_radius: int
                        ) -> tuple[int, int, float]:
    """边缘模板匹配估计色卡相对声明网格的整数偏移 [dy, dx]。"""
    h, w = card.shape[1:]
    observed_edges = _edge_map(card)
    nominal_edges = _nominal_card_edges(bboxes, h, w)
    best = (0, 0, float("inf"))
    for dy in range(-search_radius, search_radius + 1):
        for dx in range(-search_radius, search_radius + 1):
            oy0, oy1 = max(0, dy), min(h, h + dy)
            ox0, ox1 = max(0, dx), min(w, w + dx)
            ny0, ny1 = max(0, -dy), min(h, h - dy)
            nx0, nx1 = max(0, -dx), min(w, w - dx)
            if oy1 <= oy0 or ox1 <= ox0:
                continue
            obs_crop = observed_edges[oy0:oy1, ox0:ox1]
            nom_crop = nominal_edges[ny0:ny1, nx0:nx1]
            mismatch = float(np.count_nonzero(obs_crop != nom_crop))
            mismatch /= max(1, obs_crop.size)
            if mismatch < best[2] - 1e-12:
                best = (dy, dx, mismatch)
    return best


def _check_geometry(manifest: dict, scan: np.ndarray, card: np.ndarray,
                   cfg: dict) -> tuple[tuple[int, int], float, list[dict]]:
    geometry = manifest.get("geometry")
    if not isinstance(geometry, dict):
        raise AlignError("manifest.geometry 缺失", field="geometry")
    declared_shape = manifest.get("shape")
    if not (isinstance(declared_shape, list) and len(declared_shape) == 2):
        raise AlignError("manifest.shape 必须是 [H, W]", field="shape")
    h, w = int(declared_shape[0]), int(declared_shape[1])

    checks: list[dict] = []
    if tuple(scan.shape[1:]) != (h, w):
        raise AlignError(
            f"扫描图空间尺寸 {scan.shape[1:]} 与声明 shape=[{h},{w}] 不符",
            field="shape vs scan.shape")
    if tuple(card.shape[1:]) != (h, w):
        raise AlignError(
            f"色卡空间尺寸 {card.shape[1:]} 与声明 shape=[{h},{w}] 不符",
            field="geometry.card_shape")
    if scan.shape[1:] != card.shape[1:]:
        raise AlignError(
            f"色卡与扫描图通道空间尺寸不一致: card={card.shape[1:]} "
            f"scan={scan.shape[1:]}", field="geometry.card_shape")
    for c in range(scan.shape[0]):
        if scan[c].shape != (h, w):
            raise AlignError(
                f"扫描通道 {c} 尺寸 {scan[c].shape} 与统一尺寸 [{h},{w}] 不同",
                field=f"scan[{c}].shape")
    checks.append({"check": "shape_consistency", "ok": True,
                   "scan_shape": [h, w], "card_shape": [h, w]})

    declared_offset = geometry.get("card_to_scan_offset_px")
    if not (isinstance(declared_offset, list) and len(declared_offset) == 2):
        raise AlignError(
            "geometry.card_to_scan_offset_px 必须是 [dy, dx]",
            field="geometry.card_to_scan_offset_px")
    dy0, dx0 = int(declared_offset[0]), int(declared_offset[1])
    tolerance = float(geometry.get(
        "align_tolerance_px", cfg["sample"]["align_tolerance_px"]))
    search = int(geometry.get(
        "align_search_px", cfg["sample"]["align_search_px"]))
    consistency = float(geometry.get(
        "align_consistency_px", cfg["sample"]["align_consistency_px"]))
    bboxes = geometry.get("card_patch_bboxes")
    if not isinstance(bboxes, list) or not bboxes:
        raise AlignError("geometry.card_patch_bboxes 缺失或为空",
                        field="geometry.card_patch_bboxes")

    dy_meas, dx_meas, score = measure_card_offset(card, bboxes, search)
    measured_mag = max(abs(dy_meas), abs(dx_meas))
    checks.append({
        "check": "card_offset_registration", "ok": True,
        "declared_offset_px": [dy0, dx0],
        "measured_offset_px": [dy_meas, dx_meas],
        "tolerance_px": tolerance,
        "edge_mismatch": round(score, 6),
    })

    if measured_mag > tolerance + 1e-9:
        raise AlignError(
            f"色卡-扫描几何对齐偏移实测 [{dy_meas}, {dx_meas}] px "
            f"(|偏移|={measured_mag}) 超过声明容差 {tolerance} px；"
            f"声明偏移字段 geometry.card_to_scan_offset_px=[{dy0},{dx0}]，"
            f"容差字段 geometry.align_tolerance_px={tolerance}",
            field="geometry.card_to_scan_offset_px / geometry.align_tolerance_px",
            details={"measured": [dy_meas, dx_meas], "tolerance": tolerance,
                     "declared": [dy0, dx0]})
    if abs(dy_meas - dy0) > consistency or abs(dx_meas - dx0) > consistency:
        raise AlignError(
            f"声明对齐偏移 [{dy0},{dx0}] 与图像配准实测 [{dy_meas},{dx_meas}] "
            f"不一致（允许偏差 {consistency} px），字段 "
            f"geometry.card_to_scan_offset_px",
            field="geometry.card_to_scan_offset_px",
            details={"declared": [dy0, dx0], "measured": [dy_meas, dx_meas]})
    checks.append({"check": "offset_within_tolerance", "ok": True,
                   "measured_magnitude_px": measured_mag,
                   "tolerance_px": tolerance})
    return (dy_meas, dx_meas), score, checks


def load_bundle(bundle_dir: str, cfg: dict) -> SampleData:
    """读取样本包并完成全部声明校验，返回 :class:`SampleData`。"""
    manifest, archive = _load_manifest(bundle_dir)
    required = {"scan", "card", "card_ref", "dark"}
    missing = required - set(archive.files)
    if missing:
        raise BundleIOError(f"sample.npz 缺少数组: {sorted(missing)}",
                            field="sample.npz")
    scan = archive["scan"]
    card = archive["card"]
    card_ref = archive["card_ref"]
    dark = archive["dark"]
    truth = {key: archive[key] for key in (
        "clean", "clean_signal", "noise_sigma", "crack_mask",
        "edge_band_mask", "water_mask", "flat_mask", "gain_true",
        "matrix_true") if key in archive.files}

    ids = _check_channels(manifest, scan, card, dark)
    bit_depth, max_value = _check_depth(manifest, ids, scan, card)
    offset, score, checks = _check_geometry(manifest, scan, card, cfg)

    shape = (int(manifest["shape"][0]), int(manifest["shape"][1]))
    return SampleData(
        bundle_dir=os.path.abspath(bundle_dir),
        manifest=manifest,
        scan=scan,
        card=card,
        card_ref=card_ref,
        dark=dark,
        channel_ids=ids,
        bit_depth=bit_depth,
        max_value=max_value,
        shape=shape,
        truth=truth,
        offset_measured=offset,
        offset_score=score,
        validation_checks=checks,
    )

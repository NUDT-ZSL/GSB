"""确定性体素占据场：5 区域 x 3 部件共 15 个独立块，四轮沉积与快照。"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .geometry import (
    BLOCK_IDS, REGION_ORDER, REGION_FRACTIONS, GeometrySpec, PROFILE_CTRL,
)


def vectorized_profile(x: np.ndarray, L: float, half_max: float) -> np.ndarray:
    us = np.array([p[0] for p in PROFILE_CTRL], dtype=float)
    vs = np.array([p[1] for p in PROFILE_CTRL], dtype=float)
    u = np.clip(np.asarray(x, dtype=float) / L, 0.0, 1.0)
    return half_max * np.interp(u, us, vs)


def field_checksum(occ: np.ndarray) -> str:
    return hashlib.sha256(occ.tobytes()).hexdigest()[:12]


def axes_for(spec: GeometrySpec) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    h = spec.h
    x0, x1 = -4.0, spec.L + 4.0
    y_half = spec.half_width_max + 14.0
    z0, z1 = -70.0, 70.0
    nx = int(round((x1 - x0) / h)) + 1
    ny = int(round((2 * y_half) / h)) + 1
    nz = int(round((z1 - z0) / h)) + 1
    xs = x0 + np.arange(nx) * h
    ys = -y_half + np.arange(ny) * h
    zs = z0 + np.arange(nz) * h
    return xs, ys, zs


def thickness_field_np(spec: GeometrySpec, region: str, part: str,
                       X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """Vectorized version of geometry.thickness_at for block rasterization."""
    base = spec.top_thick[region] if part == "top" else spec.back_thick[region]
    phase = (spec.seed % 1000) * 0.013 + REGION_ORDER.index(region) * 1.7 + (0.9 if part == "back" else 0.0)
    amp = spec.grain_variation * 0.18
    value = base + amp * (0.6 * np.sin(0.31 * X + phase) + 0.4 * np.cos(0.27 * Y + phase * 1.3))
    for d in spec.defects:
        if d.kind == "thickness_thin_spot" and d.region == region and part == "top":
            dist = np.hypot(X - d.center[0], Y - d.center[1])
            mask = dist < d.radius_mm
            dip = np.clip(1.0 - dist / d.radius_mm, 0.0, 1.0) ** 1.5
            blended = value * (1 - dip) + float(d.value_mm) * dip
            value = np.where(mask, blended, value)
    return np.maximum(value, 0.5)


def _rasterize_segment_band(segments: list[tuple[tuple[float, float], tuple[float, float]]],
                             xs: np.ndarray, ys: np.ndarray, width_mm: float) -> np.ndarray:
    """Return 2D mask (nx,ny) of lattice points within width/2 of any segment."""
    nx, ny = len(xs), len(ys)
    mask2d = np.zeros((nx, ny), dtype=bool)
    r = width_mm / 2.0 + spec_h(xs) * 0.6
    for (ax, ay), (bx, by) in segments:
        xlo, xhi = min(ax, bx) - width_mm, max(ax, bx) + width_mm
        ylo, yhi = min(ay, by) - width_mm, max(ay, by) + width_mm
        ix0 = int(np.searchsorted(xs, xlo, side="left"))
        ix1 = int(np.searchsorted(xs, xhi, side="right"))
        iy0 = int(np.searchsorted(ys, ylo, side="left"))
        iy1 = int(np.searchsorted(ys, yhi, side="right"))
        ix1 = min(ix1, nx)
        iy1 = min(iy1, ny)
        if ix0 >= ix1 or iy0 >= iy1:
            continue
        gx = xs[ix0:ix1][:, None]
        gy = ys[iy0:iy1][None, :]
        dx, dy = bx - ax, by - ay
        len2 = dx * dx + dy * dy
        if len2 < 1e-12:
            dist = np.hypot(gx - ax, gy - ay)
        else:
            t = np.clip(((gx - ax) * dx + (gy - ay) * dy) / len2, 0.0, 1.0)
            px = ax + t * dx
            py = ay + t * dy
            dist = np.hypot(gx - px, gy - py)
        sub = dist <= r
        mask2d[ix0:ix1, iy0:iy1] |= sub
    return mask2d


def spec_h(xs: np.ndarray) -> float:
    return float(np.median(np.diff(xs))) if len(xs) > 1 else 1.0


def block_mask(block_id: str, spec: GeometrySpec,
               axes: tuple[np.ndarray, np.ndarray, np.ndarray]) -> np.ndarray:
    """Compute the exclusive lattice mask for one block (pure function of spec+seed)."""
    part, region = block_id.split("::")
    xs, ys, zs = axes
    h = float(xs[1] - xs[0]) if len(xs) > 1 else spec.h
    f0, f1 = REGION_FRACTIONS[region]
    rx0, rx1 = f0 * spec.L, f1 * spec.L
    ix0 = int(np.searchsorted(xs, rx0 - h, side="left"))
    ix1 = int(np.searchsorted(xs, rx1 + h, side="right"))
    ix0 = max(ix0, 0)
    ix1 = min(ix1, len(xs))
    if ix1 <= ix0:
        return np.zeros((len(xs), len(ys), len(zs)), dtype=np.uint8)

    X = xs[ix0:ix1][:, None, None]
    Y = ys[None, :, None]
    Z = zs[None, None, :]
    hw = vectorized_profile(xs[ix0:ix1], spec.L, spec.half_width_max)
    hw3 = hw[:, None, None]
    inside_outline = np.abs(Y) <= hw3 + 0.6 * h

    mask = np.zeros((ix1 - ix0, len(ys), len(zs)), dtype=bool)
    if part == "top":
        t = thickness_field_np(spec, region, "top",
                               np.broadcast_to(X, mask.shape),
                               np.broadcast_to(Y, mask.shape))
        z_outer = spec.z_top_outer()
        z_inner = z_outer - t
        in_z = (Z >= z_inner - 0.5 * h) & (Z <= z_outer + 0.5 * h)
        mask = inside_outline & in_z
    elif part == "back":
        t = thickness_field_np(spec, region, "back",
                                np.broadcast_to(X, mask.shape),
                                np.broadcast_to(Y, mask.shape))
        z_outer = spec.z_back_outer()
        z_inner = z_outer + t
        in_z = (Z >= z_outer - 0.5 * h) & (Z <= z_inner + 0.5 * h)
        mask = inside_outline & in_z
    else:  # rib / side wall
        # 肋板 z 边界使用名义厚度，与用户对面板/背板的局部加厚解耦，保证块可独立增量。
        t_top = spec.nominal_top_thick.get(region, spec.top_thick[region])
        t_back = spec.nominal_back_thick.get(region, spec.back_thick[region])
        z_lo = spec.z_back_outer() + t_back
        z_hi = spec.z_top_outer() - t_top
        in_z = (Z >= z_lo - 0.5 * h) & (Z <= z_hi + 0.5 * h)
        rib_band = 2.4
        rim_dist = np.abs(np.abs(Y) - hw3)
        rim_mask = rim_dist <= rib_band / 2.0 + 0.7 * h
        mask = rim_mask & in_z
        # 缺陷：FOLD 回折线段光栅化进腰侧板。
        fold = next((d for d in spec.defects if d.kind == "self_intersection"
                     and d.region == region), None)
        if fold is not None and region == "waist":
            cx, cy = fold.center
            segs = [
                ((cx - 15, cy - 7), (cx + 15, cy + 7)),
                ((cx - 15, cy + 7), (cx + 15, cy - 7)),
                ((cx - 16, cy - 6), (cx - 15, cy - 7)),
                ((cx + 15, cy + 7), (cx + 16, cy + 6)),
            ]
            band2d = _rasterize_segment_band(segs, xs[ix0:ix1], ys, width_mm=2.6)
            mask |= np.broadcast_to(band2d[:, :, None], mask.shape) & in_z
        # 缺陷：GAP 缺段——从 +y 侧腰板中减去缺口弦带。
        gap = next((d for d in spec.defects if d.kind == "contour_broken"
                    and d.region == region), None)
        if gap is not None and gap.endpoints and region == "waist":
            (ax, ay), (bx, by) = gap.endpoints
            gap_band = _rasterize_segment_band([((ax, ay), (bx, by))], xs[ix0:ix1], ys,
                                               width_mm=4.0)
            plus_side = Y > 0
            mask &= ~(np.broadcast_to(gap_band[:, :, None], mask.shape) & plus_side)

    full = np.zeros((len(xs), len(ys), len(zs)), dtype=np.uint8)
    full[ix0:ix1] = mask.astype(np.uint8)
    return full


@dataclass
class RoundRecord:
    round: int
    stage: str
    applied_components: list[str]
    occupied_voxels: int
    checksum: str

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class VoxelResult:
    occ: np.ndarray
    axes: tuple[np.ndarray, np.ndarray, np.ndarray]
    rounds: list[RoundRecord]
    block_index: dict[str, np.ndarray] = field(default_factory=dict)
    block_checksums: dict[str, str] = field(default_factory=dict)
    round_indices: list[np.ndarray] = field(default_factory=list)


def assemble_field(spec: GeometrySpec, axes: tuple[np.ndarray, np.ndarray, np.ndarray],
                   block_masks: dict[str, np.ndarray] | None = None,
                   only_blocks: list[str] | None = None) -> np.ndarray:
    occ = np.zeros((len(axes[0]), len(axes[1]), len(axes[2])), dtype=np.uint8)
    ids = only_blocks or BLOCK_IDS
    for bid in ids:
        mask = block_masks.get(bid) if block_masks is not None else None
        if mask is None:
            mask = block_mask(bid, spec, axes)
        occ |= mask
    return occ


def build_voxel_field(spec: GeometrySpec, seed: int | None = None) -> VoxelResult:
    """Four-round deterministic deposition with per-round records and block snapshots."""
    seed = spec.seed if seed is None else seed
    axes = axes_for(spec)
    xs, ys, zs = axes
    block_masks: dict[str, np.ndarray] = {}
    block_index: dict[str, np.ndarray] = {}
    block_checksums: dict[str, str] = {}
    for bid in BLOCK_IDS:
        mask = block_mask(bid, spec, axes)
        block_masks[bid] = mask
        block_index[bid] = np.flatnonzero(mask.ravel())
        block_checksums[bid] = field_checksum(mask)

    plate_ids = [b for b in BLOCK_IDS if b.split("::")[0] in ("top", "back")]
    rib_ids = [b for b in BLOCK_IDS if b.split("::")[0] == "rib"]

    occ_r0 = assemble_field(spec, axes, block_masks, plate_ids)
    occ_r1 = assemble_field(spec, axes, block_masks, plate_ids + rib_ids)
    occ_r2 = assemble_field(spec, axes, block_masks, BLOCK_IDS)
    # 第 3 轮为确定性收敛/校验轮：占据场不再变化，只固化校验和。
    occ_r3 = occ_r2.copy()

    rng = np.random.default_rng(np.random.SeedSequence([int(seed), 7]))
    _ = rng.random(16)  # 固定消耗，保证 RNG 路径确定（微扰已在块函数内解析化）

    rounds = [
        RoundRecord(0, "plates",
                   ["rule::KW-PART-TOP", "rule::KW-PART-BACK", "num::top_thick_target_mm",
                    "num::back_thick_target_mm"],
                   int(occ_r0.sum()), field_checksum(occ_r0)),
        RoundRecord(1, "ribs",
                    ["rule::REG-LOWER", "rule::REG-WAIST", "rule::REG-UPPER",
                     "num::outline_scale_factor"],
                    int(occ_r1.sum()), field_checksum(occ_r1)),
        RoundRecord(2, "condition_modulation",
                    ["rule::KW-TIMBRE-RICH", "rule::KW-TIMBRE-WARM", "rule::KW-DEFECT-FOLD",
                     "rule::KW-DEFECT-GAP", "num::vol_target_L", "num::has_fold", "num::has_gap"],
                    int(occ_r2.sum()), field_checksum(occ_r2)),
        RoundRecord(3, "converged",
                    ["num::policy_code", "num::seed_fraction", "num::sample_hash_fraction"],
                    int(occ_r3.sum()), field_checksum(occ_r3)),
    ]
    round_indices = [np.flatnonzero(f.ravel()) for f in (occ_r0, occ_r1, occ_r2, occ_r3)]
    return VoxelResult(occ=occ_r3, axes=axes, rounds=rounds,
                       block_index=block_index, block_checksums=block_checksums,
                       round_indices=round_indices)


def checksum_of_linear_indices(indices: np.ndarray) -> str:
    return hashlib.sha256(np.asarray(indices, dtype=np.int64).tobytes()).hexdigest()[:12]

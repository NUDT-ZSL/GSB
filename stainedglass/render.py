"""视点射线合成（业务要求 4）。

每个视点构造针孔相机像素射线；色片为平行于窗口平面的层平面，射线
与各层平面求交并投影到拓扑栅格，以复用共享缝铅条标记与色片掩码。
命中点按深度排序，最前层负责最终合成；深度差小于容差的多层命中按
安装层号（再按编号）裁决并写入遮挡冲突清单。
"""

from __future__ import annotations

import math

import numpy as np

from .models import (
    DepthConflict,
    GlassPieceInput,
    LAYER_FRONT,
    LAYER_GAP,
    LAYER_LEAD,
    LAYER_SOLE,
    OWNER_GAP,
    OWNER_LEAD,
    ViewResult,
    ViewSpec,
)
from .spectral import piece_transmittance_spectrum
from .topology import TopologyResult


def piece_z(piece: GlassPieceInput, layer_spacing: float) -> float:
    """层号小者先安装且更靠近视点（z 更大）。"""
    return -float(piece.install_layer) * float(layer_spacing)


def _camera_frame(view: ViewSpec):
    eye = np.asarray(view.eye, dtype=np.float64)
    target = np.asarray(view.target, dtype=np.float64)
    forward = target - eye
    forward /= np.linalg.norm(forward)
    world_up = np.asarray(view.up, dtype=np.float64)
    right = np.cross(forward, world_up)
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    half_h = math.tan(math.radians(view.fov_y_deg) * 0.5)
    half_w = half_h * view.width_px / view.height_px
    return eye, forward, right, up, half_w, half_h


def ray_directions(view: ViewSpec) -> np.ndarray:
    """生成形状 ``(h, w, 3)`` 的单位像素射线方向（确定性网格）。"""
    eye, forward, right, up, half_w, half_h = _camera_frame(view)
    aspect_x = np.linspace(-half_w, half_w, view.width_px, dtype=np.float64)
    aspect_y = np.linspace(half_h, -half_h, view.height_px, dtype=np.float64)
    grid_x, grid_y = np.meshgrid(aspect_x, aspect_y)
    directions = (
        forward[None, None, :]
        + grid_x[..., None] * right[None, None, :]
        + grid_y[..., None] * up[None, None, :]
    )
    norms = np.linalg.norm(directions, axis=2, keepdims=True)
    return directions / norms


def render_view(
    view: ViewSpec,
    topology: TopologyResult,
    spectral_config,
    layer_spacing: float,
    gap_background: float = 0.0,
) -> ViewResult:
    """单视点射线合成，返回逐像素亮度/颜色/归属/层标记与冲突清单。"""
    pieces = topology.pieces
    rows, cols = topology.rows, topology.cols
    origin = topology.origin
    cell = topology.cell_size
    height, width = view.height_px, view.width_px
    eye, forward, right, up, half_w, half_h = _camera_frame(view)
    directions = ray_directions(view)

    dz = directions[..., 2]
    parallel_tol = 1e-12
    hits: list[list[tuple]] = [[] for _ in range(height * width)]
    lead_pixels = np.zeros(height * width, dtype=bool)

    ordered = sorted(pieces.values(), key=lambda p: (p.install_layer, p.piece_id))
    for piece in ordered:
        z_plane = piece_z(piece, layer_spacing)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(np.abs(dz) > parallel_tol, (z_plane - eye[2]) / dz, np.inf)
        points = eye[None, None, :] + t[..., None] * directions
        gc = np.floor((points[..., 0] - origin[0]) / cell).astype(np.int64)
        gr = np.floor((points[..., 1] - origin[1]) / cell).astype(np.int64)
        valid = (
            np.isfinite(t)
            & (t > 0.0)
            & (gr >= 0) & (gr < rows)
            & (gc >= 0) & (gc < cols)
        )
        mask = topology.masks[piece.piece_id]
        valid_flat = np.nonzero(valid.reshape(-1))[0]
        gr_flat = gr.reshape(-1)[valid_flat]
        gc_flat = gc.reshape(-1)[valid_flat]
        inside = mask[gr_flat, gc_flat]
        valid_flat = valid_flat[inside]
        gr_flat = gr_flat[inside]
        gc_flat = gc_flat[inside]
        lead_flag = topology.owner[gr_flat, gc_flat] == OWNER_LEAD
        lead_pixels[valid_flat[lead_flag]] = True
        t_sel = t.reshape(-1)[valid_flat]
        for flat, depth, is_lead in zip(valid_flat, t_sel, lead_flag):
            if not is_lead:
                hits[int(flat)].append((float(depth), piece.piece_id, piece.install_layer))

    grid = np.asarray(spectral_config.wavelengths, dtype=np.float64)
    step = float(grid[1] - grid[0])
    spectra = {
        pid: piece_transmittance_spectrum(pieces[pid], spectral_config) for pid in sorted(pieces)
    }
    lum_w = np.asarray(spectral_config.luminance_weight, dtype=np.float64)
    rgb_w = np.stack(
        [
            np.asarray(spectral_config.red_weight, dtype=np.float64),
            np.asarray(spectral_config.green_weight, dtype=np.float64),
            np.asarray(spectral_config.blue_weight, dtype=np.float64),
        ],
        axis=0,
    )
    weight_area = np.trapezoid(rgb_w, dx=step, axis=1)

    brightness = np.full(height * width, gap_background, dtype=np.float64)
    rgb = np.zeros((height * width, 3), dtype=np.float64)
    owner = np.full(height * width, OWNER_GAP, dtype=np.int32)
    layer_mark = np.full(height * width, LAYER_GAP, dtype=np.int32)
    hit_owners = np.empty(height * width, dtype=object)
    for idx in range(height * width):
        hit_owners[idx] = ()
    conflicts: list[DepthConflict] = []
    conflict_keys: set[tuple] = set()

    for flat in range(height * width):
        if lead_pixels[flat]:
            owner[flat] = OWNER_LEAD
            layer_mark[flat] = LAYER_LEAD
            brightness[flat] = 0.0
            continue
        pixel_hits = hits[flat]
        if not pixel_hits:
            continue
        # 命中点按安装层号（先安装优先）、再按编号裁决；射线深度只用于
        # 判断深度差是否落入容差，不参与排序，避免侧视时后层整片穿透。
        pixel_hits.sort(key=lambda item: (item[2], item[1]))
        ordered_ids = tuple(item[1] for item in pixel_hits)
        hit_owners[flat] = ordered_ids
        depth_sorted = sorted(pixel_hits, key=lambda item: item[0])
        for k in range(len(pixel_hits) - 1):
            gap = abs(depth_sorted[k + 1][0] - depth_sorted[k][0])
            if gap < view.depth_tolerance:
                winner = min((depth_sorted[k], depth_sorted[k + 1]),
                             key=lambda item: (item[2], item[1]))
                loser = depth_sorted[k + 1] if winner is depth_sorted[k] else depth_sorted[k]
                row, col = divmod(flat, width)
                key = (col, row, winner[1], loser[1])
                if key in conflict_keys:
                    continue
                conflict_keys.add(key)
                conflicts.append(
                    DepthConflict(
                        view_id=view.view_id,
                        pixel_x=int(col),
                        pixel_y=int(row),
                        winner_id=winner[1],
                        loser_ids=(loser[1],),
                        depth_gap=float(gap),
                    )
                )
        winner = pixel_hits[0]
        composite = np.ones_like(grid)
        for _, pid, _ in pixel_hits:
            composite = composite * spectra[pid]
        luminance = float(np.trapezoid(composite * lum_w, dx=step))
        channels = np.trapezoid(composite[None, :] * rgb_w, dx=step, axis=1)
        color = np.clip(channels / np.maximum(weight_area, 1e-12), 0.0, 1.0)
        brightness[flat] = luminance
        rgb[flat, :] = color
        owner[flat] = _owner_index(winner[1], pieces)
        layer_mark[flat] = LAYER_SOLE if len(pixel_hits) == 1 else LAYER_FRONT

    result = ViewResult(spec=view)
    result.brightness = brightness.reshape(height, width)
    result.rgb = rgb.reshape(height, width, 3)
    result.owner = owner.reshape(height, width)
    result.layer_mark = layer_mark.reshape(height, width)
    result.hit_owners = hit_owners.reshape(height, width)
    conflicts.sort(key=lambda c: (c.pixel_y, c.pixel_x, c.winner_id, c.loser_ids))
    result.conflicts = conflicts
    result.rays_lead = int(np.count_nonzero(lead_pixels))
    result.rays_gap = int(np.count_nonzero((~lead_pixels) & (owner == OWNER_GAP)))
    result.rays_hit = int(height * width - result.rays_lead - result.rays_gap)
    return result


def _owner_index(piece_id: str, pieces: dict[str, GlassPieceInput]) -> int:
    return sorted(pieces).index(piece_id)


def index_to_id(index: int, pieces: dict[str, GlassPieceInput]) -> str:
    return sorted(pieces)[index]

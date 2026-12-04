"""拼接拓扑重建、铅条占位与叠压边缘修正（业务要求 1、2）。

采用确定性栅格口径核算面积：每块色片先栅格化为掩码，共享缝两侧各
``lead_width/2`` 宽度内的单元格标记为铅条占位；剩余单元格按安装层号
优先（层号小为先安装）归属最前色片，后层落在前层掩码内的部分记为
被叠压扣减。几何面积（鞋带公式）同时保留用于对照。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import numpy as np

from .geometry import (
    bbox,
    grid_origin_and_shape,
    polygon_area,
    rasterize,
    shared_seams,
)
from .models import (
    AreaAccount,
    GlassPieceInput,
    OverlapRelation,
    OWNER_GAP,
    OWNER_LEAD,
    ParseError,
    SharedSeam,
)


@dataclass
class TopologyResult:
    """拓扑重建全部产物。"""

    pieces: dict[str, GlassPieceInput]
    seams: list[SharedSeam]
    adjacency: dict[str, set[str]]
    overlaps: list[OverlapRelation]
    areas: dict[str, AreaAccount]
    origin: tuple[float, float]
    rows: int
    cols: int
    cell_size: float
    lead_width: float
    masks: dict[str, np.ndarray] = field(default_factory=dict)
    owner: np.ndarray | None = None
    nearest_seam: np.ndarray | None = None
    declared_mismatch: list[ParseError] = field(default_factory=list)


def build_topology(
    pieces: dict[str, GlassPieceInput],
    lead_width: float,
    cell_size: float,
) -> TopologyResult:
    """从有效色片重建拼接拓扑并完成边缘修正。"""
    if lead_width < 0.0:
        raise ValueError("铅条宽度不能为负")
    if cell_size <= 0.0:
        raise ValueError("栅格尺寸必须为正")
    if not pieces:
        raise ValueError("没有可重建拓扑的有效色片")

    polygons = {pid: piece.polygon for pid, piece in pieces.items()}
    seams = shared_seams(polygons)
    adjacency: dict[str, set[str]] = {pid: set() for pid in pieces}
    for seam in seams:
        adjacency[seam.piece_a].add(seam.piece_b)
        adjacency[seam.piece_b].add(seam.piece_a)

    declared_mismatch = _check_declared_adjacency(pieces, adjacency)

    bounds = bbox([piece.polygon for piece in pieces.values()])
    origin, rows, cols = grid_origin_and_shape(bounds, cell_size)

    # 确定性顺序：先按安装层号，再按编号，保证叠压归属可复现。
    ordered = sorted(pieces.values(), key=lambda p: (p.install_layer, p.piece_id))
    masks: dict[str, np.ndarray] = {}
    gross: dict[str, float] = {}
    for piece in ordered:
        masks[piece.piece_id] = rasterize(piece.polygon, origin, rows, cols, cell_size)
        gross[piece.piece_id] = polygon_area(piece.polygon)

    owner = np.full((rows, cols), OWNER_GAP, dtype=np.int32)
    nearest_seam = np.full((rows, cols), -1, dtype=np.int32)
    id_index = {pid: idx for idx, pid in enumerate(sorted(pieces))}

    any_mask = np.zeros((rows, cols), dtype=bool)
    for mask in masks.values():
        any_mask |= mask

    half_width = lead_width * 0.5
    lead_cells_per_piece = {pid: 0 for pid in pieces}
    lead_cells_per_seam: dict[str, int] = {seam.seam_id: 0 for seam in seams}

    # 铅条占位：任一共享缝半宽内、且落在色片材料上的单元格。
    if seams:
        ys = origin[1] + (np.arange(rows) + 0.5) * cell_size
        xs = origin[0] + (np.arange(cols) + 0.5) * cell_size
        grid_x, grid_y = np.meshgrid(xs, ys)
        lead_mask = np.zeros((rows, cols), dtype=bool)
        nearest_dist = np.full((rows, cols), np.inf, dtype=np.float64)
        for s_idx, seam in enumerate(seams):
            a, b = seam.segment
            dist = _distance_grid(grid_x, grid_y, a, b)
            closer = (dist < nearest_dist) & any_mask
            nearest_seam[closer] = s_idx
            nearest_dist[closer] = dist[closer]
            hit = any_mask & (dist <= half_width)
            lead_cells_per_seam[seam.seam_id] = int(np.count_nonzero(hit & ~lead_mask))
            lead_mask |= hit
        lead_flat = np.nonzero(lead_mask)
        owner[lead_flat] = OWNER_LEAD
        for pid, mask in masks.items():
            lead_cells_per_piece[pid] = int(np.count_nonzero(lead_mask & mask))

    # 叠压归属：层号小者优先，后层落入前层的单元格被叠压扣减。
    overlapped_cells = {pid: 0 for pid in pieces}
    pair_overlap: dict[tuple[str, str], int] = {}
    occupied = np.zeros((rows, cols), dtype=bool)
    for piece in ordered:
        pid = piece.piece_id
        mask = masks[pid]
        available = mask & (owner != OWNER_LEAD)
        back_cells = available & occupied
        free_cells = available & ~occupied
        overlapped_cells[pid] = int(np.count_nonzero(back_cells))
        owner[free_cells] = id_index[pid]
        occupied |= available
        if np.any(back_cells):
            front_owners = np.unique(owner[back_cells])
            front_owners = front_owners[front_owners >= 0]
            index_to_id = {idx: sid for sid, idx in id_index.items()}
            for fidx in front_owners:
                front_id = index_to_id[int(fidx)]
                pair_overlap[(front_id, pid)] = int(
                    np.count_nonzero(back_cells & (owner == fidx))
                )

    overlap_relations: list[OverlapRelation] = []
    for (front_id, back_id), cell_count in sorted(pair_overlap.items()):
        if cell_count == 0:
            continue
        overlap_relations.append(
            OverlapRelation(
                front_id=front_id,
                back_id=back_id,
                overlapped_area=cell_count * cell_size * cell_size,
                front_layer=pieces[front_id].install_layer,
                back_layer=pieces[back_id].install_layer,
            )
        )

    areas: dict[str, AreaAccount] = {}
    for pid in sorted(pieces):
        raster_area = float(np.count_nonzero(masks[pid])) * cell_size * cell_size
        lead_area = lead_cells_per_piece[pid] * cell_size * cell_size
        overlapped_area = overlapped_cells[pid] * cell_size * cell_size
        effective_pre = max(raster_area - lead_area, 0.0)
        effective = max(raster_area - lead_area - overlapped_area, 0.0)
        areas[pid] = AreaAccount(
            piece_id=pid,
            gross_area=gross[pid],
            raster_area=raster_area,
            lead_area=lead_area,
            overlapped_area=overlapped_area,
            effective_area_pre=effective_pre,
            effective_area=effective,
        )

    return TopologyResult(
        pieces=pieces,
        seams=seams,
        adjacency=adjacency,
        overlaps=overlap_relations,
        areas=areas,
        origin=origin,
        rows=rows,
        cols=cols,
        cell_size=cell_size,
        lead_width=lead_width,
        masks=masks,
        owner=owner,
        nearest_seam=nearest_seam,
        declared_mismatch=declared_mismatch,
    )


def _check_declared_adjacency(
    pieces: dict[str, GlassPieceInput], adjacency: dict[str, set[str]]
) -> list[ParseError]:
    """声明邻接但几何上无共享边时显式标记，不做静默修补。"""
    mismatches: list[ParseError] = []
    for pid in sorted(pieces):
        declared = set(pieces[pid].neighbors)
        geometric = adjacency[pid]
        for neighbor in sorted(declared - geometric):
            mismatches.append(
                ParseError(
                    pid,
                    "declared_without_shared_edge",
                    f"{pid} 声明邻接 {neighbor}，但几何上不存在共享边",
                )
            )
    return mismatches


def _distance_grid(grid_x: np.ndarray, grid_y: np.ndarray, a, b) -> np.ndarray:
    """网格点到单条线段的向量化距离。"""
    ax, ay = a
    bx, by = b
    vx = bx - ax
    vy = by - ay
    denom = vx * vx + vy * vy
    if denom <= 1e-12:
        return np.hypot(grid_x - ax, grid_y - ay)
    t = ((grid_x - ax) * vx + (grid_y - ay) * vy) / denom
    t = np.clip(t, 0.0, 1.0)
    qx = ax + t * vx
    qy = ay + t * vy
    return np.hypot(grid_x - qx, grid_y - qy)

"""固定种子沙盘栅格生成器。

生成流程：
1. 在统一（理想）网格上确定性地构造高程与四类地物掩膜；
2. 切成 2x2 分块，对每个分块施加含纵横拉伸/剪切/平移的仿射畸变，
   并产出带固定抖动的控制点对应关系；
3. 在分块像素空间人工注入一个道路跨水系的伪连接与一个水系断裂，
   同时保留理想网格上的关键连通区域真值与缺陷清单。

所有随机量均来自 ``np.random.default_rng(seed)``，逐像素可复现。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .constants import BARE, DTYPE_CAT, DTYPE_ELEV, ROAD, WATER, WETLAND
from .geometry import affine_forward, affine_inverse
from .graph import label_components

OVERSCAN = 8


@dataclass
class KeyRegion:
    """关键连通区域真值（基于未注入缺陷的理想网格）。"""

    region_id: str
    class_id: int
    seeds: list[tuple[int, int]]
    bbox: tuple[int, int, int, int]
    area: int
    pristine_label: int


@dataclass
class InjectedDefect:
    """人工注入缺陷的真值位置（理想网格坐标）。"""

    defect_id: str
    kind: str                 # "pseudo" 伪连接 / "fracture" 断裂
    class_id: int
    seam_index: int
    bbox: tuple[int, int, int, int]
    center: tuple[int, int]
    note: str


@dataclass
class Tile:
    """一个畸变分块及其控制点与拉伸系数。"""

    tile_id: str
    block: tuple[int, int, int, int]          # (r0, c0, r1, c1) 理想网格半开区间
    local_cat: np.ndarray
    local_elev: np.ndarray
    cp_local: np.ndarray                      # (N,2) 观测分块坐标 (x=col,y=row)
    cp_ideal: np.ndarray                      # (N,2) 对应理想全局坐标
    stretch: tuple[float, float]              # (sx, sy) 纵横拉伸系数
    shear: tuple[float, float]
    local_to_ideal: np.ndarray                # 真实仿射（局部->理想全局）


@dataclass
class Seam:
    seam_index: int
    orientation: str                          # "vertical" / "horizontal"
    position: int                             # 缝所在列/行（首块的末端下标）
    tile_a: str
    tile_b: str


@dataclass
class Sample:
    seed: int
    width: int
    height: int
    tiles: list[Tile]
    seams: list[Seam]
    ideal_cat: np.ndarray
    ideal_elev: np.ndarray
    key_regions: list[KeyRegion]
    defects: list[InjectedDefect]


def _build_pristine(width: int, height: int):
    """构造理想网格上的高程与地物类别（无缺陷）。"""
    cols, rows = np.meshgrid(np.arange(width), np.arange(height))
    elev = (
        45.0
        + 8.0 * np.sin(2 * np.pi * cols / width * 1.3)
        + 6.0 * np.cos(2 * np.pi * rows / height * 1.1)
    ).astype(DTYPE_ELEV)
    rng = np.random.default_rng(12345)
    elev += rng.normal(0.0, 1.0, size=elev.shape).astype(DTYPE_ELEV)

    cat = np.full((height, width), BARE, dtype=DTYPE_CAT)

    # 蜿蜒水系：中心线随列摆动，振幅 20，恰在垂直缝(c=48)处经过道路行。
    river_center = 66.0 + 20.0 * np.sin(2 * np.pi * cols / width)
    water_mask = np.abs(rows - river_center) <= 3.0
    cat[water_mask] = WATER
    # 水系高程低且沿程平缓，保证上下游高程连续。
    elev[water_mask] = (
        12.0 + 0.02 * cols[water_mask]
        + rng.normal(0.0, 0.3, size=water_mask.sum())
    ).astype(DTYPE_ELEV)

    # 湿地斑块：一块跨水平缝、一块跨垂直缝，且不与水系重叠。
    def ellipse(mask, cr, cc, ar, ac):
        return ((rows - cr) / ar) ** 2 + ((cols - cc) / ac) ** 2 <= 1.0

    wet_a = ellipse(None, 44, 30, 9, 12) & (cat == BARE)
    wet_b = ellipse(None, 22, 48, 7, 14) & (cat == BARE)
    wet_mask = wet_a | wet_b
    cat[wet_mask] = WETLAND
    elev[wet_mask] += 2.0

    # 道路：水平带状，只铺设在裸地上，遇到水系自然断开为左右两段。
    road_band = (rows >= 65) & (rows <= 67)
    road_mask = road_band & (cat == BARE)
    cat[road_mask] = ROAD
    elev[road_mask] = (
        40.0 + rng.normal(0.0, 0.4, size=road_mask.sum())
    ).astype(DTYPE_ELEV)
    return cat, elev


def _build_key_regions(ideal_cat: np.ndarray) -> list[KeyRegion]:
    labels, _ = label_components(ideal_cat)
    regions_seed = [
        ("water_main", WATER, [(45, 66), (52, 84)]),
        ("road_west", ROAD, [(66, 20)]),
        ("road_east", ROAD, [(66, 80)]),
        ("wetland_horiz", WETLAND, [(44, 30)]),
        ("wetland_vert", WETLAND, [(22, 48)]),
    ]
    key_regions: list[KeyRegion] = []
    for region_id, class_id, seeds in regions_seed:
        comp_labels = {labels[r, c] for r, c in seeds}
        assert len(comp_labels) == 1, f"真值种子 {region_id} 落在不同分量"
        comp_label = next(iter(comp_labels))
        ys, xs = np.where(labels == comp_label)
        bbox = (int(ys.min()), int(xs.min()), int(ys.max()) + 1, int(xs.max()) + 1)
        key_regions.append(
            KeyRegion(region_id, class_id, list(seeds), bbox,
                      int(ys.size), int(comp_label))
        )
    return key_regions


def generate_sample(seed: int = 20240517,
                    grid_size: int = 96,
                    blocks: int = 2) -> Sample:
    """生成固定种子样本。"""
    width = height = grid_size
    ideal_cat, ideal_elev = _build_pristine(width, height)
    key_regions = _build_key_regions(ideal_cat)

    rng = np.random.default_rng(seed)
    block_w = width // blocks
    block_h = height // blocks
    tiles: list[Tile] = []

    # 缺陷理想坐标（先记录，稍后映射到畸变分块像素）。
    pseudo_bbox = (64, 45, 69, 52)       # 道路跨水系的伪连接
    fracture_bbox = (45, 68, 51, 85)     # 水系跨水平缝断裂（覆盖拉伸后的河面）

    for br in range(blocks):
        for bc in range(blocks):
            r0, c0 = br * block_h, bc * block_w
            r1, c1 = r0 + block_h, c0 + block_w
            tile_id = f"S{br + 1}{bc + 1}"

            sx = float(rng.uniform(0.97, 1.03))
            sy = float(rng.uniform(0.97, 1.03))
            shx = float(rng.uniform(-0.015, 0.015))
            shy = float(rng.uniform(-0.015, 0.015))
            tx = float(rng.uniform(-0.8, 0.8))
            ty = float(rng.uniform(-0.8, 0.8))
            local_w = block_w + 2 * OVERSCAN
            local_h = block_h + 2 * OVERSCAN
            origin = np.array([c0, r0], dtype=np.float64)
            # 分块本地中心与理想区块中心；过扫描仅提供边缘缓冲。
            local_center = np.array([local_w / 2.0, local_h / 2.0])
            block_center = origin + np.array([block_w / 2.0, block_h / 2.0])
            linear = np.array([[sx, shx], [shy, sy]], dtype=np.float64)
            shift = np.array([tx, ty])

            # 正向畸变：理想区块相对坐标 -> 分块本地坐标（保证区块全覆盖）。
            def ideal_to_local(gx, gy, lin=linear, lc=local_center,
                               bc=block_center, sh=shift):
                du = gx - bc[0]
                dv = gy - bc[1]
                lx = lc[0] + lin[0, 0] * du + lin[0, 1] * dv + sh[0]
                ly = lc[1] + lin[1, 0] * du + lin[1, 1] * dv + sh[1]
                return lx, ly

            # 逆映射（分块本地 -> 理想全局），用于缺陷注入与后续几何校正。
            inv_linear = np.linalg.inv(linear)
            matrix = np.empty((2, 3), dtype=np.float64)
            matrix[:, :2] = inv_linear
            matrix[:, 2] = block_center - inv_linear @ (local_center + shift)

            # 6x6 控制点：理想网格内规则点 -> 对应分块观测坐标（带固定抖动）。
            gx_ideal = np.linspace(c0 + 4, c1 - 5, 6)
            gy_ideal = np.linspace(r0 + 4, r1 - 5, 6)
            xx, yy = np.meshgrid(gx_ideal, gy_ideal)
            ideal_pts = np.column_stack([xx.ravel(), yy.ravel()])
            local_true = np.column_stack(
                ideal_to_local(ideal_pts[:, 0], ideal_pts[:, 1])
            )
            jitter = rng.normal(0.0, 0.12, size=local_true.shape)
            cp_local = local_true + jitter

            # 用逆映射把每个分块像素对应到理想网格并采样（最近邻/双线性）。
            gcols, grows = np.meshgrid(np.arange(local_w), np.arange(local_h))
            ideal_x, ideal_y = affine_forward(matrix, gcols, grows)
            ic = np.clip(np.rint(ideal_x).astype(int), 0, width - 1)
            ir = np.clip(np.rint(ideal_y).astype(int), 0, height - 1)
            local_cat = ideal_cat[ir, ic].copy()
            local_elev = ideal_elev[ir, ic].astype(DTYPE_ELEV).copy()

            tiles.append(
                Tile(tile_id, (r0, c0, r1, c1), local_cat, local_elev,
                     cp_local, ideal_pts, (sx, sy), (shx, shy), matrix)
            )

    # 在分块像素空间注入缺陷。
    _inject(tiles, pseudo_bbox, ROAD, set_road=True, water_like=True)
    _inject(tiles, fracture_bbox, WATER, set_road=False, water_like=False)

    seams = [
        Seam(0, "vertical", block_w, "S11", "S12"),
        Seam(1, "vertical", block_w, "S21", "S22"),
        Seam(2, "horizontal", block_h, "S11", "S21"),
        Seam(3, "horizontal", block_h, "S12", "S22"),
    ]
    defects = [
        InjectedDefect("D-PSEUDO-01", "pseudo", ROAD, 0, pseudo_bbox,
                       ((pseudo_bbox[0] + pseudo_bbox[2]) // 2,
                        (pseudo_bbox[1] + pseudo_bbox[3]) // 2),
                       "道路在垂直拼接缝处跨越水系形成的伪连接"),
        InjectedDefect("D-FRACTURE-01", "fracture", WATER, 3, fracture_bbox,
                       ((fracture_bbox[0] + fracture_bbox[2]) // 2,
                        (fracture_bbox[1] + fracture_bbox[3]) // 2),
                       "水系在水平拼接缝处被截断形成的断裂"),
    ]
    return Sample(seed, width, height, tiles, seams, ideal_cat, ideal_elev,
                  key_regions, defects)


def _inject(tiles: list[Tile], bbox, target_class: int,
            set_road: bool, water_like: bool) -> None:
    """把理想网格矩形内的缺陷映射到对应分块的局部像素并写入。"""
    r0, c0, r1, c1 = bbox
    for tile in tiles:
        tr0, tc0, tr1, tc1 = tile.block
        inv = affine_inverse(tile.local_to_ideal)
        for r in range(r0, r1):
            for c in range(c0, c1):
                if not (tr0 <= r < tr1 and tc0 <= c < tc1):
                    continue
                lx, ly = affine_forward(inv, np.array([c]), np.array([r]))
                lc = int(np.clip(round(float(lx[0])), 0, tile.local_cat.shape[1] - 1))
                lr = int(np.clip(round(float(ly[0])), 0, tile.local_cat.shape[0] - 1))
                if set_road:
                    if tile.local_cat[lr, lc] == WATER:
                        tile.local_cat[lr, lc] = ROAD
                        if water_like:
                            tile.local_elev[lr, lc] = 12.5
                else:
                    # 断裂：把水系像素改为裸地，高程保留水系特征作为连续证据。
                    if tile.local_cat[lr, lc] == WATER:
                        tile.local_cat[lr, lc] = BARE

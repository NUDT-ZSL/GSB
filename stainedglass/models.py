"""组件内统一使用的数据结构与枚举常量。

所有输入数据类均为冻结数据类，保证同一输入下计算可复现；结果数据类
保持可变，便于流水线各阶段逐步填充。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# 解析错误类别（对应业务要求 1，显式错误条目，不做默认修补）
# ---------------------------------------------------------------------------
ERR_SELF_INTERSECT = "self_intersect"          # 轮廓自交
ERR_DUPLICATE_ID = "duplicate_id"              # 色片编号重复
ERR_CONFLICT_ADJ = "conflicting_adjacency"     # 邻接声明互相矛盾
ERR_MISSING_NEIGHBOR = "missing_neighbor"      # 邻接声明指向不存在的色片
ERR_BAD_POLYGON = "invalid_polygon"            # 顶点不足/退化面积
ERR_BAD_SPECTRUM = "invalid_spectrum"          # 光谱采样不合法
# 栅格归属标记
OWNER_GAP = -1     # 缝隙（无任何色片覆盖）
OWNER_LEAD = -2    # 铅条占位

# 可见层标记（对应业务要求 8 的可见层中间数据）
LAYER_GAP = 0
LAYER_LEAD = 1
LAYER_SOLE = 2       # 单层色片
LAYER_FRONT = 3      # 多层中最前可见层

# 待复核偏差来源类别（对应业务要求 7）
SRC_OVERLAP = "overlap_deduction"
SRC_LEAD = "lead_compensation"
SRC_MIXED = "mixed"


@dataclass(frozen=True)
class GlassPieceInput:
    """单块色片的原始输入。

    ``polygon`` 为 ``[(x, y), ...]`` 的简单多边形（窗口平面坐标）。
    ``spectrum`` 为 ``[(波长nm, 透射率0~1), ...]`` 的单调波长采样。
    ``neighbors`` 为显式邻接声明（色片编号集合），仅用于与几何拓扑互校。
    """

    piece_id: str
    polygon: tuple[tuple[float, float], ...]
    spectrum: tuple[tuple[float, float], ...]
    thickness_mm: float
    refractive_index: float
    install_layer: int
    neighbors: frozenset[str] = frozenset()


@dataclass
class ParseError:
    """解析阶段产生的显式错误条目；出错色片将被跳过。"""

    piece_id: str
    code: str
    detail: str

    def as_row(self) -> tuple[str, str, str]:
        return self.piece_id, self.code, self.detail


@dataclass(frozen=True)
class SharedSeam:
    """两块色片之间的共享边（共线重叠段）。"""

    seam_id: str
    piece_a: str
    piece_b: str
    segment: tuple[tuple[float, float], tuple[float, float]]
    length: float


@dataclass(frozen=True)
class OverlapRelation:
    """后层色片被先安装一侧叠压的一条关系明细。"""

    front_id: str
    back_id: str
    overlapped_area: float
    front_layer: int
    back_layer: int


@dataclass
class AreaAccount:
    """单块色片的面积/亮度账目分解（业务要求 2、6）。"""

    piece_id: str
    gross_area: float = 0.0                 # 解析几何面积（鞋带公式）
    raster_area: float = 0.0                # 栅格口径覆盖面积
    lead_area: float = 0.0                  # 铅条占用面积
    overlapped_area: float = 0.0            # 被叠压扣减面积（后层侧）
    effective_area_pre: float = 0.0         # 补偿铅条前有效透射面积
    effective_area: float = 0.0             # 修正后有效透射面积
    intrinsic_luminance: float = 0.0        # 单位面积本征亮度
    flux_pre: float = 0.0                   # 补偿前总透射亮度账目
    flux_post: float = 0.0                  # 补偿后总透射亮度账目
    lead_compensation: float = 0.0          # 铅条补偿量（亮度口径）


@dataclass(frozen=True)
class SpectralConfig:
    """光谱积分与着色配置。

    ``weights`` 为可见光波段给定权重：每行 ``(波长, 亮度权重, R, G, B)``。
    权重由输入给定，组件默认提供一组确定性的相机响应权重。
    """

    wavelengths: tuple[float, ...]
    luminance_weight: tuple[float, ...]
    red_weight: tuple[float, ...]
    green_weight: tuple[float, ...]
    blue_weight: tuple[float, ...]
    reference_thickness_mm: float = 3.0


@dataclass
class PieceColor:
    """逐色片光谱积分着色结果。"""

    piece_id: str
    luminance0: float                       # 透射亮度初值（单位面积）
    rgb_linear: tuple[float, float, float]
    rgb_srgb: tuple[float, float, float]
    interface_transmittance: float          # 两个空气-玻璃界面综合透射
    mean_bulk_transmittance: float          # 厚度吸收衰减均值


@dataclass(frozen=True)
class ViewSpec:
    """观察视点（针孔相机）配置。"""

    view_id: str
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float]
    width_px: int
    height_px: int
    fov_y_deg: float
    depth_tolerance: float


@dataclass
class DepthConflict:
    """同像素多层色片深度差小于容差时的遮挡冲突记录。"""

    view_id: str
    pixel_x: int
    pixel_y: int
    winner_id: str
    loser_ids: tuple[str, ...]
    depth_gap: float


@dataclass
class PieceVisibility:
    """单个视点下单块色片的可见性统计。"""

    piece_id: str
    footprint_px: int = 0
    visible_px: int = 0
    visible_ratio: float = 0.0
    state: str = "visible"                  # visible / partial / occluded
    front_chain: tuple[str, ...] = ()       # 前方色片序列（近到远）


@dataclass
class ViewResult:
    """单视点合成全部中间数据（诊断视图数据源）。"""

    spec: ViewSpec
    brightness: Any = None                  # float64[h, w] 逐像素最终透射亮度
    rgb: Any = None                         # float64[h, w, 3] 线性三通道
    owner: Any = None                       # int32[h, w] 色片归属
    layer_mark: Any = None                  # int32[h, w] 可见层标记
    deviation_heat: Any = None              # float64[h, w] 亮度偏差热力
    hit_owners: Any = None                  # object[h,w] 每像素命中色片编号（近到远）
    conflicts: list[DepthConflict] = field(default_factory=list)
    visibility: dict[str, PieceVisibility] = field(default_factory=dict)
    occlusion_order: list[dict[str, Any]] = field(default_factory=list)
    rays_hit: int = 0
    rays_lead: int = 0
    rays_gap: int = 0


@dataclass
class SeamJump:
    """共享缝两侧亮度跳变核验结果（业务要求 6）。"""

    seam_id: str
    piece_a: str
    piece_b: str
    luminance_a: float
    luminance_b: float
    jump: float
    exceeds: bool


@dataclass
class ReviewItem:
    """整窗分布复核清单项（业务要求 7）。"""

    piece_id: str
    source: str
    deviation: float
    view_id: str
    detail: str


@dataclass(frozen=True)
class ProjectConfig:
    """一次拼装方案的全局配置。"""

    lead_width: float
    cell_size: float
    layer_spacing: float
    seam_jump_threshold: float
    neighborhood_dev_threshold: float
    flux_loss_threshold: float
    gap_background: float = 0.0

"""处理台的全部可调参数。默认值即可跑通完整流水线。"""

from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Config:
    # 图像与多焦面
    width: int = 160
    height: int = 160
    n_focus: int = 4
    seed: int = 20261205

    # 几何（像素，原点在左上角，y 向下）
    center_x: float = 82.0
    center_y: float = 78.0
    gem_radius: float = 46.0          # 宝石（切面）外半径
    bezel_inner: float = 42.0         # 镶口内缘（金属环内侧）
    bezel_outer: float = 55.0         # 镶口外缘（金属环外侧）
    transition_band: int = 4          # 保护掩码向宝石内部内缩的过渡带像素
    n_sectors: int = 8                # 切面扇区数（切面结构）
    seam_ring_width: int = 3          # 接缝分析环带半宽
    seam_segments: int = 12           # 接缝分段数

    # 生成器：暗角真值（偏心二次径向场，r=0 处为 1，向外衰减）
    vignette_center_x: float = 70.0
    vignette_center_y: float = 66.0
    vignette_k2: float = 0.34
    vignette_k4: float = 0.05
    illuminance: float = 214.0        # 入射照度（0-255 量纲）
    noise_sigma: float = 3.2
    defocus_base: float = 1.15        # 离焦面的高斯模糊基准 sigma

    # 重绘暗斑与笔刷
    n_spots: int = 5
    brush_radius: int = 6
    repaint_overlap: int = 3          # 重绘区主动越界与保护掩码交叠的像素数（演示交叠检测）

    # 平场
    closing_radius: int = 18          # 大尺度形态学闭运算结构元半径
    poly_order: int = 2               # 低阶径向多项式阶数
    gain_peak_margin: float = 1.2     # 增益峰值相对真值峰值的上限倍数

    # 接缝阈值（随样本给出的真值阈值）
    luma_span_threshold: float = 15.0
    hue_deviation_threshold: float = 30.0

    # 局部重算
    neighborhood: int = 6             # 受影响像素邻域扩张半径

    def to_dict(self) -> dict:
        return asdict(self)

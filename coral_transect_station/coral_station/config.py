"""处理台全部声明式参数（阈值、限幅、位深、几何与路径约定）。

造数与处理共用同一份配置，保证样本的已知真值与求解器的假设一致。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    # 固定随机种子
    seed: int = 20260919
    # 样方几何与沿测线的拍摄间隔
    quad_count: int = 12
    quad_h: int = 120
    quad_w: int = 140
    stride: int = 100
    overlap: int = 40
    # 深度分档边界（左闭右开，末档延伸到正无穷）
    depth_edges: tuple[float, ...] = (4.0, 8.0, 12.0)
    # 增益限幅与求解设置
    gain_min: float = 0.5
    gain_max: float = 3.2
    dark_quantile: float = 0.10
    max_pixels_per_role: int = 4000
    # 饱和位深（仅支持 8 / 16 位 PNG）
    output_bits: int = 8
    # 中性色板目标反射率（18% 中灰板按 45% 标称反射率构造，此处直接标定到该板）
    neutral_target: float = 0.45
    # 低饱和度判定阈值（最大-最小通道差 / 均值）
    low_sat_ratio: float = 0.12
    # 接缝核验条带与阈值
    seam_strip_half_width: int = 4
    color_watch: float = 6.0
    color_fail: float = 12.0
    shift_watch: float = 2.0
    shift_fail: float = 3.0
    edge_shift_max_lag: int = 8

    @property
    def max_value(self) -> int:
        return (1 << self.output_bits) - 1

    @property
    def canvas_w(self) -> int:
        return self.stride * (self.quad_count - 1) + self.quad_w

    def to_dict(self) -> dict:
        data = asdict(self)
        data["depth_edges"] = list(self.depth_edges)
        data["canvas_w"] = self.canvas_w
        data["max_value"] = self.max_value
        return data


@dataclass
class ProjectPaths:
    root: Path

    @property
    def input_dir(self) -> Path:
        return self.root / "input"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    # ---- 输入文件 ----
    @property
    def raw_dir(self) -> Path:
        return self.input_dir / "quadrats_raw"

    @property
    def depths_csv(self) -> Path:
        return self.input_dir / "depths.csv"

    @property
    def white_balance_csv(self) -> Path:
        return self.input_dir / "white_balance.csv"

    @property
    def overlap_json(self) -> Path:
        return self.input_dir / "overlap_annotations.json"

    @property
    def neutral_json(self) -> Path:
        return self.input_dir / "neutral_cards.json"

    @property
    def background_json(self) -> Path:
        return self.input_dir / "background_regions.json"

    @property
    def dark_json(self) -> Path:
        return self.input_dir / "dark_regions.json"

    @property
    def bin_edges_json(self) -> Path:
        return self.input_dir / "bin_edges.json"

    @property
    def truth_json(self) -> Path:
        return self.input_dir / "generation_truth.json"

    # ---- 输出文件 ----
    @property
    def corrected_dir(self) -> Path:
        return self.output_dir / "quadrats_corrected"

    @property
    def params_csv(self) -> Path:
        return self.output_dir / "calibration_parameters.csv"

    @property
    def validation_json(self) -> Path:
        return self.output_dir / "validation.json"

    @property
    def correction_check_json(self) -> Path:
        return self.output_dir / "correction_check.json"

    @property
    def mosaic_png(self) -> Path:
        return self.output_dir / "transect_mosaic.png"

    @property
    def weights_npz(self) -> Path:
        return self.output_dir / "blend_weights.npz"

    @property
    def weights_png(self) -> Path:
        return self.output_dir / "blend_weights.png"

    @property
    def seam_csv(self) -> Path:
        return self.output_dir / "seam_list.csv"

    @property
    def seam_json(self) -> Path:
        return self.output_dir / "seam_list.json"

    @property
    def diagnostic_png(self) -> Path:
        return self.output_dir / "diagnostic_overlay.png"

    @property
    def report_json(self) -> Path:
        return self.output_dir / "transect_report.json"

    @property
    def report_md(self) -> Path:
        return self.output_dir / "transect_report.md"

    @property
    def run_summary_json(self) -> Path:
        return self.output_dir / "run_summary.json"

    @property
    def manifest_json(self) -> Path:
        return self.cache_dir / "manifest.json"

    def ensure(self) -> None:
        for directory in (
            self.input_dir,
            self.raw_dir,
            self.output_dir,
            self.corrected_dir,
            self.cache_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def raw_png(self, quad_id: str) -> Path:
        return self.raw_dir / f"{quad_id}.png"

    def corrected_png(self, quad_id: str) -> Path:
        return self.corrected_dir / f"{quad_id}_corrected.png"

    def quad_cache_npy(self, quad_id: str) -> Path:
        return self.cache_dir / f"{quad_id}_corrected.npy"

    def params_cache_json(self, quad_id: str) -> Path:
        return self.cache_dir / f"{quad_id}_params.json"

    def seam_cache_json(self, pair_id: str) -> Path:
        return self.cache_dir / f"seam_{pair_id}.json"

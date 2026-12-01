"""全局配置：种子、规模、阈值、统计对象画像与路径。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: 固定整数种子（题目要求同一份种子与规模参数产出逐行相同的记录与查询）。
#: 选用 42：该固定样本下完整展示粗桶插值失真、预算近似合并、选择性重建收敛
#: 与罕见检定谓词残余偏差等全部机制，且结果逐次重跑完全一致。
DEFAULT_SEED = 42

#: 读数表五列的规范名称（id 为 SQLite 技术主键）
COLUMN_HOUSEHOLD = "household_code"
COLUMN_METER = "meter_id"
COLUMN_BATCH = "batch_no"
COLUMN_READING = "reading"
COLUMN_INSPECTION = "inspection_result"

READING_COLUMNS = [
    COLUMN_HOUSEHOLD,
    COLUMN_METER,
    COLUMN_BATCH,
    COLUMN_READING,
    COLUMN_INSPECTION,
]

#: 列类型划分：batch_no 为整数有序批次（既可作数值参与 Pearson，也作为离散批次编码参与 Cramér's V）
NUMERIC_COLUMNS = [COLUMN_BATCH, COLUMN_READING]
CATEGORICAL_COLUMNS = [COLUMN_HOUSEHOLD, COLUMN_METER, COLUMN_INSPECTION]

INSPECTION_VALUES = ("PASS", "FAIL", "PENDING")
INSPECTION_WEIGHTS = (0.84, 0.10, 0.06)


@dataclass(frozen=True)
class GenConfig:
    """样本生成参数。"""

    seed: int = DEFAULT_SEED
    n_households: int = 360
    n_batches: int = 12
    n_rows: int = 21600
    #: 住户编码与抄表批次之间的预设偏斜强度，取值 [0,1]，越大关联越强
    skew: float = 0.90
    n_queries: int = 24
    year: int = 2024
    inspection_values: tuple[str, ...] = INSPECTION_VALUES
    inspection_weights: tuple[float, ...] = INSPECTION_WEIGHTS

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CorrelationConfig:
    """相关分析参数。"""

    #: 强相关阈值：|系数| >= 该值即标记为强相关列对
    strong_threshold: float = 0.60
    #: 连续数值列（读数）混入类别相关时的等宽分箱数
    reading_bins: int = 10
    #: 流式 contingency 拉取批次大小（限制 Python 侧内存）
    fetch_batch: int = 4096

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class StatsProfile:
    """多列统计对象构建画像。

    v1 画像刻意使用粗桶 + 小内存预算 + 低频合并，用于暴露估算偏差并触发选择性重建；
    v2 画像使用按月细桶 + 充足预算 + 不合并，重建后恢复精确联合频度。
    """

    name: str
    numeric_bucket_count: int
    memory_budget_bytes: int | None
    #: 联合单元计数 <= 该值视为低频，可被合并；0 表示不合并
    rare_cell_count_threshold: int
    merge_group_max_members: int
    #: 回退路径相关性修正系数 CCF = max(0.1, 1 - corr_gain * V)（强相关收缩）
    corr_gain: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)


#: 初始统计对象画像（版本 1）
PROFILE_V1 = StatsProfile(
    name="v1-coarse-budget-merge",
    numeric_bucket_count=4,
    memory_budget_bytes=14_000,
    rare_cell_count_threshold=3,
    merge_group_max_members=12,
    corr_gain=1.0,
)

#: 选择性重建画像（版本 2）：按月边界细桶、关闭低频合并
PROFILE_V2 = StatsProfile(
    name="v2-monthly-fine-exact",
    numeric_bucket_count=12,
    memory_budget_bytes=4_000_000,
    rare_cell_count_threshold=0,
    merge_group_max_members=12,
    corr_gain=1.0,
)


@dataclass
class PipelineConfig:
    """流水线路径与验收阈值。"""

    root: Path = ROOT
    gen: GenConfig = field(default_factory=GenConfig)
    corr: CorrelationConfig = field(default_factory=CorrelationConfig)
    profile_v1: StatsProfile = PROFILE_V1
    profile_v2: StatsProfile = PROFILE_V2
    #: 相对偏差阈值（严格超过即列入偏差清单）
    dev_threshold: float = 0.25
    #: 独立核算与主路径的选择率一致容差
    audit_tol: float = 1e-6

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    @property
    def snapshot_dir(self) -> Path:
        return self.root / "snapshots"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "water_meters.db"

    @property
    def snapshot_path(self) -> Path:
        return self.snapshot_dir / "snapshot.json"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.output_dir, self.snapshot_dir):
            path.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "gen": self.gen.to_dict(),
            "correlation": self.corr.to_dict(),
            "profile_v1": self.profile_v1.to_dict(),
            "profile_v2": self.profile_v2.to_dict(),
            "dev_threshold": self.dev_threshold,
            "audit_tol": self.audit_tol,
        }

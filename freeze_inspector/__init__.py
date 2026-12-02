"""井下摄像/换热录播冻结帧巡检工具包。

模块划分：
- generator: 固定种子演示帧序列与真值生成
- signature: 固定网格降采样整数签名
- detector : 帧间差分能量、冻结区间聚合与成因判定
- evaluate : 与注入真值逐区间对照
- reprocess: 局部重算并与全量重算对照
- snapshot : 带序列版本与帧覆盖范围的快照读写
- timeline : 终端文本时间轴视图
"""

from .config import SequenceConfig
from .generator import generate_sequence, generate_replacement_segment
from .signature import frame_signature, signatures_for_frames
from .detector import (
    diff_energy,
    aggregate_intervals,
    classify_interval,
    detect,
)
from .evaluate import evaluate_intervals
from .reprocess import (
    partial_recompute,
    full_recompute,
    compare_recompute,
    FULL_TOLERANCE,
)
from .snapshot import SnapshotError, write_snapshot, load_snapshot

__all__ = [
    "SequenceConfig",
    "generate_sequence",
    "generate_replacement_segment",
    "frame_signature",
    "signatures_for_frames",
    "diff_energy",
    "aggregate_intervals",
    "classify_interval",
    "detect",
    "evaluate_intervals",
    "partial_recompute",
    "full_recompute",
    "compare_recompute",
    "FULL_TOLERANCE",
    "SnapshotError",
    "write_snapshot",
    "load_snapshot",
]

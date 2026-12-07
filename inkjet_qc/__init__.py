"""离线喷码质检组件：几何校正、片段切分、CTC 概率矩阵、束解码、比对与多帧投票。"""

from .errors import InkjetQCError
from .generator import generate_dataset
from .pipeline import QualityPipeline, PipelineConfig

__all__ = [
    "InkjetQCError",
    "generate_dataset",
    "QualityPipeline",
    "PipelineConfig",
]

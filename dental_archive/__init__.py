"""口腔修复影像归档与压缩失真评估可集成组件。"""

from .config import DEFAULT_CONFIG, load_config
from .errors import ArchiveError
from .generator import SampleParams, SyntheticSample, generate_sample
from .pipeline import run_pipeline
from .registration import register_and_fuse

__version__ = "1.0.0"

__all__ = [
    "ArchiveError",
    "DEFAULT_CONFIG",
    "SampleParams",
    "SyntheticSample",
    "generate_sample",
    "load_config",
    "register_and_fuse",
    "run_pipeline",
]

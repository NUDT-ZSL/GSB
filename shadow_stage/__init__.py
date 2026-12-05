"""Public API for the shadow-stage rehearsal kernel."""

from .demo import DemoSession
from .engine import StageEngine
from .generator import canonical_json, generate_sample, write_sample
from .level import load_level, parse_level
from .model import (
    Attribution,
    DynamicObstacle,
    Level,
    Mission,
    PathPoint,
    PathResult,
    ReplanResult,
)
from .obstacles import ObstacleTimeline
from .runner import run_sample, run_sample_file
from .smoothing import segment_collisions, segment_is_clear, smooth_path

__all__ = [
    "Attribution",
    "DemoSession",
    "DynamicObstacle",
    "Level",
    "Mission",
    "ObstacleTimeline",
    "PathPoint",
    "PathResult",
    "ReplanResult",
    "StageEngine",
    "canonical_json",
    "generate_sample",
    "load_level",
    "parse_level",
    "run_sample",
    "run_sample_file",
    "segment_collisions",
    "segment_is_clear",
    "smooth_path",
    "write_sample",
]


"""Online index build demonstration for a local SQLite order database."""

from .config import load_configuration
from .pipeline import OnlineIndexPipeline

__all__ = ["OnlineIndexPipeline", "load_configuration"]

"""Deterministic offline product-quantization inverted retrieval kernel."""

from .config import Config
from .errors import DimensionSegmentError, PQRetrievalError

__version__ = "1.0.0"
__all__ = ["Config", "PQRetrievalError", "DimensionSegmentError", "__version__"]

"""Offline coastal shoreline-motion frame kernel.

The package converts one coastal observation image plus camera/motion/control
point metadata into a deterministic sequence of extrapolated frames, per-frame
pose and provenance records, seam/cross-frame metrics and a low-confidence
ledger.
"""

from .pipeline import generate_batch
from .verify import verify_batch

__all__ = ["generate_batch", "verify_batch"]
__version__ = "1.0.0"

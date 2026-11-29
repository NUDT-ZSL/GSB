"""Local vocal editing workbench."""

from .correction import correct_note
from .generate import generate_sample
from .pitch import PitchConfig, estimate_pitch
from .segmentation import segment_notes
from .service import WorkbenchService
from .stretch import psola_time_stretch

__all__ = [
    "PitchConfig",
    "WorkbenchService",
    "correct_note",
    "estimate_pitch",
    "generate_sample",
    "psola_time_stretch",
    "segment_notes",
]

"""Museum exhibit playout pipeline.

The package deliberately keeps all time calculations in integer ticks and
sample positions.  Floating point values are accepted only at the outer
configuration/report boundary.
"""

from .config import PIPELINE_VERSION

__all__ = ["PIPELINE_VERSION"]


"""rigcheck: marker-driven skeletal IK, skinning and defect diagnosis.

The package is fully local (NumPy + Pillow only).  The :mod:`rigcheck.generator`
module produces deterministic sample datasets; :mod:`rigcheck.cli` exposes the
command line entry point.
"""

__version__ = "1.0.0"

CANONICAL_COORDINATE_SYSTEM = "right_handed_y_up"
CANONICAL_UNITS = {"position": "m", "angle": "rad", "time": "s"}
DEFAULT_FPS = 30
DEFAULT_SEED = 20261206

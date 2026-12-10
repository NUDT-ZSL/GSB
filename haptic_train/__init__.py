"""Deterministic narrow-microbatch training kernel for tactile marker records."""

import os as _os

for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    _os.environ.setdefault(_variable, "1")

__version__ = "1.0.0"

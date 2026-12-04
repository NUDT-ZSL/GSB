"""Deterministic local GPU detection-request scheduling kernel.

The package uses only NumPy for integer vector accounting and the Python
standard library (including sqlite3) for persistence and reproducibility.
"""

__version__ = "1.0.0"
SCHEMA_VERSION = 1
DEFAULT_SEED = 20261205

BUSINESS_CODE_REQUEST = "E_REQ"
BUSINESS_CODE_NO_FIT = "E_NOFIT"

CATEGORY_INSTANCE = "INSTANCE_SHORTAGE"
CATEGORY_MEMORY = "MEMORY_SHORTAGE"
CATEGORY_PREEMPTION = "PREEMPTION_DELAY"

COMPUTE_UNITS_PER_SLOT = 1

"""Brush-depth field reconstruction kernel.

Public package for the calligraphy stroke-depth recovery pipeline:
fixed-seed sample generation, schema validation, hole classification,
anisotropic skeleton-seeded diffusion repair, independent reference
recomputation, overlap-order judgment and snapshot auditing.
"""

__version__ = "1.0.0"

SCHEMA_ERROR = "E_SCHEMA"
SNAPSHOT_ERROR = "E_SNAP"
ACCEPTANCE_ERROR = "E_ACCEPT"
IO_ERROR = "E_IO"

EXIT_OK = 0
EXIT_GENERIC = 1
EXIT_SCHEMA = 2
EXIT_IO = 3
EXIT_SNAPSHOT = 4
EXIT_ACCEPTANCE = 5

"""GSB seed-hall spatial audio pipeline.

Builds deterministic specimen sound-source objects from seed meshes and
layout samples, renders >=4 channel VBAP gains along a guide head track,
analyses azimuth energy bins and focus switches, replays routes for
consistency checks, and writes versioned snapshots plus a diagnostic view.
"""

__version__ = "1.0.0"
SCHEMA_VERSION = "gsb-seed-hall/1.0"

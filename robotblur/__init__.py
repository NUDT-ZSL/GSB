"""robotblur: deterministic robot-joint motion-blur teaching kernel.

Pipeline stages:
  generator  -> fixed-seed robot sequence + analytic cone-weighted truth
  schema     -> bundle loading / input validation
  motion     -> camera+depth reprojection motion vectors
  sampling   -> adaptive per-pixel temporal sample counts
  blur       -> cone-weighted reprojection accumulation + energy normalisation
  store      -> persistence + incremental (affected-pixel) recompute
  diagnostics -> PNG views with sampling / drift annotations
  verify     -> acceptance checks against the analytic truth
"""

from __future__ import annotations

__version__ = "1.0.0"
TOOL = "robotblur"
VERSION = __version__

# --- deterministic sample contract -------------------------------------
MASTER_SEED = 20261203
WIDTH = 320
HEIGHT = 240
N_FRAMES = 8
FRAME_DT = 0.12  # seconds between keyframe timestamps (10 fps-ish)

DEFAULT_EXPOSURE = 0.09  # seconds, centered on the frame timestamp
DEFAULT_MAX_SAMPLES = 64
DEFAULT_STEP_PX = 1.0  # max allowed displacement between adjacent samples (px)
DEFAULT_TRUTH_SUBSAMPLES = 48

DEFAULT_ANGULAR_SPEED = 2.8  # rad/s base of the seeded positive omega profile

# --- acceptance thresholds (documented and re-checked by verify) ---------
FAST_PATH_PX = 5.0  # full-exposure analytic path length -> fast region
MV_LEN_TOL_ABS_PX = 0.05
MV_LEN_TOL_REL = 0.02
MV_CONFIDENCE_MIN_MEAN = 0.90
BLUR_FAST_MAE_TOL_255 = 6.0
BLUR_FAST_P99_TOL_255 = 80.0
DRIFT_PIXEL_TOL_255 = 16.0
QUANT_STEP_255 = 1.0

# --- validation bounds ---------------------------------------------------
EXPOSURE_MIN_S = 1.0e-4
EXPOSURE_MAX_S = 0.25
MAX_SAMPLES_MIN = 1
MAX_SAMPLES_MAX = 256
STEP_PX_MIN = 0.05
STEP_PX_MAX = 32.0

# --- process exit codes --------------------------------------------------
EXIT_OK = 0
EXIT_USAGE = 2
EXIT_ACCEPTANCE = 5
EXIT_GENERIC = 1
EXIT_EXPOSURE = 10
EXIT_ANGULAR_SPEED = 11
EXIT_BUFFER_MISSING = 12
EXIT_BASELINE_ORDER = 13
EXIT_SCHEMA = 14
EXIT_CONFIG = 15
EXIT_INTEGRITY = 16
EXIT_INJECTION = 17

# --- machine-readable business codes -------------------------------------
E_EXPOSURE_RANGE = "E_EXPOSURE_RANGE"
E_ANGULAR_SPEED = "E_ANGULAR_SPEED_INVALID"
E_BUFFER_MISSING = "E_BUFFER_MISSING"
E_BASELINE_ORDER = "E_BASELINE_ORDER"
E_SCHEMA = "E_SCHEMA"
E_CONFIG = "E_CONFIG"
E_INTEGRITY = "E_INTEGRITY"
E_INJECTION = "E_INJECTION_FAILED"

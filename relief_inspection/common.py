"""Shared constants, business codes and helpers."""

FORMAT_VERSION = 1

# Business codes
E_INPUT = "E_INPUT"        # missing / inconsistent inputs, photo rejected
E_VERSION = "E_VERSION"    # incompatible persisted record version
E_DEPTH = "E_DEPTH"        # keypoint rejected: negative depth / out of bounds
W_COND = "W_COND"          # numerical conditioning warning on scale solve
E_HOLDOUT = "E_HOLDOUT"    # holdout verification failed -> unusable result

# Scale-solve thresholds
COND_GEOMETRY_THRESHOLD = 1.0e4
LEVERAGE_FACTOR = 3.0
SCALE_REL_UNC_THRESHOLD = 0.05
OUTLIER_ROBUST_WEIGHT = 0.5
HUBER_C = 2.5
IRLS_ITERS = 10

# Holdout verification thresholds
HOLDOUT_BIAS_THRESHOLD = 0.05
HOLDOUT_RMS_THRESHOLD = 0.08


class InputError(Exception):
    def __init__(self, reason, code=E_INPUT):
        super().__init__(reason)
        self.code = code
        self.reason = reason


class VersionError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.code = E_VERSION
        self.reason = reason


def to_native(obj):
    """Recursively convert numpy scalars/arrays to plain python for JSON."""
    import numpy as np

    if isinstance(obj, dict):
        return {str(k): to_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_native(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [to_native(v) for v in obj.tolist()]
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj

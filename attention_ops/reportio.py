"""JSON serialization helpers for NumPy arrays and non-finite values.

The report uses JSON's finite-number subset. By convention, negative infinity
logsumexp values for fully masked rows are serialized as ``null``; the report
metadata records this mapping explicitly.
"""

import numpy as np


def to_jsonable(obj):
    """Recursively convert NumPy/scalar values into JSON-serializable values."""
    if isinstance(obj, dict):
        return {str(key): to_jsonable(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(value) for value in obj]
    if isinstance(obj, np.ndarray):
        return to_jsonable(obj.tolist())
    if isinstance(obj, (np.floating, float)):
        value = float(obj)
        if np.isnan(value):
            return "NaN"
        if np.isposinf(value):
            return "Infinity"
        if np.isneginf(value):
            return None
        return value
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj

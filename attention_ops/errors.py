"""Business error codes and JSON error envelope construction."""

ERROR_CODES = {
    "NOT_2D_ARRAY": 1001,
    "NON_MATCHING_KV_ROWS": 1002,
    "NON_MATCHING_QK_DIM": 1003,
    "UNSUPPORTED_DTYPE": 1004,
    "INVALID_PRECISION": 1005,
    "INVALID_CHUNK_SIZE": 1006,
    "EMPTY_MATRIX": 1007,
}


def make_error(code, message, details=None):
    """Return a structured business error; no numeric computation is started."""
    payload = {
        "ok": False,
        "error_code": ERROR_CODES[code],
        "error_name": code,
        "message": message,
    }
    if details is not None:
        payload["details"] = details
    return payload

"""Business error codes and exception type."""


class BusinessError(Exception):
    """Exception carrying a stable business error code."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details or {}


# Snapshot versions not monotonic / write sequence broken / illegal event.
E_SNAPSHOT_INCONSISTENT = "E_SNAPSHOT_INCONSISTENT"
# A block still referenced by a live snapshot or latest reader is missing.
E_BLOCK_MISSING = "E_BLOCK_MISSING"
# Merge eligibility gate failed: an un-reclaimed deleted-exclusive block remains.
E_MERGE_BLOCKED = "E_MERGE_BLOCKED"
# Persisted state does not match the analysis input.
E_STATE_CORRUPT = "E_STATE_CORRUPT"

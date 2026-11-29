"""Integer business codes shared by revision validation and reports."""

from __future__ import annotations

OK = 0

# Revision rejection codes (requirement 6).
ERR_SKIN_FIELD_UNKNOWN = 1001
ERR_LAYER_OUT_OF_RANGE = 1002
ERR_ELEMENT_NOT_FOUND = 1003
ERR_FRAME_OUT_OF_RANGE = 1004
ERR_BASELINE_STALE = 1005
ERR_REVISION_MALFORMED = 1006
ERR_BLOCK_BUDGET_EXCEEDED = 1007

ERROR_MESSAGES = {
    OK: "ok",
    ERR_SKIN_FIELD_UNKNOWN: "revision references an unknown skin field",
    ERR_LAYER_OUT_OF_RANGE: "revision references a non-existent fractal layer",
    ERR_ELEMENT_NOT_FOUND: "revision references an unknown path element id",
    ERR_FRAME_OUT_OF_RANGE: "revision references a frame outside the project",
    ERR_BASELINE_STALE: "revision baseline version does not match committed state",
    ERR_REVISION_MALFORMED: "revision payload is missing required fields",
    ERR_BLOCK_BUDGET_EXCEEDED: "texture block exceeds the per-thread memory budget",
}

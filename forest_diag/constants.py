"""Shared constants for the diagnostics workbench."""

from __future__ import annotations

FORMAT_VERSION = "forest-diagnosis/v1"
DEFAULT_SEED = 20261129
DEFAULT_OUTPUT_DIR = "sample_output"

STATUS_OK = "完好"
STATUS_CHECKSUM = "校验和不符"
STATUS_HEADER = "页头损坏"
STATUS_TRUNCATED = "记录截断"

RECOVERY_FULL = "可完整恢复"
RECOVERY_PARTIAL = "部分字段恢复"
RECOVERY_NONE = "不可恢复"

REQUIRED_HEADER_FIELDS = (
    "magic",
    "schema_version",
    "page_no",
    "page_type",
    "flags",
    "slot_count",
    "header_len",
    "free_start",
    "free_end",
    "checksum",
    "parent_page",
    "left_leaf",
    "right_leaf",
)

REQUIRED_RECORD_FIELDS = (
    "key",
    "logical_time",
    "ranger",
    "route",
    "event",
    "comm_seq",
    "record_crc",
)

RECORD_DATA_FIELDS = (
    "logical_time",
    "ranger",
    "route",
    "event",
    "comm_seq",
)

KEY_PATTERN = r"^[PC][0-9]{7}$"


"""Three historical schema versions and normalization to the unified model.

The three archived generations differ in three axes that all have to be
normalized before vectorized execution:

* field naming (English snake_case / pinyin / abbreviated),
* source-flag encoding (string codes / digits / compact chars),
* observation-time scale (epoch seconds / 100-ms ticks / ISO strings).

The unified internal model always exposes the same five column names and a
single null-bit encoding, while retaining every raw-to-unified mapping so the
version difference report is auditable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np

# ---------------------------------------------------------------------------
# Unified model constants
# ---------------------------------------------------------------------------

U_SITE = "site_id"
U_POLLUTANT = "pollutant"
U_OBS_TIME = "obs_time"  # epoch seconds, integer
U_CONC = "concentration"  # float mg/m3
U_SOURCE = "source"  # 0 = realtime, 1 = backfill

UNIFIED_COLUMNS = (U_SITE, U_POLLUTANT, U_OBS_TIME, U_CONC, U_SOURCE)

SOURCE_REALTIME = 0
SOURCE_BACKFILL = 1

# Pollutant identity always collapses to these stable integer codes.
POLLUTANT_CODES = {
    "PM25": 0,
    "PM10": 1,
    "SO2": 2,
    "NO2": 3,
    "O3": 4,
    "CO": 5,
}
POLLUTANT_NAMES = {code: name for name, code in POLLUTANT_CODES.items()}


@dataclass(frozen=True)
class SchemaSpec:
    """Static description of one archived schema generation."""

    version: str
    field_names: dict[str, str]  # unified name -> raw column name
    null_encoding: str
    source_encoding: dict[Any, int]
    time_scale: str
    pollutant_codes: dict[Any, int]

    def raw_name(self, unified: str) -> str:
        return self.field_names[unified]


SCHEMAS: dict[str, SchemaSpec] = {
    "v1": SchemaSpec(
        version="v1",
        field_names={
            U_SITE: "station_id",
            U_POLLUTANT: "pollutant_type",
            U_OBS_TIME: "obs_logical_time",
            U_CONC: "reading",
            U_SOURCE: "data_source",
        },
        # Raw "reading" is NaN for missing values; null flag is derived.
        null_encoding="nan_sentinel",
        source_encoding={"RT": SOURCE_REALTIME, "BF": SOURCE_BACKFILL},
        time_scale="epoch_seconds",
        pollutant_codes={
            "PM2.5": 0,
            "PM10": 1,
            "SO2": 2,
            "NO2": 3,
            "O3": 4,
            "CO": 5,
        },
    ),
    "v2": SchemaSpec(
        version="v2",
        field_names={
            U_SITE: "zhandian",
            U_POLLUTANT: "wuranwu",
            U_OBS_TIME: "luojishike",
            U_CONC: "nongdu",
            U_SOURCE: "laiyuan",
        },
        # Raw block carries an explicit per-row marker: 1 means missing.
        null_encoding="explicit_flag_1_is_null",
        source_encoding={0: SOURCE_REALTIME, 1: SOURCE_BACKFILL},
        # Integer ticks of 100 ms since the epoch.
        time_scale="epoch_centiseconds",
        pollutant_codes={
            1: 0,
            2: 1,
            3: 2,
            4: 3,
            5: 4,
            6: 5,
        },
    ),
    "v3": SchemaSpec(
        version="v3",
        field_names={
            U_SITE: "site",
            U_POLLUTANT: "pol",
            U_OBS_TIME: "ts",
            U_CONC: "conc",
            U_SOURCE: "src",
        },
        # Raw block carries an explicit per-row marker: 0 means missing.
        null_encoding="explicit_flag_0_is_null",
        source_encoding={"R": SOURCE_REALTIME, "B": SOURCE_BACKFILL},
        # ISO-8601 strings with an explicit UTC offset.
        time_scale="iso8601_string",
        pollutant_codes={
            "p25": 0,
            "p10": 1,
            "so2": 2,
            "no2": 3,
            "o3": 4,
            "co": 5,
        },
    ),
}


@dataclass
class RawBlock:
    """A columnar block exactly as it appears in one archived generation."""

    block_id: str
    version: str
    site_id: int
    pollutant: int
    columns: dict[str, np.ndarray]
    # v2/v3 explicit null flags; absent for v1 (NaN / -1 sentinels).
    null_flags: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def n_rows(self) -> int:
        spec = SCHEMAS[self.version]
        return len(self.columns[spec.raw_name(U_SITE)])


@dataclass
class UnifiedBlock:
    """Normalized columnar model shared by every execution operator."""

    block_id: str
    version: str
    n_rows: int
    columns: dict[str, np.ndarray]  # unified name -> typed 1-D array
    null_masks: dict[str, np.ndarray]  # unified name -> bool array, True = null
    field_mapping: dict[str, str]  # unified name -> raw field name
    time_alignment: list[dict[str, Any]]
    null_encoding: str

    def __len__(self) -> int:
        return self.n_rows


def _decode_time(spec: SchemaSpec, raw: np.ndarray) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Normalize every time scale to integer epoch seconds, recording alignment.

    Null rows are returned as ``-1`` placeholders together with a boolean mask;
    the caller stores the mask in the unified null bitmap.
    """
    alignment: list[dict[str, Any]] = []
    if spec.time_scale == "epoch_seconds":
        raw_int = np.asarray(raw, dtype=np.int64)
        null_mask = raw_int < 0
        seconds = np.where(null_mask, -1, raw_int).astype(np.int64)
    elif spec.time_scale == "epoch_centiseconds":
        raw_int = np.asarray(raw, dtype=np.int64)
        null_mask = raw_int < 0
        safe = np.where(null_mask, 0, raw_int)
        seconds = np.where(null_mask, -1, safe // 10).astype(np.int64)
        for idx in np.flatnonzero(raw_int % 10 != 0)[:8]:
            if null_mask[idx]:
                continue
            alignment.append(
                {
                    "row": int(idx),
                    "raw": int(raw_int[idx]),
                    "aligned_epoch_seconds": int(seconds[idx]),
                    "note": "centisecond tick floored to whole second",
                }
            )
    elif spec.time_scale == "iso8601_string":
        seconds = np.empty(len(raw), dtype=np.int64)
        null_mask = np.zeros(len(raw), dtype=bool)
        for idx, value in enumerate(np.asarray(raw)):
            if value == "" or value is None:
                null_mask[idx] = True
                seconds[idx] = -1
                continue
            dt = datetime.fromisoformat(str(value))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            epoch = int(dt.timestamp())
            seconds[idx] = epoch
            if dt.microsecond:
                alignment.append(
                    {
                        "row": idx,
                        "raw": str(value),
                        "aligned_epoch_seconds": epoch,
                        "note": "sub-second component floored to whole second",
                    }
                )
    else:  # pragma: no cover - guarded by schema construction
        raise ValueError(f"unsupported time scale: {spec.time_scale}")
    return seconds, null_mask, alignment


def _decode_source(spec: SchemaSpec, raw: np.ndarray) -> np.ndarray:
    out = np.empty(len(raw), dtype=np.int8)
    for idx, value in enumerate(np.asarray(raw)):
        key = value.item() if isinstance(value, np.generic) else value
        out[idx] = spec.source_encoding[key]
    return out


def _decode_pollutant(spec: SchemaSpec, raw: np.ndarray) -> np.ndarray:
    table = spec.pollutant_codes
    out = np.empty(len(raw), dtype=np.int8)
    for idx, value in enumerate(np.asarray(raw)):
        key = value.item() if isinstance(value, np.generic) else value
        out[idx] = table[key]
    return out


def normalize_block(block: RawBlock) -> UnifiedBlock:
    """Convert one raw columnar block into the unified internal model."""
    spec = SCHEMAS[block.version]
    n_rows = block.n_rows
    unified: dict[str, np.ndarray] = {}
    null_masks: dict[str, np.ndarray] = {}

    raw_site = block.columns[spec.raw_name(U_SITE)]
    unified[U_SITE] = np.asarray(raw_site, dtype=np.int64)
    null_masks[U_SITE] = np.zeros(n_rows, dtype=bool)

    unified[U_POLLUTANT] = _decode_pollutant(
        spec, block.columns[spec.raw_name(U_POLLUTANT)]
    )
    null_masks[U_POLLUTANT] = np.zeros(n_rows, dtype=bool)

    raw_time = block.columns[spec.raw_name(U_OBS_TIME)]
    if spec.version == "v1":
        unified[U_OBS_TIME], time_null, alignment = _decode_time(spec, raw_time)
    else:
        time_flag = np.asarray(block.null_flags[spec.raw_name(U_OBS_TIME)], dtype=np.int8)
        null_value = 1 if spec.null_encoding == "explicit_flag_1_is_null" else 0
        decoded, _, alignment = _decode_time(spec, raw_time)
        time_null = time_flag == null_value
        unified[U_OBS_TIME] = np.where(time_null, -1, decoded).astype(np.int64)
    null_masks[U_OBS_TIME] = time_null

    raw_conc = block.columns[spec.raw_name(U_CONC)]
    conc = np.asarray(raw_conc, dtype=np.float64)
    if spec.null_encoding == "nan_sentinel":
        conc_null = np.isnan(conc)
        unified[U_CONC] = np.where(conc_null, np.nan, conc)
    else:
        flag = np.asarray(block.null_flags[spec.raw_name(U_CONC)], dtype=np.int8)
        null_value = 1 if spec.null_encoding == "explicit_flag_1_is_null" else 0
        conc_null = flag == null_value
        unified[U_CONC] = np.where(conc_null, np.nan, conc)
    null_masks[U_CONC] = conc_null

    unified[U_SOURCE] = _decode_source(spec, block.columns[spec.raw_name(U_SOURCE)])
    null_masks[U_SOURCE] = np.zeros(n_rows, dtype=bool)

    return UnifiedBlock(
        block_id=block.block_id,
        version=block.version,
        n_rows=n_rows,
        columns=unified,
        null_masks=null_masks,
        field_mapping=dict(spec.field_names),
        time_alignment=alignment,
        null_encoding=spec.null_encoding,
    )


def version_difference_report(blocks: list[RawBlock]) -> list[dict[str, Any]]:
    """Emit one auditable entry per schema version actually present."""
    seen: dict[str, SchemaSpec] = {}
    for block in blocks:
        seen.setdefault(block.version, SCHEMAS[block.version])
    report: list[dict[str, Any]] = []
    for version in sorted(seen):
        spec = seen[version]
        report.append(
            {
                "version": version,
                "field_mapping": dict(spec.field_names),
                "null_encoding": spec.null_encoding,
                "source_encoding": {
                    str(key): value for key, value in spec.source_encoding.items()
                },
                "time_scale": spec.time_scale,
                "pollutant_codes": {
                    str(key): value for key, value in spec.pollutant_codes.items()
                },
                "unified_columns": list(UNIFIED_COLUMNS),
                "unified_null_bit": "True means the cell is missing",
                "unified_source": {
                    "realtime": SOURCE_REALTIME,
                    "backfill": SOURCE_BACKFILL,
                },
            }
        )
    return report

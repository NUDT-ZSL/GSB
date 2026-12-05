"""Deterministic generator of columnar monitoring blocks and arrivals.

Everything derives from a single fixed integer seed so the engine can be run
offline repeatedly with byte-identical inputs.  The generator embeds a full
ground-truth table (raw row values, source flag, logical observation time and
the block-local/global row identity) alongside the schema-versioned columnar
blocks, which is what acceptance checks compare against.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from .schema import (
    POLLUTANT_CODES,
    RawBlock,
    SCHEMAS,
    SOURCE_BACKFILL,
    SOURCE_REALTIME,
    U_CONC,
    U_OBS_TIME,
    U_POLLUTANT,
    U_SITE,
    U_SOURCE,
)

BASE_EPOCH = int(datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp())

# Reference hourly limit values (mg/m3) used for exceedance aggregation.
POLLUTANT_LIMITS = {
    "PM25": 0.075,
    "PM10": 0.150,
    "SO2": 0.500,
    "NO2": 0.200,
    "O3": 0.200,
    "CO": 10.0,
}


@dataclass(frozen=True)
class TruthRow:
    """One observation as the generator intended it, before schema encoding."""

    global_id: int
    block_id: str
    local_row: int
    site_id: int
    pollutant: int
    obs_time: int  # epoch seconds, -1 means missing
    concentration: float  # NaN means missing
    source: int
    batch_id: str = ""  # backfill batch id, or "" for realtime
    is_duplicate: bool = False  # physical copy created by a repeated arrival
    origin_local_row: int = -1  # local row of the first-seen observation


@dataclass(frozen=True)
class ArrivalEvent:
    """A delivery event of one realtime row or one backfill batch."""

    arrival_id: int
    block_id: str
    kind: str  # "realtime" | "backfill" | "backfill_duplicate"
    batch_id: str
    local_rows: tuple[int, ...]
    is_duplicate_of: str


@dataclass
class GeneratedDataset:
    seed: int
    blocks: list[RawBlock]
    truth: list[TruthRow]
    arrivals: list[ArrivalEvent]
    block_offsets: dict[str, int]
    n_rows: int
    params: dict[str, int] = field(default_factory=dict)

    def block_of_global(self, global_id: int) -> tuple[RawBlock, int]:
        for block in self.blocks:
            offset = self.block_offsets[block.block_id]
            if offset <= global_id < offset + block.n_rows:
                return block, global_id - offset
        raise IndexError(f"global id out of range: {global_id}")


def _concentration(rng: np.random.Generator, pollutant_name: str) -> float:
    limit = POLLUTANT_LIMITS[pollutant_name]
    # Roughly 20% of observations sit above the reference limit.
    if rng.random() < 0.2:
        return float(round(limit * rng.uniform(1.05, 1.6), 4))
    return float(round(limit * rng.uniform(0.15, 0.95), 4))


def _v1_block(block_id: str, site_id: int, pollutant: int, rows: list[TruthRow]) -> RawBlock:
    spec = SCHEMAS["v1"]
    name = {code: name for name, code in POLLUTANT_CODES.items()}[pollutant]
    v1_pollutant = {"PM25": "PM2.5"}.get(name, name)
    columns = {
        spec.raw_name(U_SITE): np.array([r.site_id for r in rows], dtype=np.int64),
        spec.raw_name(U_POLLUTANT): np.array([v1_pollutant] * len(rows)),
        spec.raw_name(U_OBS_TIME): np.array(
            [r.obs_time for r in rows], dtype=np.int64
        ),
        spec.raw_name(U_CONC): np.array(
            [np.nan if np.isnan(r.concentration) else r.concentration for r in rows],
            dtype=np.float64,
        ),
        spec.raw_name(U_SOURCE): np.array(
            ["RT" if r.source == SOURCE_REALTIME else "BF" for r in rows]
        ),
    }
    return RawBlock(block_id=block_id, version="v1", site_id=site_id,
                    pollutant=pollutant, columns=columns)


def _v2_block(block_id: str, site_id: int, pollutant: int, rows: list[TruthRow]) -> RawBlock:
    spec = SCHEMAS["v2"]
    # Pollutant codes are 1..6 in v2, unified codes are 0..5.
    v2_code = pollutant + 1
    ticks = np.array(
        [r.obs_time * 10 if r.obs_time >= 0 else -1 for r in rows], dtype=np.int64
    )
    columns = {
        spec.raw_name(U_SITE): np.array([r.site_id for r in rows], dtype=np.int64),
        spec.raw_name(U_POLLUTANT): np.array([v2_code] * len(rows), dtype=np.int8),
        spec.raw_name(U_OBS_TIME): ticks,
        spec.raw_name(U_CONC): np.array(
            [0.0 if np.isnan(r.concentration) else r.concentration for r in rows],
            dtype=np.float64,
        ),
        spec.raw_name(U_SOURCE): np.array(
            [r.source for r in rows], dtype=np.int8
        ),
    }
    null_flags = {
        spec.raw_name(U_CONC): np.array(
            [1 if np.isnan(r.concentration) else 0 for r in rows], dtype=np.int8
        ),
        spec.raw_name(U_OBS_TIME): np.array(
            [1 if r.obs_time < 0 else 0 for r in rows], dtype=np.int8
        ),
    }
    return RawBlock(block_id=block_id, version="v2", site_id=site_id,
                    pollutant=pollutant, columns=columns, null_flags=null_flags)


def _v3_block(block_id: str, site_id: int, pollutant: int, rows: list[TruthRow]) -> RawBlock:
    spec = SCHEMAS["v3"]
    name = {code: name for name, code in POLLUTANT_CODES.items()}[pollutant]
    v3_name = {
        "PM25": "p25",
        "PM10": "p10",
        "SO2": "so2",
        "NO2": "no2",
        "O3": "o3",
        "CO": "co",
    }[name]
    iso_values = []
    for row in rows:
        if row.obs_time < 0:
            iso_values.append("")
            continue
        dt = datetime.fromtimestamp(row.obs_time, tz=timezone.utc)
        iso_values.append(dt.isoformat())
    columns = {
        spec.raw_name(U_SITE): np.array([r.site_id for r in rows], dtype=np.int64),
        spec.raw_name(U_POLLUTANT): np.array([v3_name] * len(rows)),
        spec.raw_name(U_OBS_TIME): np.array(iso_values),
        spec.raw_name(U_CONC): np.array(
            [0.0 if np.isnan(r.concentration) else r.concentration for r in rows],
            dtype=np.float64,
        ),
        spec.raw_name(U_SOURCE): np.array(
            ["R" if r.source == SOURCE_REALTIME else "B" for r in rows]
        ),
    }
    null_flags = {
        # v3 uses 0 = null, 1 = present.
        spec.raw_name(U_CONC): np.array(
            [0 if np.isnan(r.concentration) else 1 for r in rows], dtype=np.int8
        ),
        spec.raw_name(U_OBS_TIME): np.array(
            [0 if r.obs_time < 0 else 1 for r in rows], dtype=np.int8
        ),
    }
    return RawBlock(block_id=block_id, version="v3", site_id=site_id,
                    pollutant=pollutant, columns=columns, null_flags=null_flags)


_BLOCK_BUILDERS = {"v1": _v1_block, "v2": _v2_block, "v3": _v3_block}


def generate_dataset(
    seed: int = 20260101,
    n_sites: int = 5,
    n_pollutants: int = 6,
    n_hours: int = 24,
    null_conc_rate: float = 0.08,
    null_time_rate: float = 0.03,
    null_dense: bool = False,
    backfill_batch_size: int = 4,
    duplicate_rate: float = 0.25,
) -> GeneratedDataset:
    """Build the full deterministic dataset from one integer seed.

    Pass 1 creates the canonical hourly observations and decides, using only
    the seeded RNG, which backfill batches repeat.  Pass 2 materializes every
    repeated arrival as an additional physical row (appended to its block) and
    assigns global ids in one contiguous sweep, so ids never collide.
    """
    rng = np.random.default_rng(seed)
    if null_dense:
        null_conc_rate = 0.45
        null_time_rate = 0.25

    versions = ("v1", "v2", "v3")
    pollutant_names = list(POLLUTANT_CODES)

    # --- Pass 1: canonical observations and duplicate decisions ----------
    logical_blocks: list[tuple[str, int, int, list[TruthRow]]] = []
    for site_idx in range(n_sites):
        site_id = 100 + site_idx
        for pol_idx in range(n_pollutants):
            name = pollutant_names[pol_idx]
            block_id = f"BLK-{site_id}-{name}"
            base_rows: list[TruthRow] = []
            for hour in range(n_hours):
                obs_time = BASE_EPOCH + hour * 3600
                # The overnight window (02:00-05:00) is backfilled after a
                # link outage; daytime observations arrive in real time.
                source = SOURCE_BACKFILL if 2 <= hour <= 5 else SOURCE_REALTIME
                is_conc_null = rng.random() < null_conc_rate
                is_time_null = rng.random() < null_time_rate
                concentration = (
                    float("nan") if is_conc_null else _concentration(rng, name)
                )
                base_rows.append(
                    TruthRow(
                        global_id=-1,
                        block_id=block_id,
                        local_row=hour,
                        site_id=site_id,
                        pollutant=pol_idx,
                        obs_time=-1 if is_time_null else obs_time,
                        concentration=concentration,
                        source=source,
                    )
                )
            logical_blocks.append((block_id, site_id, pol_idx, base_rows))

    duplicate_plan: dict[str, list[tuple[str, tuple[int, ...]]]] = {}
    for block_id, _site_id, _pollutant, base_rows in logical_blocks:
        backfill_rows = [row for row in base_rows if row.source == SOURCE_BACKFILL]
        planned: list[tuple[str, tuple[int, ...]]] = []
        batch_index = 0
        for start in range(0, len(backfill_rows), backfill_batch_size):
            batch_rows = backfill_rows[start : start + backfill_batch_size]
            batch_id = f"{block_id}-BF{batch_index:02d}"
            for row in batch_rows:
                object.__setattr__(row, "batch_id", batch_id)
            if rng.random() < duplicate_rate:
                planned.append(
                    (
                        f"{batch_id}-DUP",
                        tuple(row.local_row for row in batch_rows),
                    )
                )
            batch_index += 1
        duplicate_plan[block_id] = planned

    # --- Pass 2: physical rows with unique contiguous global ids ---------
    truth: list[TruthRow] = []
    block_specs: list[tuple[str, int, int, list[TruthRow]]] = []
    global_id = 0
    for block_id, site_id, pollutant, base_rows in logical_blocks:
        physical: list[TruthRow] = []
        for row in base_rows:
            physical.append(
                TruthRow(
                    global_id=global_id,
                    block_id=block_id,
                    local_row=len(physical),
                    site_id=row.site_id,
                    pollutant=row.pollutant,
                    obs_time=row.obs_time,
                    concentration=row.concentration,
                    source=row.source,
                    batch_id=row.batch_id,
                )
            )
            global_id += 1
        origin_by_local = {row.local_row: row for row in base_rows}
        for dup_batch_id, origin_locals in duplicate_plan[block_id]:
            for origin_local in origin_locals:
                origin = origin_by_local[origin_local]
                physical.append(
                    TruthRow(
                        global_id=global_id,
                        block_id=block_id,
                        local_row=len(physical),
                        site_id=site_id,
                        pollutant=pollutant,
                        obs_time=origin.obs_time,
                        concentration=origin.concentration,
                        source=origin.source,
                        batch_id=dup_batch_id,
                        is_duplicate=True,
                        origin_local_row=origin_local,
                    )
                )
                global_id += 1
        block_specs.append((block_id, site_id, pollutant, physical))
        truth.extend(physical)

    # --- Schema-versioned columnar encoding ------------------------------
    raw_blocks: list[RawBlock] = []
    block_offsets: dict[str, int] = {}
    offset = 0
    for spec_idx, (block_id, site_id, pollutant, rows) in enumerate(block_specs):
        version = versions[spec_idx % len(versions)]
        raw_blocks.append(
            _BLOCK_BUILDERS[version](block_id, site_id, pollutant, rows)
        )
        block_offsets[block_id] = offset
        offset += len(rows)

    # --- Arrival events ---------------------------------------------------
    arrivals: list[ArrivalEvent] = []
    arrival_id = 0
    physical_by_block = {
        block_id: rows for block_id, _, _, rows in block_specs
    }
    for block_id, _site_id, _pollutant, base_rows in logical_blocks:
        physical = physical_by_block[block_id]
        for row in physical:
            if row.source == SOURCE_REALTIME:
                arrivals.append(
                    ArrivalEvent(
                        arrival_id=arrival_id,
                        block_id=block_id,
                        kind="realtime",
                        batch_id="",
                        local_rows=(row.local_row,),
                        is_duplicate_of="",
                    )
                )
                arrival_id += 1
        backfill_batches: dict[str, list[int]] = {}
        for row in physical:
            if row.source == SOURCE_BACKFILL and not row.is_duplicate:
                backfill_batches.setdefault(row.batch_id, []).append(row.local_row)
        for batch_id in sorted(backfill_batches):
            arrivals.append(
                ArrivalEvent(
                    arrival_id=arrival_id,
                    block_id=block_id,
                    kind="backfill",
                    batch_id=batch_id,
                    local_rows=tuple(backfill_batches[batch_id]),
                    is_duplicate_of="",
                )
            )
            arrival_id += 1
        for dup_batch_id, origin_locals in duplicate_plan[block_id]:
            copy_locals = tuple(
                row.local_row
                for row in physical
                if row.is_duplicate and row.batch_id == dup_batch_id
            )
            arrivals.append(
                ArrivalEvent(
                    arrival_id=arrival_id,
                    block_id=block_id,
                    kind="backfill_duplicate",
                    batch_id=dup_batch_id,
                    local_rows=copy_locals,
                    is_duplicate_of=dup_batch_id[:-4],
                )
            )
            arrival_id += 1

    return GeneratedDataset(
        seed=seed,
        blocks=raw_blocks,
        truth=truth,
        arrivals=arrivals,
        block_offsets=block_offsets,
        n_rows=len(truth),
        params={
            "n_sites": n_sites,
            "n_pollutants": n_pollutants,
            "n_hours": n_hours,
            "backfill_batch_size": backfill_batch_size,
            "null_dense": int(null_dense),
        },
    )

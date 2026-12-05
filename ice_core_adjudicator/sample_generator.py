from __future__ import annotations

import argparse
import random
from pathlib import Path
from typing import Any

from .io_utils import ensure_directory, write_csv, write_json, write_jsonl


DEFAULT_SEED = 20261206
BASE_BARCODE_CODE = 9_000_000_000

SITES = ("Dome-A", "Dome-B", "Summit-C", "Deep-Trench-D")
SAMPLE_TYPES = ("ice-core", "firn", "ice-core", "deep-ice")

ANCHOR_GROUPS: list[tuple[int, str, str, float, str]] = [
    # Chain A: same low two bits (prefix 0), then repeatedly exercises
    # bit 2, bit 3 and bit 4 splits and directory doublings.
    (0, "BATCH-01", "Dome-A", 118.4, "chain-a-prefix0"),
    (4, "BATCH-01", "Dome-A", 121.7, "chain-a-prefix0"),
    (8, "BATCH-01", "Dome-A", 126.2, "chain-a-prefix0"),
    (12, "BATCH-01", "Dome-A", 130.9, "chain-a-prefix0"),
    (16, "BATCH-01", "Dome-A", 135.6, "chain-a-prefix0-trigger"),
    (32, "BATCH-02", "Dome-A", 242.1, "chain-a-prefix0"),
    (64, "BATCH-02", "Dome-A", 268.8, "chain-a-prefix0-trigger"),
    (128, "BATCH-03", "Deep-Trench-D", 412.3, "chain-a-prefix0-trigger"),
    # Initial directory slot 1: depth-two bucket splits after D has grown.
    (1, "BATCH-03", "Dome-B", 154.2, "group-b-prefix1"),
    (5, "BATCH-03", "Dome-B", 158.5, "group-b-prefix1"),
    (9, "BATCH-03", "Dome-B", 163.1, "group-b-prefix1"),
    (13, "BATCH-03", "Dome-B", 167.4, "group-b-prefix1"),
    (17, "BATCH-03", "Dome-B", 171.8, "group-b-prefix1-trigger"),
    # Initial slot 2.
    (2, "BATCH-04", "Summit-C", 198.6, "group-c-prefix2"),
    (6, "BATCH-04", "Summit-C", 202.9, "group-c-prefix2"),
    (10, "BATCH-04", "Summit-C", 207.2, "group-c-prefix2"),
    (14, "BATCH-04", "Summit-C", 211.5, "group-c-prefix2"),
    (18, "BATCH-04", "Summit-C", 216.0, "group-c-prefix2-trigger"),
    # Initial slot 3.
    (3, "BATCH-04", "Deep-Trench-D", 301.7, "group-d-prefix3"),
    (7, "BATCH-04", "Deep-Trench-D", 306.4, "group-d-prefix3"),
    (11, "BATCH-04", "Deep-Trench-D", 311.1, "group-d-prefix3"),
    (15, "BATCH-04", "Deep-Trench-D", 315.8, "group-d-prefix3"),
    (19, "BATCH-04", "Deep-Trench-D", 320.5, "group-d-prefix3-trigger"),
]


def barcode_for_low(low_byte: int) -> str:
    return f"IC-{BASE_BARCODE_CODE + low_byte:010d}"


def make_location(index: int) -> dict[str, str]:
    container_index = index // 12
    position = index % 12 + 1
    rack = container_index // 4 + 1
    shelf = container_index % 4 + 1
    box = position // 4 + 1
    slot = position % 4 + 1
    return {
        "container_id": f"C-{container_index + 1:03d}",
        "rack": f"R{rack}",
        "shelf": f"S{shelf}",
        "box": f"B{box:02d}",
        "slot": f"P{slot:02d}",
        "container_location": (
            f"C-{container_index + 1:03d}/R{rack}/S{shelf}/B{box:02d}/P{slot:02d}"
        ),
    }


def _build_filler_lows(seed: int) -> tuple[list[int], list[int]]:
    rng = random.Random(seed)
    anchor_lows = {item[0] for item in ANCHOR_GROUPS}
    pool = [
        low
        for low in range(256)
        if low not in anchor_lows and low != 96 and (low & 0x1F) != 0
    ]
    random_lows = rng.sample(pool, 23)
    return random_lows[:18], random_lows[18:] + [96]


def generate_sample_dataset(data_dir: Path | str, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    data_path = ensure_directory(Path(data_dir))
    b05_lows, b06_lows = _build_filler_lows(seed)

    canonical_plan: list[dict[str, Any]] = []
    seen_barcodes: set[str] = set()

    def add_canonical(low: int, batch_id: str, site: str, depth: float, hint: str) -> dict[str, Any]:
        barcode = barcode_for_low(low)
        if barcode in seen_barcodes:
            raise ValueError(f"duplicate canonical barcode in generator: {barcode}")
        seen_barcodes.add(barcode)
        record = {
            "barcode": barcode,
            "barcode_key": BASE_BARCODE_CODE + low,
            "batch_id": batch_id,
            "drill_site": site,
            "core_depth_m": round(depth, 2),
            "sample_type": "deep-ice" if depth >= 240 else SAMPLE_TYPES[len(canonical_plan) % len(SAMPLE_TYPES)],
            "scenario_hint": hint,
            "low_byte": low,
        }
        canonical_plan.append(record)
        return record

    for low, batch_id, site, depth, hint in ANCHOR_GROUPS:
        add_canonical(low, batch_id, site, depth, hint)

    for offset, low in enumerate(b05_lows):
        add_canonical(low, "BATCH-05", SITES[offset % len(SITES)], 176.0 + (low % 90), "random-handover-b05")
    for offset, low in enumerate(b06_lows):
        add_canonical(
            low,
            "BATCH-06",
            "Deep-Trench-D" if low == 96 else SITES[(offset + 2) % len(SITES)],
            430.0 + (low % 70),
            "recent-deep-batch-trigger" if low == 96 else "random-handover-b06",
        )

    location_by_barcode: dict[str, dict[str, str]] = {
        record["barcode"]: make_location(index) for index, record in enumerate(canonical_plan)
    }
    meta_by_barcode = {record["barcode"]: record for record in canonical_plan}

    timeline: list[dict[str, Any]] = []
    query_counter = 0

    def insert(
        low: int | None = None,
        batch_id: str = "BATCH-01",
        barcode: str | None = None,
        location: str | None = None,
        phase: str = "handover_insert",
        hint: str | None = None,
        role: str = "canonical_insert",
    ) -> None:
        if barcode is None:
            if low is None:
                raise ValueError("insert requires low or barcode")
            barcode = barcode_for_low(low)
        if location is None:
            location = location_by_barcode[barcode]["container_location"]
        timeline.append(
            {
                "batch_id": batch_id,
                "op": "insert",
                "barcode": barcode,
                "container_location": location,
                "phase": phase,
                "event_hint": hint or meta_by_barcode.get(barcode, {}).get("scenario_hint"),
                "record_role": role,
            }
        )

    def query(
        low: int | None = None,
        batch_id: str = "BATCH-01",
        phase: str = "interleaved_query",
        hint: str | None = None,
        barcode: str | None = None,
    ) -> None:
        nonlocal query_counter
        if barcode is None:
            if low is None:
                raise ValueError("query requires low or barcode")
            barcode = barcode_for_low(low)
        query_counter += 1
        timeline.append(
            {
                "query_id": f"Q-{query_counter:04d}",
                "batch_id": batch_id,
                "op": "query",
                "barcode": barcode,
                "phase": phase,
                "event_hint": hint or meta_by_barcode.get(barcode, {}).get("scenario_hint"),
            }
        )

    # BATCH-01: build the prefix-0 collision chain and reach the first
    # directory-doubling/split boundary.
    for low in (0, 4, 8, 12):
        insert(low, "BATCH-01", phase="batch_arrival", hint="chain-a-prefix0")
    query(12, "BATCH-01", "before_first_overflow", "chain-a-prefix0")
    insert(16, "BATCH-01", phase="overflow_trigger", hint="chain-a-prefix0-trigger")
    query(16, "BATCH-01", "after_first_expansion", "chain-a-prefix0-trigger")
    query(4, "BATCH-01", "mid_split_migrated_probe", "chain-a-prefix0")
    query(0, "BATCH-01", "after_first_expansion", "chain-a-prefix0")

    # BATCH-02: duplicate barcode conflict, a query inside the override
    # window, then the second chain overflow.
    insert(32, "BATCH-02", phase="bucket_fill", hint="chain-a-prefix0")
    query(32, "BATCH-02", "before_second_overflow", "chain-a-prefix0")
    insert(
        32,
        "BATCH-02",
        location="C-999/CONFLICT-RACK/R9/S9/B99/P99",
        phase="barcode_duplicate_old_report",
        hint="conflict-barcode-repeat",
        role="conflict_duplicate",
    )
    query(32, "BATCH-02", "conflict_override_window", "conflict-barcode-repeat")
    insert(
        32,
        "BATCH-02",
        location=location_by_barcode[barcode_for_low(32)]["container_location"],
        phase="barcode_duplicate_latest_correction",
        hint="conflict-barcode-repeat",
        role="conflict_correction",
    )
    insert(64, "BATCH-02", phase="overflow_trigger", hint="chain-a-prefix0-trigger")
    query(64, "BATCH-02", "after_second_expansion", "chain-a-prefix0-trigger")
    query(8, "BATCH-02", "split_migrated_probe", "chain-a-prefix0")

    # BATCH-03: third chain expansion, then prefix-1 collision and a
    # distinct-barcode container-location conflict.
    insert(128, "BATCH-03", phase="overflow_trigger", hint="chain-a-prefix0-trigger")
    query(128, "BATCH-03", "after_third_expansion", "chain-a-prefix0-trigger")
    query(16, "BATCH-03", "split_migrated_probe", "chain-a-prefix0")

    insert(1, "BATCH-03", phase="batch_arrival", hint="group-b-prefix1")
    insert(5, "BATCH-03", phase="batch_arrival", hint="group-b-prefix1")
    shared_location = "C-700/SHARED-RACK/R7/S7/B07/P01"
    insert(1, "BATCH-03", location=shared_location, phase="location_conflict_first_report",
           hint="conflict-container-location", role="conflict_location_report")
    insert(5, "BATCH-03", location=shared_location, phase="location_conflict_later_report",
           hint="conflict-container-location", role="conflict_location_report")
    query(5, "BATCH-03", "location_conflict_window", "conflict-container-location")
    insert(1, "BATCH-03",
           location=location_by_barcode[barcode_for_low(1)]["container_location"],
           phase="location_conflict_earlier_barcode_correction",
           hint="conflict-container-location", role="conflict_correction")
    insert(5, "BATCH-03",
           location=location_by_barcode[barcode_for_low(5)]["container_location"],
           phase="location_conflict_later_barcode_correction",
           hint="conflict-container-location", role="conflict_correction")
    query(1, "BATCH-03", "after_location_conflict_resolution", "conflict-container-location")

    insert(9, "BATCH-03", phase="batch_arrival", hint="group-b-prefix1")
    insert(13, "BATCH-03", phase="batch_arrival", hint="group-b-prefix1")
    query(13, "BATCH-03", "before_group_b_split", "group-b-prefix1")
    insert(17, "BATCH-03", phase="overflow_trigger", hint="group-b-prefix1-trigger")
    query(17, "BATCH-03", "after_group_b_split", "group-b-prefix1-trigger")
    query(5, "BATCH-03", "split_migrated_probe", "group-b-prefix1")

    # BATCH-04: two more ordinary depth-two bucket splits.
    for low in (2, 6, 14):
        insert(low, "BATCH-04", phase="batch_arrival", hint="group-c-prefix2")
    insert(10, "BATCH-04", phase="batch_arrival", hint="group-c-prefix2")
    insert(10, "BATCH-04",
           location="C-888/DUP-RACK/R8/S8/B88/P88",
           phase="barcode_duplicate_old_report", hint="conflict-barcode-repeat-c",
           role="conflict_duplicate")
    query(10, "BATCH-04", "conflict_override_window", "conflict-barcode-repeat-c")
    insert(10, "BATCH-04",
           location=location_by_barcode[barcode_for_low(10)]["container_location"],
           phase="barcode_duplicate_latest_correction", hint="conflict-barcode-repeat-c",
           role="conflict_correction")
    insert(18, "BATCH-04", phase="overflow_trigger", hint="group-c-prefix2-trigger")
    query(18, "BATCH-04", "after_group_c_split", "group-c-prefix2-trigger")
    query(6, "BATCH-04", "split_migrated_probe", "group-c-prefix2")

    insert(3, "BATCH-04", phase="batch_arrival", hint="group-d-prefix3")
    insert(7, "BATCH-04", phase="batch_arrival", hint="group-d-prefix3")
    shared_d = "C-701/SHARED-RACK/R7/S7/B07/P02"
    insert(3, "BATCH-04", location=shared_d, phase="location_conflict_first_report",
           hint="conflict-container-location-d", role="conflict_location_report")
    insert(7, "BATCH-04", location=shared_d, phase="location_conflict_later_report",
           hint="conflict-container-location-d", role="conflict_location_report")
    query(7, "BATCH-04", "location_conflict_window", "conflict-container-location-d")
    insert(3, "BATCH-04",
           location=location_by_barcode[barcode_for_low(3)]["container_location"],
           phase="location_conflict_earlier_barcode_correction",
           hint="conflict-container-location-d", role="conflict_correction")
    insert(7, "BATCH-04",
           location=location_by_barcode[barcode_for_low(7)]["container_location"],
           phase="location_conflict_later_barcode_correction",
           hint="conflict-container-location-d", role="conflict_correction")
    insert(11, "BATCH-04", phase="batch_arrival", hint="group-d-prefix3")
    insert(15, "BATCH-04", phase="batch_arrival", hint="group-d-prefix3")
    insert(19, "BATCH-04", phase="overflow_trigger", hint="group-d-prefix3-trigger")
    query(19, "BATCH-04", "after_group_d_split", "group-d-prefix3-trigger")
    query(7, "BATCH-04", "split_migrated_probe", "group-d-prefix3")

    # BATCH-05: deterministic random handover flow plus one duplicate conflict.
    for index, low in enumerate(b05_lows):
        insert(low, "BATCH-05", phase="random_handover", hint="random-handover-b05")
        if index == 0:
            insert(low, "BATCH-05",
                   location="C-998/RANDOM-CONFLICT/R9/S9/B98/P98",
                   phase="barcode_duplicate_old_report", hint="conflict-barcode-repeat-b05",
                   role="conflict_duplicate")
            query(low, "BATCH-05", "conflict_override_window", "conflict-barcode-repeat-b05")
            insert(low, "BATCH-05",
                   location=location_by_barcode[barcode_for_low(low)]["container_location"],
                   phase="barcode_duplicate_latest_correction", hint="conflict-barcode-repeat-b05",
                   role="conflict_correction")
        if (index + 1) % 6 == 0:
            query(low, "BATCH-05", "batch_query_after_random_inserts", "random-handover-b05")

    # BATCH-06: the recent deep-ice batch, with the protected prefix-0
    # chain receiving low byte 96 and forcing another deepest expansion.
    for index, low in enumerate(b06_lows[:-1]):
        insert(low, "BATCH-06", phase="recent_deep_ice_arrival", hint="random-handover-b06")
        if index == 1:
            query(low, "BATCH-06", "recent_batch_query", "random-handover-b06")

    recent_conflict_low_a = b06_lows[0]
    recent_conflict_low_b = b06_lows[1]
    shared_recent = "C-702/DEEP-SHARED/R8/S8/B08/P03"
    insert(recent_conflict_low_a, "BATCH-06", location=shared_recent,
           phase="recent_location_conflict_first", hint="conflict-recent-deep",
           role="conflict_location_report")
    insert(recent_conflict_low_b, "BATCH-06", location=shared_recent,
           phase="recent_location_conflict_later", hint="conflict-recent-deep",
           role="conflict_location_report")
    query(recent_conflict_low_b, "BATCH-06", "recent_conflict_window", "conflict-recent-deep")
    insert(recent_conflict_low_a, "BATCH-06",
           location=location_by_barcode[barcode_for_low(recent_conflict_low_a)]["container_location"],
           phase="recent_conflict_correction_a", hint="conflict-recent-deep", role="conflict_correction")
    insert(recent_conflict_low_b, "BATCH-06",
           location=location_by_barcode[barcode_for_low(recent_conflict_low_b)]["container_location"],
           phase="recent_conflict_correction_b", hint="conflict-recent-deep", role="conflict_correction")

    query(64, "BATCH-06", "before_recent_deep_expansion", "chain-a-prefix0")
    insert(96, "BATCH-06", phase="recent_overflow_trigger", hint="recent-deep-batch-trigger")
    query(96, "BATCH-06", "after_recent_deep_expansion", "recent-deep-batch-trigger")
    query(32, "BATCH-06", "recent_split_migrated_probe", "chain-a-prefix0")
    query(0, "BATCH-06", "final_chain_query", "chain-a-prefix0")

    sequence_rows: list[dict[str, Any]] = []
    for seq, operation in enumerate(timeline, start=1):
        row = {"arrival_seq": seq, **operation}
        if row["op"] == "query" and not row.get("query_id"):
            row["query_id"] = f"Q-{seq:04d}"
        sequence_rows.append(row)

    sample_rows = [
        {
            "barcode": record["barcode"],
            "barcode_key": record["barcode_key"],
            "batch_id": record["batch_id"],
            "drill_site": record["drill_site"],
            "core_depth_m": f"{record['core_depth_m']:.2f}",
            "sample_type": record["sample_type"],
            "scenario_hint": record["scenario_hint"],
            "low_byte": record["low_byte"],
        }
        for record in canonical_plan
    ]
    location_rows = [
        {"barcode": record["barcode"], **location_by_barcode[record["barcode"]]}
        for record in canonical_plan
    ]

    write_csv(
        data_path / "ice_core_samples.csv",
        sample_rows,
        ["barcode", "barcode_key", "batch_id", "drill_site", "core_depth_m", "sample_type", "scenario_hint", "low_byte"],
    )
    write_csv(
        data_path / "container_locations.csv",
        location_rows,
        ["barcode", "container_id", "rack", "shelf", "box", "slot", "container_location"],
    )
    write_jsonl(data_path / "handover_sequence.jsonl", sequence_rows)
    manifest = {
        "seed": seed,
        "generator": "ice_core_adjudicator.sample_generator",
        "files": [
            "ice_core_samples.csv",
            "container_locations.csv",
            "handover_sequence.jsonl",
        ],
        "canonical_barcode_count": len(canonical_plan),
        "sequence_operation_count": len(sequence_rows),
        "insert_operation_count": sum(row["op"] == "insert" for row in sequence_rows),
        "query_operation_count": sum(row["op"] == "query" for row in sequence_rows),
        "fixed_capacity": 4,
        "initial_directory_depth": 2,
        "scenario_notes": [
            "Low numeric barcode bits index the directory; bit 0 is the least significant bit.",
            "Chain A uses low bytes 0,4,8,12,16,32,64,128,96 to force successive deep splits.",
            "Batches BATCH-02/03/04/05/06 contain same-batch duplicate or shared-location conflicts.",
            "Query operations are interleaved immediately before and after expansion boundaries.",
        ],
    }
    write_json(data_path / "generation_manifest.json", manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic ice-core index sample files.")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent.parent / "data")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    manifest = generate_sample_dataset(args.data_dir, args.seed)
    print(
        f"Generated {manifest['canonical_barcode_count']} barcodes and "
        f"{manifest['sequence_operation_count']} sequence operations in {args.data_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

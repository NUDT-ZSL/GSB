"""Deterministic local sample generator.

The scenario is hand-shaped around the acceptance cases while seed-driven
random readings keep the generator genuinely seed parameterized.  All output
rows are sorted and all timestamps are whole-second UTC strings, so repeated
runs with the same seed are byte-for-byte identical.
"""

from __future__ import annotations

import argparse
import random
from pathlib import Path
from typing import Any

from .io_utils import write_csv, write_json
from .timeutil import format_timestamp, parse_timestamp


DEFAULT_SEED = 20261205
BASE_TIME = "2026-01-01T00:00:00Z"
HOUR = 3600
MINUTE = 60

SITE_BASELINES = {"S01": 100.0, "S02": 200.0, "S03": 50.0}

CAPACITY_ROWS: list[dict[str, Any]] = [
    {
        "segment_id": "SEG-S01-A",
        "site_id": "S01",
        "effective_start": BASE_TIME,
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 12 * HOUR),
        "capacity_min": 4,
        "capacity_max": 8,
        "note": "initial S01 capacity",
    },
    {
        "segment_id": "SEG-S01-B",
        "site_id": "S01",
        "effective_start": format_timestamp(parse_timestamp(BASE_TIME) + 11 * HOUR + 30 * MINUTE),
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 24 * HOUR),
        "capacity_min": 8,
        "capacity_max": 16,
        "note": "expansion overlapping A by 30 minutes",
    },
    {
        "segment_id": "SEG-S01-C",
        "site_id": "S01",
        "effective_start": format_timestamp(parse_timestamp(BASE_TIME) + 24 * HOUR),
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 36 * HOUR),
        "capacity_min": 16,
        "capacity_max": 32,
        "note": "second expansion touching B at 24h",
    },
    {
        "segment_id": "SEG-S02-A",
        "site_id": "S02",
        "effective_start": BASE_TIME,
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 18 * HOUR),
        "capacity_min": 2,
        "capacity_max": 6,
        "note": "initial S02 capacity",
    },
    {
        "segment_id": "SEG-S02-B",
        "site_id": "S02",
        "effective_start": format_timestamp(parse_timestamp(BASE_TIME) + 18 * HOUR),
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 36 * HOUR),
        "capacity_min": 6,
        "capacity_max": 12,
        "note": "S02 expansion touching A at 18h",
    },
    {
        "segment_id": "SEG-S03-A",
        "site_id": "S03",
        "effective_start": format_timestamp(parse_timestamp(BASE_TIME) + HOUR),
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 20 * HOUR),
        "capacity_min": 1,
        "capacity_max": 3,
        "note": "S03 starts one hour after the batch origin",
    },
    {
        "segment_id": "SEG-S03-B",
        "site_id": "S03",
        "effective_start": format_timestamp(parse_timestamp(BASE_TIME) + 20 * HOUR),
        "effective_end": format_timestamp(parse_timestamp(BASE_TIME) + 36 * HOUR),
        "capacity_min": 3,
        "capacity_max": 5,
        "note": "S03 expansion touching A at 20h",
    },
]

REPORT_FIELDS = [
    "report_id",
    "site_id",
    "event_time",
    "arrival_time",
    "reading",
    "record_kind",
    "scenario_note",
]


def generate_sample(output_dir: str | Path, seed: int = DEFAULT_SEED) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    base_epoch = parse_timestamp(BASE_TIME)

    write_csv(
        output / "capacity_intervals.csv",
        CAPACITY_ROWS,
        [
            "segment_id",
            "site_id",
            "effective_start",
            "effective_end",
            "capacity_min",
            "capacity_max",
            "note",
        ],
    )

    pipeline_config = {
        "schema_version": 1,
        "seed": seed,
        "timezone": "UTC",
        "window_origin": BASE_TIME,
        "window_width_seconds": 30 * MINUTE,
        "window_step_seconds": 30 * MINUTE,
        "late_water_span_seconds": 90 * MINUTE,
        "gap_threshold_seconds": 40 * MINUTE,
        "anomaly_ratio_threshold": 0.34,
        "report_frequency_interval_seconds": 20 * MINUTE,
        "window_semantics": "[window_start, window_end)",
        "late_watermark_scope": "per_site_arrival_replay_event_high_water",
    }
    tide_config = {
        "schema_version": 1,
        "tide_deviation_threshold": 15.0,
        "site_baseline": SITE_BASELINES,
        "note": "Reading deviation is abs(reading - site historical baseline).",
    }
    write_json(output / "pipeline_config.json", pipeline_config)
    write_json(output / "tide_thresholds.json", tide_config)

    reports: list[dict[str, Any]] = []
    markers: dict[tuple[str, int], dict[str, Any]] = {}
    sequence: dict[str, int] = {}

    def add_report(
        site_id: str,
        event_offset: int,
        reading: float | None = None,
        arrival_offset: int | None = None,
        record_kind: str = "regular",
        note: str = "",
    ) -> dict[str, Any]:
        sequence[site_id] = sequence.get(site_id, 0) + 1
        report_id = f"RPT-{site_id}-{sequence[site_id]:04d}"
        if reading is None:
            baseline = SITE_BASELINES[site_id]
            reading = round(rng.uniform(baseline - 3.0, baseline + 3.0), 1)
        if arrival_offset is None:
            arrival_offset = event_offset + 300
        record = {
            "report_id": report_id,
            "site_id": site_id,
            "event_time": format_timestamp(base_epoch + event_offset),
            "arrival_time": format_timestamp(base_epoch + arrival_offset),
            "reading": float(reading),
            "record_kind": record_kind,
            "scenario_note": note,
            "_event_offset": event_offset,
            "_arrival_offset": arrival_offset,
        }
        reports.append(record)
        markers[(site_id, event_offset)] = record
        return record

    # S01: dense 20-minute schedule with deliberately omitted gap ranges.
    for event_offset in range(0, 30 * HOUR + 1, 20 * MINUTE):
        if 3 * HOUR < event_offset < 4 * HOUR + 40 * MINUTE:
            continue
        if 23 * HOUR + 40 * MINUTE < event_offset < 24 * HOUR + 40 * MINUTE:
            continue
        if 14 * HOUR <= event_offset < 14 * HOUR + 30 * MINUTE:
            continue
        if event_offset in (16 * HOUR + 40 * MINUTE, 20 * HOUR):
            continue
        add_report("S01", event_offset, note="scheduled S01 observation")

    marker_s01_g1 = markers[("S01", 5 * HOUR)]
    add_report(
        "S01",
        3 * HOUR + 40 * MINUTE,
        arrival_offset=marker_s01_g1["_arrival_offset"] + 60,
        record_kind="late_backfill_in_gap",
        note="accepted 80-minute event-watermark lag; fills first S01 gap",
    )

    marker_s01_drop = markers[("S01", 9 * HOUR)]
    add_report(
        "S01",
        6 * HOUR + 45 * MINUTE,
        reading=101.4,
        arrival_offset=marker_s01_drop["_arrival_offset"] + 60,
        record_kind="late_discard_case",
        note="135-minute lag exceeds 90-minute late water span",
    )

    marker_s01_window = markers[("S01", 9 * HOUR + 20 * MINUTE)]
    add_report(
        "S01",
        8 * HOUR + 10 * MINUTE,
        arrival_offset=marker_s01_window["_arrival_offset"] + 60,
        record_kind="late_backfill_in_window",
        note="accepted 70-minute lag; recomputes an already populated window",
    )

    for offset, reading, note in [
        (11 * HOUR + 30 * MINUTE, 100.8, "overlap start boundary"),
        (11 * HOUR + 35 * MINUTE, 101.2, "inside A/B overlap"),
        (11 * HOUR + 45 * MINUTE, 99.7, "inside A/B overlap"),
        (11 * HOUR + 55 * MINUTE, 100.3, "inside A/B overlap"),
    ]:
        add_report("S01", offset, reading=reading, record_kind="overlap_case", note=note)

    for offset, reading, note in [
        (14 * HOUR, 100.5, "untrusted window normal"),
        (14 * HOUR + 8 * MINUTE, 101.2, "untrusted window normal"),
        (14 * HOUR + 12 * MINUTE, 132.0, "tide anomaly"),
        (14 * HOUR + 16 * MINUTE, 99.8, "untrusted window normal"),
        (14 * HOUR + 19 * MINUTE, 127.5, "tide anomaly"),
    ]:
        add_report("S01", offset, reading=reading, record_kind="untrusted_window", note=note)

    add_report("S01", 16 * HOUR + 40 * MINUTE, reading=125.0, record_kind="anomaly", note="single high deviation")
    add_report("S01", 20 * HOUR, reading=119.0, record_kind="anomaly", note="segment B high deviation")

    # S02: 30-minute schedule with a two-hour internal gap and boundary gap.
    for event_offset in range(0, 30 * HOUR + 1, 30 * MINUTE):
        if 6 * HOUR < event_offset < 8 * HOUR:
            continue
        if 17 * HOUR + 30 * MINUTE < event_offset < 18 * HOUR + 30 * MINUTE:
            continue
        if 12 * HOUR <= event_offset < 12 * HOUR + 30 * MINUTE:
            continue
        if event_offset == 15 * HOUR:
            continue
        add_report("S02", event_offset, note="scheduled S02 observation")

    marker_s02_accept = markers[("S02", 8 * HOUR + 30 * MINUTE)]
    add_report(
        "S02",
        7 * HOUR,
        arrival_offset=marker_s02_accept["_arrival_offset"] + 60,
        record_kind="late_backfill_in_gap",
        note="exactly 90-minute lag; inclusive late-water boundary",
    )

    marker_s02_drop = markers[("S02", 6 * HOUR)]
    add_report(
        "S02",
        4 * HOUR + 15 * MINUTE,
        reading=201.0,
        arrival_offset=marker_s02_drop["_arrival_offset"] + 60,
        record_kind="late_discard_case",
        note="105-minute lag exceeds 90-minute late water span",
    )

    for offset, reading, note in [
        (12 * HOUR, 201.0, "S02 untrusted normal"),
        (12 * HOUR + 6 * MINUTE, 199.5, "S02 untrusted normal"),
        (12 * HOUR + 12 * MINUTE, 225.0, "S02 tide anomaly"),
        (12 * HOUR + 18 * MINUTE, 202.0, "S02 untrusted normal"),
        (12 * HOUR + 27 * MINUTE, 222.0, "S02 tide anomaly"),
    ]:
        add_report("S02", offset, reading=reading, record_kind="untrusted_window", note=note)

    add_report("S02", 15 * HOUR, reading=220.0, record_kind="anomaly", note="S02 scattered anomaly")

    # S03: 40-minute schedule, one pre-start unmatched report and boundary gaps.
    for event_offset in range(HOUR, 30 * HOUR + 1, 40 * MINUTE):
        if event_offset in (10 * HOUR + 20 * MINUTE, 19 * HOUR + 40 * MINUTE):
            continue
        add_report("S03", event_offset, note="scheduled S03 observation")

    add_report(
        "S03",
        30 * MINUTE,
        reading=51.2,
        record_kind="unmatched_case",
        note="before SEG-S03-A effective start",
    )

    marker_s03_late = markers[("S03", 11 * HOUR + 40 * MINUTE)]
    add_report(
        "S03",
        10 * HOUR + 20 * MINUTE,
        arrival_offset=marker_s03_late["_arrival_offset"] + 60,
        record_kind="late_backfill_in_gap",
        note="80-minute lag; splits S03 internal gap",
    )

    add_report("S03", 13 * HOUR + 20 * MINUTE, reading=68.0, record_kind="anomaly", note="creates S03 untrusted window")

    sorted_reports = sorted(reports, key=lambda item: item["report_id"])
    write_csv(
        output / "reports.csv",
        [{field: record[field] for field in REPORT_FIELDS} for record in sorted_reports],
        REPORT_FIELDS,
    )

    manifest = {
        "schema_version": 1,
        "seed": seed,
        "generator": "aquafarm.generate",
        "base_time": BASE_TIME,
        "capacity_segment_count": len(CAPACITY_ROWS),
        "report_count": len(reports),
        "scenario_guarantees": [
            "S01 A/B intervals overlap for 30 minutes and the later effective start wins",
            "S01 B/C, S02 A/B and S03 A/B contain cross-segment boundary gaps",
            "three internal gaps are shortened by accepted late backfill records",
            "two reports exceed the 90-minute late water span and must be discarded",
            "one S03 report occurs before its first capacity interval",
            "multiple windows exceed the configured anomaly ratio and must be marked untrusted",
            "event times and arrival times are deliberately not in the same order",
        ],
        "input_files": [
            "capacity_intervals.csv",
            "reports.csv",
            "pipeline_config.json",
            "tide_thresholds.json",
            "generation_manifest.json",
        ],
    }
    write_json(output / "generation_manifest.json", manifest)
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic aquaculture sample inputs")
    parser.add_argument("--output-dir", required=True, help="Directory for generated input files")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic random seed")
    args = parser.parse_args(argv)
    generated = generate_sample(args.output_dir, args.seed)
    print(f"generated deterministic sample in {generated} (seed={args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Generate the deterministic water-quality page-access sample data."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ALARM_INDEX_PAGES = list(range(1000, 1010))
ALARM_TABLE_PAGES = list(range(1100, 1116))
ALARM_HOT_INDEX = ALARM_INDEX_PAGES[:4]
ALARM_HOT_TABLE = ALARM_TABLE_PAGES[:10]
ALARM_HOT_PAGES = ALARM_HOT_INDEX + ALARM_HOT_TABLE
HISTORY_TABLE_PAGES = list(range(2000, 2162))
HISTORY_SCAN_PAGES = HISTORY_TABLE_PAGES[:160]
HISTORY_INDEX_PAGES = list(range(2200, 2216))
METADATA_PAGES = list(range(2300, 2304))


def build_page_map() -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    for position, page_no in enumerate(ALARM_INDEX_PAGES):
        pages.append(
            {
                "page_no": page_no,
                "table": "alarm_water_quality",
                "page_type": "index",
                "hot_for_alarm": page_no in ALARM_HOT_INDEX,
                "alias": f"alarm-index-{position:02d}",
                "segment": "alarm-btree",
            }
        )
    for position, page_no in enumerate(ALARM_TABLE_PAGES):
        pages.append(
            {
                "page_no": page_no,
                "table": "alarm_water_quality",
                "page_type": "table",
                "hot_for_alarm": page_no in ALARM_HOT_TABLE,
                "alias": f"alarm-hot-data-{position:02d}",
                "segment": "latest-alarm-sensor-data",
            }
        )
    for position, page_no in enumerate(HISTORY_TABLE_PAGES):
        pages.append(
            {
                "page_no": page_no,
                "table": "history_water_quality",
                "page_type": "table",
                "hot_for_alarm": False,
                "alias": f"history-wide-{position:03d}",
                "segment": "cross-year-sensor-wide-table",
            }
        )
    for position, page_no in enumerate(HISTORY_INDEX_PAGES):
        pages.append(
            {
                "page_no": page_no,
                "table": "history_water_quality",
                "page_type": "index",
                "hot_for_alarm": False,
                "alias": f"history-index-{position:02d}",
                "segment": "partition-index",
            }
        )
    for position, page_no in enumerate(METADATA_PAGES):
        pages.append(
            {
                "page_no": page_no,
                "table": "pipeline_metadata",
                "page_type": "table",
                "hot_for_alarm": False,
                "alias": f"metadata-{position:02d}",
                "segment": "sensor-catalog",
            }
        )
    return pages


def build_workloads() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "description": (
            "Alarm queries repeatedly visit a small hot set. Historical queries scan "
            "the partitioned wide table in ascending page order. Alarm probes are "
            "interleaved during the scan so pollution is directly observable."
        ),
        "workloads": {
            "alarm": {
                "description": "latest water-quality alarm lookup",
                "access_shape": "small repeated working set over alarm index and data pages",
                "hot_set": "page_map.hot_for_alarm == true",
            },
            "history_scan": {
                "description": "cross-year historical water-quality query",
                "access_shape": "long ascending sequential scan over history table pages",
                "prefetch_scope": "history_water_quality table pages only",
            },
        },
        "phases": {
            "warmup": "Alarm working set is warmed before the historical scan.",
            "history_scan": (
                "History index plan, sequential table scan, explicit prefetch fills, "
                "and interleaved alarm probes."
            ),
            "alarm_tail": "Five post-scan alarm queries used for tail-latency comparison.",
        },
        "prefetch_policy": {
            "trigger_run": 2,
            "lookahead_pages": 2,
            "scope": "history_water_quality table pages only",
            "trace_encoding": (
                "After two sequential demand pages, prefetch the next two pages as "
                "explicit event_kind=prefetch records. The final lookahead overshoots "
                "the scanned range by two pages."
            ),
        },
    }


def build_config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "pool_capacity_pages": 80,
        "initial_pages": [1000, 1001, 1100, 1101, 2200],
        "clock_hand_start": 0,
        "lru_k": 2,
        "strategies": ["clock", "lru_k"],
        "latency_model_ms": {
            "hit_latency_ms": 0.04,
            "table_miss_read_latency_ms": 0.85,
            "index_miss_read_latency_ms": 2.6,
            "formula": (
                "query_latency_ms = hits*0.04 + table_misses*0.85 + "
                "index_misses*2.6"
            ),
        },
        "prefetch_evaluation_thresholds": {
            "min_demand_miss_reduction_pct": 0.20,
            "max_unused_peak_capacity_pct": 0.10,
            "max_net_io_increase_pct": 0.10,
        },
        "partition_policy": {
            "cold_base_max": 8,
            "hot_headroom_pages": 2,
            "allocation": "derive at runtime from the canonical trace and hot set",
        },
    }


class TraceWriter:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.seq = 0
        self.record_number = 0

    def emit(
        self,
        *,
        page_no: int,
        page_type: str,
        table: str,
        workload: str,
        phase: str,
        query_id: str,
        event_kind: str = "demand",
        prefetch_batch: str = "",
        origin_page_no: int | None = None,
        add_duplicate: bool = False,
    ) -> str:
        self.seq += 1
        access_seq = self.seq
        event_key = f"event-{access_seq:05d}"
        timestamp_ms = round(access_seq * 0.25, 2)
        self.record_number += 1
        record_id = f"r{self.record_number:05d}"
        event = {
            "record_id": record_id,
            "record_role": "primary" if not event_kind == "prefetch" else "prefetch",
            "access_seq": access_seq,
            "timestamp_ms": timestamp_ms,
            "page_no": page_no,
            "page_type": page_type,
            "table": table,
            "workload": workload,
            "phase": phase,
            "query_id": query_id,
            "event_kind": event_kind,
            "event_key": event_key,
            "is_duplicate": False,
            "prefetch_batch": prefetch_batch,
            "origin_page_no": origin_page_no,
        }
        self.events.append(event)
        if add_duplicate:
            self.record_number += 1
            duplicate_id = f"r{self.record_number:05d}"
            duplicate = dict(event)
            duplicate.update(
                {
                    "record_id": duplicate_id,
                    "record_role": "duplicate",
                    "duplicate_of": record_id,
                    "is_duplicate": True,
                }
            )
            self.events.append(duplicate)
        return record_id


def emit_alarm_query(
    writer: TraceWriter,
    *,
    query_id: str,
    phase: str,
    include_metadata: bool = False,
    duplicate_pages: set[int] | None = None,
) -> None:
    duplicate_pages = duplicate_pages or set()
    if include_metadata:
        writer.emit(
            page_no=METADATA_PAGES[0],
            page_type="table",
            table="pipeline_metadata",
            workload="alarm",
            phase=phase,
            query_id=query_id,
        )
    for page_no in ALARM_HOT_PAGES:
        writer.emit(
            page_no=page_no,
            page_type="index" if page_no in ALARM_INDEX_PAGES else "table",
            table="alarm_water_quality",
            workload="alarm",
            phase=phase,
            query_id=query_id,
            add_duplicate=page_no in duplicate_pages,
        )


def build_trace() -> list[dict[str, Any]]:
    writer = TraceWriter()

    for round_no in range(1, 5):
        duplicates = {
            2: {1000},
            3: {1100},
            4: {1001},
        }.get(round_no, set())
        emit_alarm_query(
            writer,
            query_id=f"A_WARM_{round_no}",
            phase="warmup",
            include_metadata=round_no == 1,
            duplicate_pages=duplicates,
        )

    for position, page_no in enumerate(HISTORY_INDEX_PAGES[:8]):
        writer.emit(
            page_no=page_no,
            page_type="index",
            table="history_water_quality",
            workload="history_scan",
            phase="history_scan",
            query_id="HSCAN_PLAN",
            add_duplicate=position == 0,
        )

    scan_pages = HISTORY_SCAN_PAGES
    for pair_no in range(len(scan_pages) // 2):
        left = scan_pages[2 * pair_no]
        right = scan_pages[2 * pair_no + 1]
        for page_no in (left, right):
            writer.emit(
                page_no=page_no,
                page_type="table",
                table="history_water_quality",
                workload="history_scan",
                phase="history_scan",
                query_id=f"HSCAN_B{pair_no:02d}",
                add_duplicate=page_no == 2005,
            )

        next_pair_start = 2 * pair_no + 2
        batch = f"PF{pair_no:02d}"
        for lookahead_index in range(2):
            prefetch_position = next_pair_start + lookahead_index
            if prefetch_position >= len(HISTORY_TABLE_PAGES):
                continue
            writer.emit(
                page_no=HISTORY_TABLE_PAGES[prefetch_position],
                page_type="table",
                table="history_water_quality",
                workload="history_scan",
                phase="history_scan",
                query_id=f"HSCAN_PF{pair_no:02d}",
                event_kind="prefetch",
                prefetch_batch=batch,
                origin_page_no=right,
            )

        if pair_no in {9, 19, 29, 39}:
            probe_number = {9: 1, 19: 2, 29: 3, 39: 4}[pair_no]
            emit_alarm_query(
                writer,
                query_id=f"A_IN_SCAN_{probe_number}",
                phase="history_scan",
                duplicate_pages={1000} if probe_number == 2 else set(),
            )

    for query_no in range(1, 6):
        emit_alarm_query(
            writer,
            query_id=f"A_TAIL_{query_no}",
            phase="alarm_tail",
        )
    return writer.events


def write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        default=str(Path(__file__).resolve().parents[1] / "data"),
        help="directory for generated sample files",
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "page_map.json", {"schema_version": 1, "pages": build_page_map()})
    write_json(output_dir / "pool_config.json", build_config())
    write_json(output_dir / "workloads.json", build_workloads())
    write_jsonl(output_dir / "access_trace.jsonl", build_trace())
    print(f"generated sample data in {output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


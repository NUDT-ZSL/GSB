"""Acceptance-oriented tests for the partition pruning kernel."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

from drainage_pruning.audit import load_query_report
from drainage_pruning.kernel import QueryKernel, QueryRequest
from drainage_pruning.partitions import discover_partitions
from drainage_pruning.predicates import parse_query_predicates


QUERY = """
SELECT t.station_id, t.collected_at, t.level_m, t.device_status
FROM telemetry AS t
WHERE t.collected_at BETWEEN :window_start AND :window_end
  AND t.station_id IN (:station_ids)
  AND t.device_status <> 'maintenance'
ORDER BY t.station_id, t.collected_at;
"""


def _timestamp(day: date, hour: int, minute: int = 0) -> str:
    return datetime.combine(day, time(hour, minute)).strftime("%Y-%m-%d %H:%M:%S")


def write_partition(
    root: Path,
    station: str,
    day: date,
    rows: list[tuple[str, str, float, float, str]],
) -> Path:
    path = root / station / f"{day.isoformat()}.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.execute(
                """
                CREATE TABLE telemetry (
                    station_id TEXT NOT NULL,
                    collected_at TEXT NOT NULL,
                    level_m REAL NOT NULL,
                    flow_m3s REAL NOT NULL,
                    device_status TEXT NOT NULL
                )
                """
            )
            connection.executemany(
                "INSERT INTO telemetry VALUES (?, ?, ?, ?, ?)",
                rows,
            )
    finally:
        connection.close()
    return path


def base_rows(station: str, day: date) -> list[tuple[str, str, float, float, str]]:
    return [
        (station, _timestamp(day, 22, 0), 1.72, 0.98, "normal"),
        (station, _timestamp(day, 22, 15), 1.81, 1.02, "alarm"),
        (station, _timestamp(day, 23, 45), 1.67, 0.95, "maintenance"),
    ]


class PredicateParsingTests(unittest.TestCase):
    def test_extracts_pushable_and_blocked_predicates(self) -> None:
        sql = """
        SELECT *
        FROM telemetry t
        WHERE t.collected_at BETWEEN :window_start AND :window_end
          AND t.station_id IN (:station_ids)
          AND t.level_m >= 1.6
          AND t.device_status <> 'normal'
          AND (SELECT AVG(level_m) FROM telemetry) > 1.2
        """
        parsed = parse_query_predicates(
            sql,
            datetime(2026, 11, 30, 22, 0),
            datetime(2026, 11, 30, 23, 59, 59),
            ["PS001", "PS002"],
        )
        self.assertEqual(len(parsed.decisions), 5)
        self.assertTrue(parsed.decisions[0].pushable)
        self.assertEqual(parsed.decisions[0].kind, "collection_time_range")
        self.assertTrue(parsed.decisions[1].pushable)
        self.assertEqual(parsed.decisions[1].kind, "station_equality")
        self.assertEqual(parsed.decisions[2].block_reason, "引用非扫描列")
        self.assertEqual(parsed.decisions[3].block_reason, "状态列")
        self.assertEqual(parsed.decisions[4].block_reason, "跨分区聚合值")
        self.assertEqual(len(parsed.push_filters), 2)


class PartitionSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.partitions = self.root / "partitions"
        self.inspections = self.root / "inspections"
        self.audit_db = self.root / "audit.sqlite"
        self.day = date(2026, 11, 30)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _kernel(self) -> QueryKernel:
        return QueryKernel(
            partitions_dir=self.partitions,
            inspections_dir=self.inspections,
            audit_db=self.audit_db,
        )

    def test_day_boundaries_are_retained_and_reported(self) -> None:
        previous = self.day - timedelta(days=1)
        write_partition(self.partitions, "PS001", previous, base_rows("PS001", previous))
        write_partition(self.partitions, "PS001", self.day, base_rows("PS001", self.day))
        report = self._kernel().execute(
            QueryRequest(
                query_sql=QUERY,
                window_start="2026-11-30T00:00:00",
                window_end="2026-11-30T23:59:59",
                station_ids=["PS001"],
                query_id="boundary",
            )
        ).as_dict()

        self.assertEqual(
            report["partitions"]["scanned_ids"], ["PS001/2026-11-30"]
        )
        self.assertEqual(
            report["partitions"]["pruned_ids"], ["PS001/2026-11-29"]
        )
        endpoints = {
            hit["endpoint"]
            for hit in report["boundary_hits"]
            if hit["partition_id"] == "PS001/2026-11-30"
        }
        self.assertEqual(endpoints, {"start", "end"})
        self.assertEqual(report["stats"]["partition_counts"]["scanned"], 1)
        self.assertTrue(report["consistency"]["consistent"])

    def test_empty_station_list_short_circuits_without_scanning(self) -> None:
        write_partition(self.partitions, "PS001", self.day, base_rows("PS001", self.day))
        report = self._kernel().execute(
            QueryRequest(
                query_sql=QUERY,
                window_start="2026-11-30T22:00:00",
                window_end="2026-11-30T23:59:59",
                station_ids=[],
                query_id="empty-stations",
            )
        ).as_dict()

        self.assertEqual(report["diagnostics"]["code"], "empty_station_list")
        self.assertEqual(report["partitions"]["scanned_ids"], [])
        self.assertEqual(report["result"]["rows"], [])
        self.assertEqual(report["result"]["row_count"], 0)
        self.assertEqual(report["stats"]["partition_counts"]["scanned"], 0)
        self.assertFalse(report["benchmark"]["enabled"])
        self.assertTrue(report["consistency"]["consistent"])
        self.assertEqual(
            report["partitions"]["pruned"][0]["prune_reason"],
            "empty_station_list",
        )
        self.assertEqual(
            report["consistency"]["status"],
            "empty_station_list_short_circuit",
        )

    def test_missing_partition_is_scanned_with_zero_rows(self) -> None:
        previous = self.day - timedelta(days=1)
        write_partition(self.partitions, "PS001", previous, base_rows("PS001", previous))
        report = self._kernel().execute(
            QueryRequest(
                query_sql=QUERY,
                window_start="2026-11-30T00:00:00",
                window_end="2026-11-30T23:59:59",
                station_ids=["PS001"],
                query_id="missing",
            )
        ).as_dict()

        self.assertEqual(report["diagnostics"]["code"], "no_matching_partitions")
        scanned = report["partitions"]["scanned"]
        self.assertEqual(len(scanned), 1)
        self.assertTrue(scanned[0]["missing"])
        self.assertEqual(scanned[0]["input_rows"], 0)
        self.assertEqual(scanned[0]["output_rows"], 0)
        scan_operator = next(
            operator
            for operator in report["operators"]
            if operator["operator_kind"] == "partition_scan"
        )
        self.assertEqual(scan_operator["input_rows"], 0)
        self.assertEqual(scan_operator["output_rows"], 0)

    def test_partition_with_all_rows_filtered_is_scanned_not_pruned(self) -> None:
        write_partition(self.partitions, "PS001", self.day, base_rows("PS001", self.day))
        sql = """
        SELECT t.station_id, t.collected_at, t.level_m
        FROM telemetry AS t
        WHERE t.collected_at BETWEEN :window_start AND :window_end
          AND t.station_id = 'PS999'
        ORDER BY t.station_id, t.collected_at;
        """
        report = self._kernel().execute(
            QueryRequest(
                query_sql=sql,
                window_start="2026-11-30T22:00:00",
                window_end="2026-11-30T23:59:59",
                station_ids=["PS001"],
                query_id="all-filtered",
            )
        ).as_dict()

        self.assertEqual(report["partitions"]["scanned_ids"], ["PS001/2026-11-30"])
        self.assertEqual(report["partitions"]["pruned_ids"], [])
        self.assertEqual(
            report["stats"]["partition_counts"]["all_rows_filtered_after_scan"], 1
        )
        self.assertTrue(report["partitions"]["scanned"][0]["all_rows_filtered"])
        self.assertEqual(report["result"]["row_count"], 0)
        self.assertTrue(report["consistency"]["consistent"])

    def test_audit_round_trip_contains_decisions_and_operator_metrics(self) -> None:
        write_partition(self.partitions, "PS001", self.day, base_rows("PS001", self.day))
        self._kernel().execute(
            QueryRequest(
                query_sql=QUERY,
                window_start="2026-11-30T22:00:00",
                window_end="2026-11-30T23:59:59",
                station_ids=["PS001"],
                query_id="audit-roundtrip",
            )
        )
        replay = load_query_report(self.audit_db, "audit-roundtrip")
        self.assertEqual(replay["query_id"], "audit-roundtrip")
        self.assertGreaterEqual(len(replay["replay"]["predicates"]), 2)
        self.assertEqual(len(replay["replay"]["partitions"]), 1)
        self.assertGreaterEqual(len(replay["replay"]["operators"]), 3)
        self.assertTrue(replay["consistency"]["consistent"])


class MismatchLocalizationTests(unittest.TestCase):
    def test_first_mismatch_identifies_partition_and_predicate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            kernel = QueryKernel(root / "partitions", root / "inspections")
            sql = """
            SELECT station_id, collected_at, level_m
            FROM telemetry
            WHERE collected_at BETWEEN :window_start AND :window_end
              AND station_id IN (:station_ids)
            ORDER BY station_id, collected_at
            """
            parsed = parse_query_predicates(
                sql,
                datetime(2026, 11, 30, 22, 0),
                datetime(2026, 11, 30, 23, 59, 59),
                ["PS001"],
            )
            consistency = kernel._compare_results(
                columns=["station_id", "collected_at", "level_m"],
                pruned_rows=[],
                benchmark_columns=["station_id", "collected_at", "level_m"],
                benchmark_rows=[("PS001", "2026-11-30 22:00:00", 1.72)],
                parsed=parsed,
                runtime_start=datetime(2026, 11, 30, 22, 0),
                runtime_end=datetime(2026, 11, 30, 23, 59, 59),
                station_ids=["PS001"],
                origin_map={
                    ("PS001", "2026-11-30 22:00:00"): {
                        "partition_id": "PS001/2026-11-30",
                        "row": {
                            "station_id": "PS001",
                            "collected_at": "2026-11-30 22:00:00",
                            "level_m": 1.72,
                        },
                    }
                },
                empty_station_list=False,
            )
            self.assertFalse(consistency["consistent"])
            mismatch = consistency["first_mismatch"]
            self.assertEqual(mismatch["kind"], "missing_in_pruned_result")
            self.assertEqual(mismatch["partition_id"], "PS001/2026-11-30")
            self.assertEqual(
                mismatch["divergent_predicate"],
                "runtime_time_window_partition_intersection",
            )


class DiscoveryTests(unittest.TestCase):
    def test_discovers_canonical_station_date_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            day = date(2026, 11, 30)
            write_partition(root, "PS001", day, base_rows("PS001", day))
            discovered = discover_partitions(root)
            self.assertEqual(list(discovered), ["PS001/2026-11-30"])


if __name__ == "__main__":
    unittest.main()


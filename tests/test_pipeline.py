"""Acceptance tests for deterministic generation and index equivalence."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from gsb.pipeline import generate_base_artifacts, run_all
from gsb.verify import verify_configs


class PipelineAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.out_dir = Path(cls.temp_dir.name) / "artifacts"
        cls.summary = run_all(cls.out_dir, 20261205)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def load(self, name: str):
        with (self.out_dir / name).open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def test_deterministic_regeneration(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            left = Path(temp) / "left"
            right = Path(temp) / "right"
            generate_base_artifacts(left, 20261205, reset=True)
            generate_base_artifacts(right, 20261205, reset=True)
            self.assertEqual(
                (left / "stream" / "base_events.jsonl").read_bytes(),
                (right / "stream" / "base_events.jsonl").read_bytes(),
            )
            self.assertEqual(
                (left / "config.json").read_bytes(),
                (right / "config.json").read_bytes(),
            )

    def test_period_statistics_match_sql(self) -> None:
        consistency = self.load("consistency.json")
        self.assertTrue(consistency["passed"])
        self.assertGreater(consistency["check_count"], 100)
        self.assertEqual(consistency["failure_count"], 0)

        stats = self.load("period_stats.json")
        with closing(sqlite3.connect(self.out_dir / "events.db")) as conn:
            for period in stats["periods"]:
                total = conn.execute(
                    "SELECT COUNT(*) FROM events WHERE period_id = ?",
                    (period["period_id"],),
                ).fetchone()[0]
                self.assertEqual(total, period["record_count"])
                for template in period["query_template_stats"]:
                    if template["service_type"] is None:
                        count = conn.execute(
                            """
                            SELECT COUNT(*) FROM events
                            WHERE period_id = ? AND team = ?
                            """,
                            (period["period_id"], template["team"]),
                        ).fetchone()[0]
                    else:
                        count = conn.execute(
                            """
                            SELECT COUNT(*) FROM events
                            WHERE period_id = ? AND team = ? AND service_type = ?
                            """,
                            (
                                period["period_id"],
                                template["team"],
                                template["service_type"],
                            ),
                        ).fetchone()[0]
                    self.assertEqual(count, template["matching_rows"])
                    expected = round(count / total, 8) if total else 0.0
                    self.assertAlmostEqual(
                        expected,
                        template["selectivity"],
                        places=8,
                    )

    def test_selection_prunes_redundant_prefixes(self) -> None:
        selection = self.load("selection.json")
        for period in selection["periods"]:
            final_columns = {
                item["index_id"]: item["columns"]
                for item in period["candidate_ranking"]
                if item["final_selected"]
            }
            for item in period["eliminations"]:
                if item["coverage"]["coverage_type"] == "prefix_key":
                    covering = final_columns[item["coverage"]["covered_by"]]
                    candidate_columns = item["columns"]
                    self.assertTrue(
                        covering == candidate_columns[: len(covering)]
                        or candidate_columns == covering[: len(candidate_columns)]
                    )
            self.assertTrue(period["coverage"]["every_template_has_route"])

    def test_all_selected_configs_match_no_index_scan(self) -> None:
        verification = self.load("verification.json")
        self.assertTrue(verification["all_match"])
        self.assertIsNone(verification["first_difference"])
        self.assertEqual(len(verification["configs"]), 5)

    def test_incremental_matches_full_recompute(self) -> None:
        incremental = self.load("incremental.json")
        self.assertTrue(incremental["consistent"])
        self.assertIsNone(incremental["first_divergence"])
        self.assertEqual(
            sorted(incremental["recomputed_periods"]),
            ["P1", "P2", "P4"],
        )
        self.assertEqual(
            sorted(incremental["reused_periods"]),
            ["P0", "P3"],
        )
        for comparison in incremental["comparison"]:
            self.assertTrue(comparison["same"])
            self.assertTrue(comparison["same_final_selection"])
            self.assertTrue(comparison["same_all_candidate_costs"])
        verification = self.load("verification_incremental.json")
        self.assertTrue(verification["all_match"])

    def test_manual_index_vs_not_indexed_rows(self) -> None:
        config = self.load("config.json")
        stats = self.load("period_stats.json")
        selection = self.load("selection.json")
        verification = verify_configs(
            self.out_dir / "events.db",
            self.out_dir / "indexed.db",
            stats,
            selection,
            config,
        )
        self.assertTrue(verification["all_match"])
        # Independently exercise a representative peak-period table scan.
        period = next(item for item in config["periods"] if item["id"] == "P1")
        sql = (
            "SELECT event_id, arrival_seq, team, service_type, flight_no, event_time "
            "FROM events {} WHERE event_time >= ? AND event_time < ? AND team = ?"
        )
        with closing(sqlite3.connect(self.out_dir / "events.db")) as reference:
            expected = sorted(
                reference.execute(
                    sql.format("NOT INDEXED"),
                    (period["start"], period["end"], "T1"),
                ).fetchall()
            )
        with closing(sqlite3.connect(self.out_dir / "indexed.db")) as indexed:
            actual = sorted(
                indexed.execute(
                    sql.format("INDEXED BY idx_team_service"),
                    (period["start"], period["end"], "T1"),
                ).fetchall()
            )
        self.assertEqual(expected, actual)


if __name__ == "__main__":
    unittest.main()

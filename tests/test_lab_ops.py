from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from lab_ops.engine import LabEngine
from lab_ops.samples import (
    DEFAULT_SEED,
    VIEW_DEFINITIONS,
    generate_sample_directory,
)
from lab_ops.sqlview import parse_view_definitions


class ViewParserTests(unittest.TestCase):
    def test_three_views_are_parsed_from_sql(self) -> None:
        views = parse_view_definitions(VIEW_DEFINITIONS)
        self.assertEqual(
            [view.name for view in views],
            ["mv_course_type", "mv_time_slot", "mv_lab_neighbor"],
        )
        self.assertEqual(
            views[0].key_names, ["course_id", "experiment_type"]
        )
        self.assertEqual(
            views[1].key_names,
            ["time_bucket", "course_id", "experiment_type"],
        )
        self.assertEqual(
            views[2].key_names, ["lab_neighbor", "lab_id", "status"]
        )
        self.assertEqual(
            views[0].metric_names,
            ["session_count", "consumable_sum", "consumable_avg"],
        )
        predicates = {
            (predicate.column, predicate.operator)
            for predicate in views[0].where_predicates
        }
        self.assertIn(("end_ts", "IS NOT NULL"), predicates)
        self.assertIn(("status", "IN"), predicates)


class SampleTests(unittest.TestCase):
    def test_generation_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            manifest_first = generate_sample_directory(first, seed=1234, reset=True)
            manifest_second = generate_sample_directory(second, seed=1234, reset=True)
            self.assertEqual(
                manifest_first["fingerprint"], manifest_second["fingerprint"]
            )
            for name in (
                "courses.json",
                "labs.json",
                "views.json",
                "sessions.json",
                "updates.json",
                "queries.json",
                "boundary_cases.json",
                "views.sql",
            ):
                self.assertEqual(
                    (Path(first) / name).read_bytes(),
                    (Path(second) / name).read_bytes(),
                    name,
                )
            manifest_other = generate_sample_directory(
                second, seed=1235, reset=True
            )
            self.assertNotEqual(
                manifest_first["fingerprint"], manifest_other["fingerprint"]
            )


class EndToEndTests(unittest.TestCase):
    def test_routing_refresh_and_independent_verification(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_sample_directory(root, seed=DEFAULT_SEED, reset=True)
            db_path = root / "runtime" / "lab.sqlite3"
            with LabEngine(root, db_path, reset=True) as engine:
                report = engine.run()

            self.assertEqual(report["run"]["state"], "COMPLETE")
            self.assertTrue(report["checks"]["all_views_match_full_recompute"])
            self.assertTrue(report["checks"]["boundary_samples_passed"])
            for view in report["views"].values():
                self.assertTrue(view["verification"]["consistent"])
                self.assertIsNone(view["verification"]["first_mismatch"])
                self.assertEqual(view["stale_groups"], 0)
                self.assertGreater(view["ledger_entries"], 0)
                self.assertTrue(view["refresh_ledger"])
                self.assertIn("old_values", view["refresh_ledger"][0])
                self.assertIn("new_values", view["refresh_ledger"][0])
                self.assertIn(
                    "source_session_keys", view["refresh_ledger"][0]
                )

            modes = {query["final_mode"] for query in report["queries"]}
            self.assertEqual(
                modes,
                {"VIEW_DIRECT", "VIEW_AFTER_REFRESH", "BASE_FALLBACK"},
            )
            conclusions = {
                coverage["conclusion"]
                for query in report["queries"]
                for coverage in query["coverage"]
            }
            self.assertEqual(
                conclusions,
                {"DIRECT_HIT", "NEEDS_GROUP_RANGE", "UNCOVERABLE"},
            )
            fallback_cost = next(
                query
                for query in report["queries"]
                if query["reason_code"] == "BASE_FALLBACK_COST_OVER_BUDGET"
            )
            self.assertTrue(fallback_cost["comparison"]["available"])
            self.assertTrue(fallback_cost["comparison"]["consistent"])
            direct_tolerated = next(
                query
                for query in report["queries"]
                if query["reason_code"]
                == "VIEW_DIRECT_WITHIN_FRESHNESS_WINDOW"
            )
            self.assertFalse(direct_tolerated["comparison"]["consistent"])
            self.assertGreaterEqual(report["dedupe"]["count"], 3)

            with sqlite3.connect(db_path) as connection:
                ledger_count = connection.execute(
                    "SELECT COUNT(*) FROM refresh_ledger"
                ).fetchone()[0]
                query_count = connection.execute(
                    "SELECT COUNT(*) FROM query_runs"
                ).fetchone()[0]
            self.assertGreater(ledger_count, 0)
            self.assertEqual(query_count, len(report["queries"]))

    def test_resume_from_persisted_batch_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_sample_directory(root, seed=DEFAULT_SEED, reset=True)
            db_path = root / "runtime" / "lab.sqlite3"

            with LabEngine(
                root, db_path, reset=True, stop_after_batch="B02"
            ) as engine:
                paused = engine.run()
            self.assertEqual(paused["run"]["state"], "PAUSED")
            self.assertEqual(len(paused["queries"]), 3)
            self.assertTrue(
                any(view["stale_groups"] > 0 for view in paused["views"].values())
            )
            with sqlite3.connect(db_path) as connection:
                query_refreshed = connection.execute(
                    "SELECT COUNT(*) FROM refresh_ledger "
                    "WHERE trigger_name='QUERY:Q03' AND view_name='mv_course_type'"
                ).fetchone()[0]
                remaining_course_dirty = connection.execute(
                    "SELECT COUNT(*) FROM dirty_groups "
                    "WHERE view_name='mv_course_type'"
                ).fetchone()[0]
            self.assertEqual(query_refreshed, 1)
            self.assertEqual(remaining_course_dirty, 5)

            with LabEngine(root, db_path) as engine:
                resumed = engine.run()
                query_count_first = engine.connection.execute(
                    "SELECT COUNT(*) FROM query_runs"
                ).fetchone()[0]
                dedupe_count_first = engine.connection.execute(
                    "SELECT COUNT(*) FROM dedupe_log"
                ).fetchone()[0]
                rerun = engine.run()
                query_count_second = engine.connection.execute(
                    "SELECT COUNT(*) FROM query_runs"
                ).fetchone()[0]
                dedupe_count_second = engine.connection.execute(
                    "SELECT COUNT(*) FROM dedupe_log"
                ).fetchone()[0]

            self.assertEqual(resumed["run"]["state"], "COMPLETE")
            self.assertTrue(resumed["checks"]["all_views_match_full_recompute"])
            self.assertTrue(resumed["checks"]["boundary_samples_passed"])
            self.assertEqual(rerun["run"]["state"], "COMPLETE")
            self.assertEqual(query_count_first, query_count_second)
            self.assertEqual(dedupe_count_first, dedupe_count_second)

    def test_verification_reports_first_value_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_sample_directory(root, seed=DEFAULT_SEED, reset=True)
            db_path = root / "runtime" / "lab.sqlite3"
            with LabEngine(root, db_path, reset=True) as engine:
                engine.run()
            with sqlite3.connect(db_path) as connection:
                connection.execute(
                    "UPDATE mv_course_type SET session_count=session_count+1 "
                    "WHERE rowid=(SELECT MIN(rowid) FROM mv_course_type)"
                )
            with LabEngine(root, db_path) as engine:
                report = engine.run()
            self.assertFalse(report["checks"]["all_views_match_full_recompute"])
            result = report["views"]["mv_course_type"]["verification"]
            self.assertFalse(result["consistent"])
            self.assertEqual(result["first_mismatch"]["kind"], "VALUE_MISMATCH")
            self.assertEqual(result["first_mismatch"]["field"], "session_count")
            self.assertEqual(result["first_mismatch"]["base_minus_view"], -1.0)

    def test_boundary_groups_have_no_omissions_or_extras(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_sample_directory(root, seed=DEFAULT_SEED, reset=True)
            with LabEngine(root, root / "runtime" / "boundary.sqlite3", reset=True) as engine:
                result = engine.check_boundaries_only()["boundary_check"]
            self.assertTrue(result["passed"])
            self.assertTrue(result["dedupe"]["passed"])
            for view_result in result["views"].values():
                self.assertTrue(view_result["passed"])
                self.assertEqual(view_result["missing_groups"], [])
                self.assertEqual(view_result["extra_groups"], [])
                self.assertEqual(view_result["source_mismatches"], [])


if __name__ == "__main__":
    unittest.main()

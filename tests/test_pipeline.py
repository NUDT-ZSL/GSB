import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest

from qrw.cli import main
from qrw.data import default_queries, ensure_assets, ensure_data, open_data, validate_with_sqlite
from qrw.engine import RewriteBudget, RewriteEngine
from qrw.errors import QueryError
from qrw.executor import PlanExecutor, compare_results, stable_value_key
from qrw.normalizer import normalize_plan
from qrw.pipeline import analyze_prepared, default_budget, prepare_query
from qrw.plan import PlanNode, render_plan
from qrw.rules import Check, Rule
from qrw.sql_parser import parse_and_build


class FlipJoinRule(Rule):
    name = "test_flip_join"
    priority = 1

    def propose(self, root, path, node):
        if node.kind != "join":
            return None
        candidate = root.clone()
        parts = [int(part) for part in path.split(".")]
        target = candidate
        for part in parts[1:]:
            target = target.children[part]
        target.children = [target.children[1], target.children[0]]
        return self._proposal(
            self.name,
            self.priority,
            path,
            node,
            candidate,
            {"test": "oscillation"},
            [Check("test_condition", True, {})],
        )


class AlwaysChangeRule(Rule):
    name = "test_always_change"
    priority = 1

    def propose(self, root, path, node):
        candidate = root.clone()
        target = candidate
        for part in [int(p) for p in path.split(".")][1:]:
            target = target.children[part]
        target.props["test_counter"] = int(target.props.get("test_counter", 0)) + 1
        return self._proposal(
            self.name,
            self.priority,
            path,
            node,
            candidate,
            {"test": "budget"},
            [Check("test_condition", True, {})],
        )


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.data_dir = os.path.join(cls.temp.name, "data")
        ensure_assets(cls.data_dir, regenerate=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def _analyze(self, query):
        prepared = prepare_query(query["sql"], self.data_dir)
        return analyze_prepared(
            query,
            prepared,
            self.data_dir,
            budget=default_budget(),
            result_limit=20,
            data_version_value="test-data-version",
            config_sig="test-config",
        )

    def test_default_queries_rewrite_and_match(self):
        reports = [self._analyze(query) for query in default_queries()]
        self.assertEqual(len(reports), 8)
        for report in reports:
            self.assertTrue(report["execution"]["comparison"]["match"], report["id"])
            self.assertTrue(report["equivalence"]["all_accepted_rewrites_verified"], report["id"])
        rules = {
            trace["rule"]
            for report in reports
            for trace in report["rewrite"]["traces"]
            if trace["status"] == "accepted"
        }
        self.assertEqual(
            rules,
            {
                "predicate_pushdown",
                "projection_pruning",
                "join_reorder",
                "subquery_decorrelation",
            },
        )
        q003 = next(report for report in reports if report["id"] == "Q003")
        self.assertTrue(
            any(
                trace["rule"] == "subquery_decorrelation" and trace["status"] == "accepted"
                for trace in q003["rewrite"]["traces"]
            )
        )
        q004 = next(report for report in reports if report["id"] == "Q004")
        self.assertIn("rollback", q004["flags"])
        self.assertGreater(q004["equivalence"]["rollback_count"], 0)
        self.assertTrue(q004["execution"]["comparison"]["match"])
        q001 = next(report for report in reports if report["id"] == "Q001")
        kinds = {
            difference["kind"] for difference in q001["normalization"]["differences"]
        }
        self.assertIn("constant_folded", kinds)

    def test_empty_nulls_and_duplicate_keys_match(self):
        queries = {query["id"]: query for query in default_queries()}
        for query_id in ("Q004", "Q005", "Q006"):
            report = self._analyze(queries[query_id])
            self.assertTrue(report["execution"]["comparison"]["match"], query_id)
        q005 = self._analyze(queries["Q005"])
        self.assertEqual(q005["execution"]["original"]["row_count"], 0)
        q006 = self._analyze(queries["Q006"])
        self.assertGreater(q006["execution"]["original"]["row_count"], 0)

    def test_plan_execution_matches_sqlite_benchmark(self):
        conn = sqlite3.connect(os.path.join(self.data_dir, "data.db"))
        try:
            queries = default_queries() + [
                {
                    "id": "ORDER_DESC",
                    "sql": (
                        "SELECT s.room_id AS room_id, s.duration_sec AS duration_sec "
                        "FROM meeting_sessions AS s "
                        "ORDER BY s.room_id DESC, s.duration_sec ASC LIMIT 5"
                    ),
                },
                {
                    "id": "NULL_ORDER",
                    "sql": (
                        "SELECT s.room_id AS room_id, s.session_id AS session_id "
                        "FROM meeting_sessions AS s ORDER BY s.room_id ASC LIMIT 7"
                    ),
                },
                {
                    "id": "INTEGER_DIVISION",
                    "sql": (
                        "SELECT s.meeting_id AS meeting_id, "
                        "SUM(s.duration_sec) / COUNT(*) AS integer_avg "
                        "FROM meeting_sessions AS s GROUP BY s.meeting_id"
                    ),
                },
                {
                    "id": "SCALAR_SUBQUERY",
                    "sql": (
                        "SELECT s.meeting_id AS meeting_id, "
                        "(SELECT COUNT(*) FROM call_records AS c "
                        " WHERE c.session_id = s.session_id) AS calls "
                        "FROM meeting_sessions AS s "
                        "ORDER BY s.meeting_id, s.session_id"
                    ),
                },
            ]
            for query in queries:
                prepared = prepare_query(query["sql"], self.data_dir)
                executor = PlanExecutor(self.data_dir)
                try:
                    result = executor.execute(prepared["normalized"].plan)
                finally:
                    executor.close()
                ours = [tuple(row[column] for column in result["columns"]) for row in result["rows"]]
                expected = conn.execute(query["sql"]).fetchall()
                key = lambda row: tuple(stable_value_key(value) for value in row)
                self.assertEqual(sorted(ours, key=key), sorted(expected, key=key), query["id"])
        finally:
            conn.close()

    def test_unknown_column_is_business_error(self):
        with self.assertRaises(QueryError) as raised:
            validate_with_sqlite(
                self.data_dir,
                "SELECT s.no_such_column FROM meeting_sessions AS s",
            )
        self.assertEqual(raised.exception.code, "E_UNKNOWN_COLUMN")

    def test_normalization_alias_and_conjunct_order(self):
        sql = (
            "SELECT s.meeting_id FROM meeting_sessions AS s "
            "WHERE s.session_id > 10 AND s.session_id < 20"
        )
        built = parse_and_build(sql)
        normalized = normalize_plan(built.plan)
        kinds = {difference["kind"] for difference in normalized.differences}
        self.assertIn("table_alias_removed", kinds)
        self.assertIn("column_qualifier_normalized", kinds)
        self.assertIn("conjuncts_sorted", kinds)
        self.assertNotIn("alias=s", normalized.after_plan)

    def test_cycle_detection(self):
        plan = PlanNode(
            "join",
            {"join_type": "inner", "condition": None},
            [
                PlanNode("scan", {"table": "meeting_sessions", "alias": "meeting_sessions", "columns": ["session_id"]}),
                PlanNode("scan", {"table": "call_records", "alias": "call_records", "columns": ["call_id"]}),
            ],
        )
        result = RewriteEngine(rules=[FlipJoinRule()], budget=RewriteBudget(max_applications=20, max_signatures=20, max_seconds=2)).rewrite(plan)
        self.assertEqual(result["termination"], "cycle")
        self.assertTrue(
            any(trace["status"] == "cycle_detected" for trace in result["traces"])
        )
        self.assertTrue(result["termination_detail"]["cycle_path"])

    def test_application_budget(self):
        plan = PlanNode("project", {"items": [], "limit": None}, [PlanNode("single", {"rows": 1})])
        result = RewriteEngine(
            rules=[AlwaysChangeRule()],
            budget=RewriteBudget(max_applications=2, max_signatures=20, max_seconds=2),
        ).rewrite(plan)
        self.assertEqual(result["termination"], "budget_exhausted")
        self.assertEqual(result["termination_detail"]["reason"], "application_count")
        self.assertEqual(result["applications"], 2)
        self.assertTrue(
            any(trace["status"] == "budget_exhausted" for trace in result["traces"])
        )

    def test_signature_budget(self):
        plan = PlanNode("project", {"items": [], "limit": None}, [PlanNode("single", {"rows": 1})])
        result = RewriteEngine(
            rules=[AlwaysChangeRule()],
            budget=RewriteBudget(max_applications=20, max_signatures=2, max_seconds=2),
        ).rewrite(plan)
        self.assertEqual(result["termination"], "budget_exhausted")
        self.assertEqual(result["termination_detail"]["reason"], "signature_count")
        self.assertEqual(result["applications"], 1)

    def test_result_truncation_flag(self):
        original = {
            "columns": ["x"],
            "rows": [{"x": index} for index in range(6)],
        }
        rewritten = {
            "columns": ["x"],
            "rows": [{"x": index} for index in range(6)],
        }
        comparison = compare_results(original, rewritten, display_limit=3)
        self.assertTrue(comparison["match"])
        self.assertTrue(comparison["truncated"])
        self.assertEqual(comparison["display_range"]["original"], [1, 3])
        self.assertEqual(len(comparison["original_rows"]), 3)

    def test_cli_cache_reuse_and_change_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            data_dir = os.path.join(temp, "data")
            ensure_data(data_dir, regenerate=True)
            query_path = os.path.join(temp, "queries.json")
            query = {
                "queries": [
                    {
                        "id": "C001",
                        "sql": (
                            "SELECT m.status AS status, COUNT(*) AS n "
                            "FROM message_deliveries AS m "
                            "GROUP BY m.status ORDER BY m.status"
                        ),
                    }
                ]
            }
            with open(query_path, "w", encoding="utf-8") as handle:
                json.dump(query, handle)
            first = io.StringIO()
            with contextlib.redirect_stdout(first):
                self.assertEqual(
                    main(["--data-dir", data_dir, "--queries", query_path, "--format", "json"]),
                    0,
                )
            first_report = json.loads(first.getvalue())
            self.assertEqual(first_report["summary"]["cache_hits"], 0)
            self.assertTrue(first_report["queries"][0]["execution"]["comparison"]["match"])
            state_path = os.path.join(data_dir, "rewrite_state.sqlite")
            state = sqlite3.connect(state_path)
            try:
                stored_steps = state.execute(
                    "SELECT COUNT(*) FROM rewrite_steps WHERE query_id = ?", ("C001",)
                ).fetchone()[0]
                stored_reports = state.execute(
                    "SELECT COUNT(*) FROM query_reports WHERE query_id = ?", ("C001",)
                ).fetchone()[0]
            finally:
                state.close()
            self.assertGreater(stored_steps, 0)
            self.assertEqual(stored_reports, 1)

            second = io.StringIO()
            with contextlib.redirect_stdout(second):
                self.assertEqual(
                    main(["--data-dir", data_dir, "--queries", query_path, "--format", "json"]),
                    0,
                )
            second_report = json.loads(second.getvalue())
            self.assertEqual(second_report["summary"]["cache_hits"], 1)
            self.assertTrue(second_report["queries"][0]["reused"])
            self.assertEqual(
                second_report["queries"][0]["cache"]["reuse_source"]["validated_by"].split("+")[0],
                "query_hash",
            )

            query["queries"][0]["sql"] = (
                "SELECT m.retry_count AS retry_count, COUNT(*) AS n "
                "FROM message_deliveries AS m GROUP BY m.retry_count"
            )
            with open(query_path, "w", encoding="utf-8") as handle:
                json.dump(query, handle)
            third = io.StringIO()
            with contextlib.redirect_stdout(third):
                self.assertEqual(
                    main(["--data-dir", data_dir, "--queries", query_path, "--format", "json"]),
                    0,
                )
            third_report = json.loads(third.getvalue())
            self.assertEqual(
                third_report["queries"][0]["cache"]["reason"], "sql_changed"
            )

    def test_data_version_changes_when_content_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            ensure_data(temp, regenerate=True)
            from qrw.data import data_version

            before = data_version(temp)
            conn = open_data(temp)
            conn.execute(
                "UPDATE message_deliveries SET status = 'changed' WHERE delivery_id = 1"
            )
            conn.commit()
            conn.close()
            after = data_version(temp)
            self.assertRegex(after, r"^[0-9a-f]{64}$")
            self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()


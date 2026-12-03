from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path

from bridge_advisor.adjudicator import adjudicate, compare_results
from bridge_advisor.catalog import build_catalog
from bridge_advisor.cli import main as cli_main
from bridge_advisor.cost import CostModel, make_remote_branch
from bridge_advisor.errors import ParseError
from bridge_advisor.generator import (
    connect_readonly,
    database_digest,
    generate_sample_database,
)
from bridge_advisor.model import QuerySpec
from bridge_advisor.schema import SCHEMA
from bridge_advisor.semantics import (
    RULE_AGG_DISTINCT,
    RULE_CROSS_TABLE_OR,
    RULE_NULL_PUSHDOWN,
    RULE_PROJECTION_EXTERNAL,
    check_candidate,
)
from bridge_advisor.sqlparser import parse_query


class CostFormulaTests(unittest.TestCase):
    def test_page_ceiling_and_remote_breakdown(self) -> None:
        model = CostModel()
        branch = make_remote_branch(
            branch="probe",
            rtt_count=1,
            transfer_rows=17,
            transfer_width_bytes=80,
            model=model,
            detail="hand-calculated",
        )
        self.assertEqual(branch.transfer_bytes, 1360)
        self.assertEqual(branch.backfill_pages, 1)
        self.assertEqual(branch.rtt_cost_ms, Decimal("120"))
        self.assertEqual(branch.transfer_cost_ms, Decimal("21.25"))
        self.assertEqual(branch.backfill_cost_ms, Decimal("0.4"))
        self.assertEqual(branch.total_cost_ms, Decimal("141.65"))

    def test_exact_page_boundary(self) -> None:
        model = CostModel(page_size_bytes=4096)
        branch = make_remote_branch(
            branch="boundary",
            rtt_count=1,
            transfer_rows=4096,
            transfer_width_bytes=1,
            model=model,
            detail="exactly one page",
        )
        self.assertEqual(branch.backfill_pages, 1)
        branch = make_remote_branch(
            branch="boundary_plus_one",
            rtt_count=1,
            transfer_rows=4097,
            transfer_width_bytes=1,
            model=model,
            detail="ceil to two pages",
        )
        self.assertEqual(branch.backfill_pages, 2)


class GeneratorAndParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.generated = generate_sample_database(cls.temp.name, seed=20260101)
        cls.conn = connect_readonly(cls.generated.path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.temp.cleanup()

    def test_generator_is_deterministic_for_same_seed(self) -> None:
        second = generate_sample_database(
            self.temp.name, seed=20260101, filename="same-seed.db"
        )
        conn = connect_readonly(second.path)
        try:
            self.assertEqual(database_digest(self.conn), database_digest(conn))
        finally:
            conn.close()
        catalog_a = build_catalog()
        catalog_b = build_catalog()
        self.assertEqual(catalog_a, catalog_b)
        self.assertEqual(
            tuple(query.sql for query in catalog_a),
            tuple(query.sql for query in catalog_b),
        )

    def test_generator_changes_data_for_different_seed(self) -> None:
        other = generate_sample_database(
            self.temp.name, seed=7, filename="other-seed.db"
        )
        conn = connect_readonly(other.path)
        try:
            self.assertNotEqual(database_digest(self.conn), database_digest(conn))
        finally:
            conn.close()

    def test_query_structure_and_predicate_ownership(self) -> None:
        query = next(item for item in build_catalog() if item.query_id == "Q001")
        parsed = parse_query(
            query.sql,
            SCHEMA,
            query.query_id,
            validate_conn=self.conn,
        )
        self.assertEqual(
            tuple(relation.table for relation in parsed.relations),
            ("components", "measurement_points", "sensor_events"),
        )
        self.assertEqual(len(parsed.where_conjuncts), 4)
        self.assertEqual(
            tuple(conjunct.tables for conjunct in parsed.where_conjuncts),
            (("c",), ("p",), ("e",), ("e",)),
        )
        self.assertTrue(all(conjunct.pushable for conjunct in parsed.where_conjuncts))

    def test_cross_table_or_and_null_annotations(self) -> None:
        catalog = build_catalog()
        query2 = next(item for item in catalog if item.query_id == "Q002")
        parsed2 = parse_query(
            query2.sql, SCHEMA, query2.query_id, validate_conn=self.conn
        )
        self.assertFalse(parsed2.where_conjuncts[0].pushable)
        self.assertEqual(
            parsed2.where_conjuncts[0].tables, ("c", "p")
        )
        query4 = next(item for item in catalog if item.query_id == "Q004")
        parsed4 = parse_query(
            query4.sql, SCHEMA, query4.query_id, validate_conn=self.conn
        )
        self.assertTrue(parsed4.where_conjuncts[2].branches[0].null_sensitive)
        self.assertFalse(parsed4.where_conjuncts[2].pushable)

    def test_between_is_not_split_as_two_conjuncts(self) -> None:
        sql = (
            "SELECT c.component_id FROM components c "
            "WHERE c.component_id BETWEEN 1 AND 180 "
            "AND c.bridge_id = 'JZ-01'"
        )
        parsed = parse_query(sql, SCHEMA, "BETWEEN", validate_conn=self.conn)
        self.assertEqual(len(parsed.where_conjuncts), 2)
        self.assertIn("BETWEEN", parsed.where_conjuncts[0].text)

    def test_unknown_column_and_bad_syntax_are_e_parse(self) -> None:
        with self.assertRaises(ParseError) as unknown:
            parse_query(
                "SELECT nope FROM components",
                SCHEMA,
                "UNKNOWN",
                validate_conn=self.conn,
            )
        self.assertEqual(unknown.exception.code, "E_PARSE")
        with self.assertRaises(ParseError) as syntax:
            parse_query(
                "SELECT c.component_id FROM components c WHERE c.bridge_id =",
                SCHEMA,
                "SYNTAX",
                validate_conn=self.conn,
            )
        self.assertEqual(syntax.exception.code, "E_PARSE")


class SemanticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.generated = generate_sample_database(cls.temp.name, seed=20260101)
        cls.conn = connect_readonly(cls.generated.path)
        cls.catalog = build_catalog()
        cls.parsed = {
            item.query_id: parse_query(
                item.sql, SCHEMA, item.query_id, validate_conn=cls.conn
            )
            for item in cls.catalog
        }
        cls.by_query = {item.query_id: item for item in cls.catalog}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.temp.cleanup()

    def candidate(self, query_id: str, candidate_id: str):
        query = self.by_query[query_id]
        return next(item for item in query.candidates if item.candidate_id == candidate_id)

    def test_predicate_rules(self) -> None:
        cross = check_candidate(
            self.parsed["Q002"], self.candidate("Q002", "Q002-C1")
        )
        self.assertFalse(cross.passed)
        self.assertIn(RULE_CROSS_TABLE_OR, cross.rules)
        null = check_candidate(
            self.parsed["Q004"], self.candidate("Q004", "Q004-C1")
        )
        self.assertFalse(null.passed)
        self.assertIn(RULE_NULL_PUSHDOWN, null.rules)

    def test_projection_and_aggregate_rules(self) -> None:
        projection = check_candidate(
            self.parsed["Q003"], self.candidate("Q003", "Q003-C2")
        )
        self.assertFalse(projection.passed)
        self.assertIn(RULE_PROJECTION_EXTERNAL, projection.rules)
        aggregate = check_candidate(
            self.parsed["Q006"], self.candidate("Q006", "Q006-C3")
        )
        self.assertFalse(aggregate.passed)
        self.assertIn(RULE_AGG_DISTINCT, aggregate.rules)
        safe_aggregate = check_candidate(
            self.parsed["Q005"], self.candidate("Q005", "Q005-C3")
        )
        self.assertTrue(safe_aggregate.passed)


class ResultComparisonTests(unittest.TestCase):
    def test_mismatch_reports_row_column_and_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            generated = generate_sample_database(directory, seed=20260101)
            conn = connect_readonly(generated.path)
            try:
                reference = (
                    "SELECT 1 AS k, 'a' AS v "
                    "UNION ALL SELECT 2 AS k, 'b' AS v ORDER BY k"
                )
                candidate = (
                    "SELECT 1 AS k, 'a' AS v "
                    "UNION ALL SELECT 2 AS k, 'c' AS v ORDER BY k"
                )
                comparison = compare_results(conn, reference, candidate)
            finally:
                conn.close()
        self.assertEqual(comparison.status, "MISMATCH")
        self.assertEqual(comparison.mismatch_count, 1)
        self.assertEqual(comparison.first_mismatch_row, 2)
        self.assertEqual(comparison.mismatched_columns, ("v",))
        self.assertFalse(comparison.row_order_match)
        self.assertIn("row=2 column=v", comparison.details[0])


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.generated = generate_sample_database(cls.temp.name, seed=20260101)
        cls.conn = connect_readonly(cls.generated.path)
        cls.analyses = adjudicate(cls.conn)
        cls.by_query = {item.query_id: item for item in cls.analyses}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.temp.cleanup()

    def test_unique_decisions_and_result_match(self) -> None:
        expected = {
            "Q001": ("ADOPT", "Q001-C2"),
            "Q002": ("ADOPT", "Q002-C3"),
            "Q003": ("ADOPT", "Q003-C1"),
            "Q004": ("ADOPT", "Q004-C2"),
            "Q005": ("ADOPT", "Q005-C3"),
            "Q006": ("ADOPT", "Q006-C2"),
            "Q007": ("KEEP_ORIGINAL", None),
        }
        for query_id, (decision, candidate_id) in expected.items():
            analysis = self.by_query[query_id]
            self.assertEqual(analysis.decision, decision)
            self.assertEqual(analysis.selected_candidate_id, candidate_id)
            self.assertIsNotNone(analysis.comparison)
            self.assertEqual(analysis.comparison.status, "MATCH")
            self.assertEqual(analysis.comparison.mismatch_count, 0)

    def test_cheaper_but_unsafe_candidates_are_rejected(self) -> None:
        q3 = self.by_query["Q003"]
        q3_c1 = next(item for item in q3.candidates if item.spec.candidate_id == "Q003-C1")
        q3_c2 = next(item for item in q3.candidates if item.spec.candidate_id == "Q003-C2")
        self.assertLess(q3_c2.total_cost_ms, q3_c1.total_cost_ms)
        self.assertFalse(q3_c2.semantic.passed)
        self.assertEqual(q3_c2.verdict, "REJECTED_SEMANTICS")
        self.assertEqual(q3_c1.verdict, "ADOPTED")

    def test_rejected_query_retains_original_path(self) -> None:
        q7 = self.by_query["Q007"]
        self.assertTrue(all(not item.semantic.passed for item in q7.candidates))
        self.assertIn("原访问路径", q7.decision_reason)
        self.assertEqual(q7.selected_candidate_id, None)
        self.assertEqual(q7.comparison.status, "MATCH")

    def test_parse_error_has_no_cost_estimation(self) -> None:
        bad = QuerySpec(
            query_id="Q_BAD",
            name="bad_query",
            sql="SELECT c.component_id FROM components c WHERE c.unknown_column = 1",
            candidates=(),
        )
        result = adjudicate(self.conn, (bad,))[0]
        self.assertEqual(result.decision, "REJECTED_E_PARSE")
        self.assertIn("E_PARSE", result.parse_error or "")
        self.assertEqual(result.access_ledger, ())
        self.assertEqual(result.candidates, ())
        self.assertIsNone(result.comparison)

    def test_report_is_byte_identical_when_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            args = [
                "--workdir",
                directory,
                "--seed",
                "20260101",
                "--report",
                "report.txt",
                "--manifest",
                "manifest.json",
            ]
            first_stdout = io.StringIO()
            with redirect_stdout(first_stdout):
                cli_main(args)
            first_report = Path(directory, "report.txt").read_bytes()
            first_manifest = Path(directory, "manifest.json").read_bytes()
            second_stdout = io.StringIO()
            with redirect_stdout(second_stdout):
                cli_main(args)
            second_report = Path(directory, "report.txt").read_bytes()
            second_manifest = Path(directory, "manifest.json").read_bytes()
            self.assertEqual(first_report, second_report)
            self.assertEqual(first_manifest, second_manifest)
            self.assertEqual(first_stdout.getvalue(), second_stdout.getvalue())
            self.assertEqual(first_stdout.getvalue().encode("utf-8"), first_report)
            text = first_report.decode("utf-8")
            self.assertIn("| query_id | branch | scan_rows | row_width_bytes | page_size_bytes |", text)
            self.assertIn("| query_id | candidate | branch | rtt_count |", text)
            self.assertIn("mismatch_count=0", text)
            self.assertIn("report_end=true", text)

    def test_cli_validate_sql_exposes_e_parse_without_estimation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = cli_main(
                    [
                        "--workdir",
                        directory,
                        "--validate-sql",
                        "SELECT nope FROM components",
                    ]
                )
            text = output.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertIn("parse_status=REJECTED_E_PARSE", text)
        self.assertIn("E_PARSE", text)
        self.assertIn("cost_estimation=SKIPPED", text)


if __name__ == "__main__":
    unittest.main()

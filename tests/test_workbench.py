"""Standard-library regression tests for the offline workbench."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from course_workbench.engine import run_engine, route_limit_for_catalog
from course_workbench.errors import aggregate_exit_code
from course_workbench.evaluation import evaluate_results
from course_workbench.generator import generate_samples
from course_workbench.indexes import PrereqIndex
from course_workbench.loader import load_samples
from course_workbench.parser import parse_request
from course_workbench.pipeline import run_pipeline
from course_workbench.reporting import file_sha256


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_root = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_root.name)
        cls.samples = cls.root / "samples"
        generate_samples(
            cls.samples,
            seed=20261204,
            course_count=60,
            prereq_depth=4,
            capacity_tight_ratio=0.2,
            request_count=24,
        )
        cls.data = load_samples(cls.samples)
        cls.ranking = run_engine(cls.data)
        cls.evaluation = evaluate_results(cls.ranking["requests"], cls.data.labels)
        cls.output = cls.root / "output"
        cls.pipeline_result = run_pipeline(cls.samples, cls.output)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_root.cleanup()

    def test_generator_is_byte_deterministic(self) -> None:
        second = self.root / "samples_again"
        generate_samples(
            second,
            seed=20261204,
            course_count=60,
            prereq_depth=4,
            capacity_tight_ratio=0.2,
            request_count=24,
        )
        for filename in (
            "courses.json",
            "prerequisites.json",
            "completed.json",
            "requests.json",
            "labels.json",
        ):
            self.assertEqual(
                file_sha256(self.samples / filename),
                file_sha256(second / filename),
                filename,
            )

    def test_parser_extracts_constraints_and_uncertainty_flags(self) -> None:
        teachers = sorted({course["teacher"] for course in self.data.courses})
        gap_request = next(
            request for request in self.data.requests
            if "周六下午" in request["text"]
        )
        query = parse_request(
            gap_request, self.data.course_map, self.data.requirements, teachers
        )
        self.assertTrue(query["target_courses"])
        self.assertTrue(query["interests"])
        self.assertTrue(query["credit_constraints"]["max_credits"] is not None)
        time_constraint = next(
            item for item in query["time_constraints"]
            if item["day"] == "周六" and item["period"] == "下午"
        )
        self.assertEqual(time_constraint["kind"], "prefer")

        ambiguous_request = next(
            request for request in self.data.requests
            if "时间比较灵活" in request["text"]
        )
        ambiguous_query = parse_request(
            ambiguous_request, self.data.course_map, self.data.requirements, teachers
        )
        self.assertIn(
            "AMBIGUOUS_TIME_EXPRESSION",
            {flag["code"] for flag in ambiguous_query["flags"]},
        )

    def test_recursive_prerequisite_chain_is_checked(self) -> None:
        index = PrereqIndex.build(self.data.courses, self.data.requirements)
        target = None
        completed_option = None
        for course_id, groups in self.data.requirements.items():
            for group in groups:
                for option in group.get("options", []):
                    if self.data.requirements.get(option):
                        target = course_id
                        completed_option = option
                        break
                if target:
                    break
            if target:
                break
        self.assertIsNotNone(target)
        self.assertIsNotNone(completed_option)
        result = index.satisfaction(target, {completed_option})
        # The direct option is present, but its own prerequisite chain is not.
        self.assertFalse(result["satisfied"])
        self.assertTrue(result["missing_chain_courses"])

    def test_route_limits_and_truncation_are_consistent(self) -> None:
        limit = route_limit_for_catalog(len(self.data.courses), 2.0, 5, 40)
        self.assertEqual(limit, self.ranking["config"]["route_limit"])
        saw_truncation = False
        for request in self.ranking["requests"]:
            if request["status"] == "isolated":
                continue
            for route in request["route_recall"].values():
                self.assertEqual(
                    route["truncated_count"],
                    max(0, route["matched_count"] - route["selected_count"]),
                )
                self.assertLessEqual(route["selected_count"], limit)
                saw_truncation = saw_truncation or route["truncated_count"] > 0
        self.assertTrue(saw_truncation)

    def test_candidates_keep_route_sources_and_conflicts(self) -> None:
        conflict_candidates = 0
        for request in self.ranking["requests"]:
            for candidate in request["candidates"]:
                self.assertTrue(candidate["route_sources"])
                self.assertIn("route_contributions", candidate)
                self.assertIn("score_breakdown", candidate)
                self.assertIn("conflict_disposition", candidate)
                if candidate["conflict_flagged"]:
                    conflict_candidates += 1
        self.assertGreater(conflict_candidates, 0)

    def test_coverage_gap_is_reported(self) -> None:
        gap_request = next(
            request for request in self.ranking["requests"]
            if any(
                gap["type"] == "time_preference" and "周六" in gap["value"]
                for gap in request["coverage"]["gaps"]
            )
        )
        self.assertEqual(gap_request["coverage"]["status"], "partial")
        self.assertTrue(gap_request["coverage"]["gaps"])

    def test_evaluation_has_expected_metrics(self) -> None:
        aggregate = self.evaluation["aggregate"]
        for key in (
            "mean_precision_at_k",
            "mean_recall_at_k",
            "mean_ndcg_at_k",
            "mean_mrr",
            "top_k_hit_rate",
        ):
            self.assertGreaterEqual(aggregate[key], 0.0)
            self.assertLessEqual(aggregate[key], 1.0)
        self.assertEqual(
            self.evaluation["aggregate"]["requests_evaluated"],
            len(self.data.requests),
        )

    def test_pipeline_is_deterministic_across_output_dirs(self) -> None:
        second = self.root / "output_again"
        result = run_pipeline(self.samples, second)
        self.assertEqual(result["exit_code"], 0)
        for filename in (
            "candidate_rankings.json",
            "queries.json",
            "coverage_gaps.json",
            "evaluation.json",
            "recall_conflict_report.json",
            "business_errors.json",
            "candidate_rankings.csv",
            "coverage_gaps.csv",
            "recall_conflict_report.md",
        ):
            self.assertEqual(
                file_sha256(self.output / filename),
                file_sha256(second / filename),
                filename,
            )

    def test_pipeline_writes_required_artifacts(self) -> None:
        expected = {
            "candidate_rankings.json",
            "queries.json",
            "coverage_gaps.json",
            "evaluation.json",
            "recall_conflict_report.json",
            "business_errors.json",
            "candidate_rankings.csv",
            "coverage_gaps.csv",
            "recall_conflict_report.md",
            "run_manifest.json",
        }
        self.assertEqual(
            {path.name for path in self.output.glob("*") if path.is_file()},
            expected,
        )

    def test_empty_request_is_isolated_with_business_code(self) -> None:
        samples = self.root / "samples_empty"
        output = self.root / "output_empty"
        generate_samples(
            samples,
            seed=20261204,
            course_count=20,
            prereq_depth=3,
            capacity_tight_ratio=0.2,
            request_count=6,
            include_invalid=True,
        )
        result = run_pipeline(samples, output)
        self.assertEqual(result["exit_code"], 10)
        payload = json.loads((output / "business_errors.json").read_text(encoding="utf-8"))
        codes = {error["code"] for error in payload["errors"]}
        self.assertIn(1001, codes)
        empty = next(
            request for request in result["ranking"]["requests"]
            if request["request_id"] == "R-EMPTY"
        )
        self.assertEqual(empty["status"], "isolated")
        self.assertEqual(empty["candidates"], [])
        valid = next(
            request for request in result["ranking"]["requests"]
            if request["request_id"] != "R-EMPTY"
        )
        self.assertGreater(len(valid["candidates"]), 0)

    def test_missing_course_field_and_cycle_are_reported(self) -> None:
        samples = self.root / "samples_bad"
        output = self.root / "output_bad"
        shutil.copytree(self.samples, samples)
        courses = json.loads((samples / "courses.json").read_text(encoding="utf-8"))
        courses[-1].pop("description")
        (samples / "courses.json").write_text(
            json.dumps(courses, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        prerequisites = json.loads(
            (samples / "prerequisites.json").read_text(encoding="utf-8")
        )
        left, right = "MATH101", "MATH102"
        prerequisites.append(
            {"course_id": left, "requirements": [{"group_id": "CYCLE-L", "options": [right]}]}
        )
        prerequisites.append(
            {"course_id": right, "requirements": [{"group_id": "CYCLE-R", "options": [left]}]}
        )
        (samples / "prerequisites.json").write_text(
            json.dumps(prerequisites, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        data = load_samples(samples)
        codes = {error.code for error in data.errors}
        self.assertIn(1002, codes)
        self.assertIn(1003, codes)
        self.assertEqual(aggregate_exit_code(data.errors), 20)
        result = run_pipeline(samples, output)
        self.assertEqual(result["exit_code"], 20)
        payload = json.loads((output / "business_errors.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["exit_code"], 20)
        self.assertEqual(len(result["ranking"]["requests"]), len(data.requests))

    def test_cli_entry_point(self) -> None:
        output = self.root / "output_cli"
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "course_workbench",
                "run",
                "--samples-dir",
                str(self.samples),
                "--output-dir",
                str(output),
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue((output / "candidate_rankings.json").exists())


if __name__ == "__main__":
    unittest.main()


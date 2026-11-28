from __future__ import annotations

import copy
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from star_guide.engine import SessionData, run_engine
from star_guide.generator import DEFAULT_SEED, generate_sample
from star_guide.incremental import compare_full_and_incremental, run_incremental
from star_guide.io_utils import load_json, write_json
from star_guide.model import (
    ATTENTION_HALF_LIFE_S,
    MEMORY_GAIN_MULTIPLIER,
    PROMPT_THRESHOLD,
    STATE_PROMPTED,
    WATCH_THRESHOLD,
)
from star_guide.reference import verify_timeline
from star_guide.reports import build_report
from star_guide.runner import execute_run, load_session


class KernelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_root = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.temp_root.name) / "data"
        generate_sample(cls.data_dir, seed=DEFAULT_SEED)
        cls.session = load_session(cls.data_dir)
        cls.result = run_engine(cls.session)
        cls.report = build_report(cls.result, cls.session)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_root.cleanup()

    def _copy_data(self, case_name: str) -> Path:
        target = Path(self.temp_root.name) / case_name / "data"
        shutil.copytree(self.data_dir, target)
        return target

    def test_generation_is_deterministic(self) -> None:
        first = Path(self.temp_root.name) / "determinism-a"
        second = Path(self.temp_root.name) / "determinism-b"
        generate_sample(first, seed=DEFAULT_SEED)
        generate_sample(second, seed=DEFAULT_SEED)
        first_manifest = load_json(first / "manifest.json")
        second_manifest = load_json(second / "manifest.json")
        self.assertEqual(first_manifest["files"], second_manifest["files"])

    def test_attention_uses_logical_time_delta_and_interest_formula(self) -> None:
        first = self.result.steps[0]
        second = self.result.steps[1]
        self.assertEqual(first["delta_t_s"], 0.0)
        self.assertEqual(second["delta_t_s"], 12.0)
        expected_factor = 0.5 ** (12.0 / ATTENTION_HALF_LIFE_S)
        self.assertAlmostEqual(
            second["attention_decay"]["attention_factor"], expected_factor, places=11
        )
        expected_interest = 100.0 * (1.0 - math.exp(-12.0 / 12.0))
        self.assertAlmostEqual(
            first["interests"]["PEG"]["interest_score"], expected_interest, places=8
        )
        expected_peg_after = 12.0 * expected_factor
        self.assertAlmostEqual(
            second["interests"]["PEG"]["credit"], expected_peg_after, places=8
        )
        self.assertGreater(second["attention_decay"]["dwell_gain"], 0.0)

    def test_state_transitions_only_cross_thresholds(self) -> None:
        self.assertTrue(self.result.transitions)
        for transition in self.result.transitions:
            threshold = transition["crossed_threshold"]
            self.assertLess(transition["previous_alert"], threshold)
            self.assertGreaterEqual(transition["alert"], threshold)
            self.assertIn(threshold, (WATCH_THRESHOLD, PROMPT_THRESHOLD))
        prompted = {
            prompt["constellation"] for prompt in self.result.prompts
        }
        self.assertEqual(prompted, {"PER", "TRI", "ARI"})
        self.assertEqual(
            [prompt["level"] for prompt in self.result.prompts],
            ["light", "emphasis", "closing"],
        )

    def test_prompt_budget_priority_and_defer_reasons(self) -> None:
        prompts = self.result.prompts
        strengths = [
            self.session.constellation_map[prompt["constellation"]][
                "representative_strength"
            ]
            for prompt in prompts
        ]
        self.assertEqual(strengths, sorted(strengths, reverse=True))
        budget_deferred = [
            item
            for item in self.result.deferred_prompts
            if item["reason"] == "budget_exhausted"
        ]
        self.assertTrue(budget_deferred)
        missed = self.report["coverage"]["uncovered_representatives"]
        self.assertEqual([item["constellation"] for item in missed], ["CYG", "PSC"])
        self.assertTrue(all(item["reason"] == "budget_exhausted" for item in missed))
        unguided = self.report["coverage"]["unguided_representatives"]
        memory_unguided = {
            item["constellation"]
            for item in unguided
            if item["reason"] == "memory_suppressed"
        }
        self.assertEqual(memory_unguided, {"AND", "CAS", "PEG"})

    def test_visibility_basis_excludes_faint_hidden_and_nonseason(self) -> None:
        excluded = {
            item["constellation"]: item
            for item in self.report["coverage"]["excluded_representatives"]
        }
        self.assertEqual(excluded["AQR"]["category"], "magnitude_out_of_range")
        self.assertEqual(excluded["OCT"]["category"], "horizon_occluded")
        step_audit = {
            item["constellation"]: item
            for item in self.result.steps[0]["visibility_audit"]
        }
        self.assertFalse(step_audit["LEO"]["candidate"])
        self.assertEqual(step_audit["LEO"]["reason"], "not_seasonal_representative")
        self.assertTrue(step_audit["PEG"]["candidate"])
        self.assertGreaterEqual(len(step_audit["PEG"]["visible_star_ids"]), 2)
        self.assertTrue(step_audit["AQR"]["visible_bodies"])
        self.assertEqual(step_audit["AQR"]["visible_star_ids"], [])

    def test_short_session_reports_threshold_not_reached(self) -> None:
        catalog = load_json(self.data_dir / "catalog.json")
        positions = load_json(self.data_dir / "positions.json")
        interactions = load_json(self.data_dir / "interactions.json")
        interactions["interactions"] = interactions["interactions"][:2]
        short_session = SessionData(catalog, positions, interactions)
        short_result = run_engine(short_session)
        short_report = build_report(short_result, short_session)
        self.assertEqual(short_result.prompts, [])
        reasons = {
            item["constellation"]: item["reason"]
            for item in short_report["coverage"]["unguided_representatives"]
        }
        self.assertEqual(reasons["CYG"], "threshold_not_reached")

    def test_memory_suppression_and_unintroduced_protection(self) -> None:
        prompted_records = [
            memory
            for memory in self.report["memory"]["records"]
            if "prompt" in memory["sources"]
        ]
        self.assertEqual(len(prompted_records), 3)
        later_per = [
            alert
            for step in self.result.steps
            if step["step"] > next(
                prompt["step"]
                for prompt in self.result.prompts
                if prompt["constellation"] == "PER"
            )
            for alert in step["candidate_alerts"]
            if alert["constellation"] == "PER"
            and alert["state"] == STATE_PROMPTED
            and not alert["skip_gain"]
        ]
        self.assertTrue(later_per)
        self.assertTrue(all(item["memory_hit"] for item in later_per))
        self.assertTrue(
            all(item["gain_multiplier"] == MEMORY_GAIN_MULTIPLIER for item in later_per)
        )
        for candidate_id in ("CYG", "PSC"):
            candidate_alerts = [
                item
                for step in self.result.steps
                for item in step["candidate_alerts"]
                if item["constellation"] == candidate_id
            ]
            self.assertTrue(candidate_alerts)
            self.assertTrue(any(not item["memory_hit"] for item in candidate_alerts))
            self.assertTrue(any(item["crossings"] for item in candidate_alerts))
        self.assertTrue(
            all(
                hit["still_in_candidate_set"]
                for hit in self.report["memory"]["hit_aggregates"]
            )
        )

    def test_independent_reference_matches_and_truth(self) -> None:
        from star_guide.reports import build_timeline

        timeline = build_timeline(self.result, self.report)
        truth = load_json(self.data_dir / "truth.json")
        verification = verify_timeline(self.session, timeline, truth)
        self.assertTrue(verification["overall_match"], verification)
        self.assertIsNone(verification["first_mismatch_step"])

    def test_incremental_reuses_prefix_and_matches_every_step(self) -> None:
        mutations = load_json(self.data_dir / "mutations.json")
        outcome = run_incremental(self.session, mutations)
        self.assertTrue(outcome.matched, outcome.report)
        self.assertEqual(outcome.affected_start, 8)
        self.assertEqual(len(outcome.full.steps), 32)
        self.assertEqual(len(outcome.incremental.steps), 32)
        self.assertEqual(
            sum(item["match"] for item in outcome.report["step_comparisons"]), 32
        )
        self.assertIsNone(outcome.report["first_mismatch_step"])

    def test_incremental_comparator_reports_first_mismatch(self) -> None:
        mutations = load_json(self.data_dir / "mutations.json")
        outcome = run_incremental(self.session, mutations)
        corrupted = copy.deepcopy(outcome.incremental)
        corrupted.steps[5]["interests"]["PEG"]["interest_score"] += 1.0
        comparison = compare_full_and_incremental(outcome.full, corrupted)
        self.assertFalse(comparison["match"])
        self.assertEqual(comparison["first_mismatch_step"], 5)
        self.assertIn("interests", comparison["mismatch_detail"]["different_fields"])

    def test_business_errors_preserve_partial_diagnostics(self) -> None:
        cases = [
            ("missing-membership", "E_MISSING_MEMBERSHIP", 10, False),
            ("time-range", "E_TIME_OUT_OF_RANGE", 11, True),
            ("unknown-constellation", "E_UNKNOWN_CONSTELLATION", 12, True),
            ("time-reversed", "E_TIME_REVERSED", 13, True),
        ]
        for (
            case_name,
            business_code,
            exit_code,
            has_partial_steps,
        ) in cases:
            with self.subTest(case=case_name):
                data_dir = self._copy_data(case_name)
                if case_name == "missing-membership":
                    catalog = load_json(data_dir / "catalog.json")
                    del catalog["stars"][0]["constellation"]
                    write_json(data_dir / "catalog.json", catalog)
                else:
                    interactions = load_json(data_dir / "interactions.json")
                    if case_name == "time-range":
                        interactions["interactions"][5]["logical_t_s"] = 400 * 86400
                    elif case_name == "unknown-constellation":
                        interactions["interactions"][5]["select_constellation"] = "NOPE"
                    elif case_name == "time-reversed":
                        interactions["interactions"][5]["logical_t_s"] = 0.0
                    write_json(data_dir / "interactions.json", interactions)
                out_dir = Path(self.temp_root.name) / case_name / "out"
                code, summary = execute_run(data_dir, out_dir)
                self.assertEqual(code, exit_code)
                self.assertEqual(summary["business_code"], business_code)
                error = load_json(out_dir / "error.json")
                self.assertEqual(error["error"]["business_code"], business_code)
                self.assertEqual(error["error"]["exit_code"], exit_code)
                self.assertTrue(error["diagnostics_preserved"])
                diagnostics = (out_dir / "diagnostics.jsonl").read_text(encoding="utf-8")
                if has_partial_steps:
                    self.assertGreater(len(diagnostics.strip().splitlines()), 0)
                    self.assertEqual(error["processed_steps"], 5)

    def test_missing_input_file_still_writes_error_evidence(self) -> None:
        out_dir = Path(self.temp_root.name) / "missing-input-out"
        code, summary = execute_run(
            Path(self.temp_root.name) / "does-not-exist", out_dir
        )
        self.assertEqual(code, 15)
        self.assertEqual(summary["business_code"], "E_IO")
        error = load_json(out_dir / "error.json")
        self.assertEqual(error["error"]["business_code"], "E_IO")
        self.assertEqual(error["processed_steps"], 0)

    def test_cli_process_exit_code_matches_business_error(self) -> None:
        data_dir = self._copy_data("cli-unknown")
        interactions = load_json(data_dir / "interactions.json")
        interactions["interactions"][3]["select_constellation"] = "NOPE"
        write_json(data_dir / "interactions.json", interactions)
        out_dir = Path(self.temp_root.name) / "cli-unknown" / "out"
        process = subprocess.run(
            [
                sys.executable,
                "-m",
                "star_guide",
                "run",
                "--data",
                str(data_dir),
                "--out",
                str(out_dir),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(process.returncode, 12, process.stderr)
        payload = json.loads(process.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["business_code"], "E_UNKNOWN_CONSTELLATION")
        self.assertEqual(load_json(out_dir / "error.json")["error"]["exit_code"], 12)


if __name__ == "__main__":
    unittest.main()

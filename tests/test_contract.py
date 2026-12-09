from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from trial_release.config import FaultSpec, TrainConfig
from trial_release.corpus import generate_boundary_corpus, generate_profile_corpus
from trial_release.parallel import run_parallel_training
from trial_release.reference import run_reference_training
from trial_release.stream import load_corpus
from trial_release.verify import audit_processed_step_ids, compare_runs


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_profile_resolution_and_attribution(self) -> None:
        corpus = self.root / "stress"
        manifest = generate_profile_corpus(corpus, "stress_max")
        resolved = load_corpus(corpus)
        admitted_ids = [step["step_id"] for step in resolved["admitted"]]
        audit = audit_processed_step_ids(resolved, admitted_ids)
        self.assertTrue(audit["passed"], audit)
        self.assertEqual(len(admitted_ids), manifest["expected_resolution"]["admitted_step_count"])
        self.assertEqual(len(admitted_ids), len(set(admitted_ids)))
        self.assertFalse(set(admitted_ids) & set(manifest["scenarios"]["canceled_step_ids"]))
        self.assertGreaterEqual(manifest["counts"]["duplicate_events"], 20)
        self.assertGreaterEqual(manifest["counts"]["post_cancel_retransmitted_steps"], 16)
        self.assertGreaterEqual(manifest["counts"]["raw_arrival_events"], 400)

    def test_boundary_cases_complete_without_nan(self) -> None:
        for case in [
            "single_parameter_fragment",
            "all_padding_positions",
            "steps_lt_microbatch",
            "equal_fragment_lengths",
            "single_step",
        ]:
            with self.subTest(case=case):
                corpus = self.root / case
                generate_boundary_corpus(corpus, case)
                config = TrainConfig(
                    microbatch_size=8 if case in {"steps_lt_microbatch", "single_step"} else 4,
                    window_microbatches=2,
                    worker_count=2,
                )
                reference = run_reference_training(corpus, config)
                parallel = run_parallel_training(corpus, config)
                comparison = compare_runs(reference, parallel)
                self.assertTrue(comparison["passed"], json.dumps(comparison, default=str)[:4000])
                self.assertTrue(parallel["boundary"]["boundary_config_detected"])
                self.assertTrue(comparison["outputs"]["all_outputs_finite"])

    def test_multiprocess_equivalence_and_fault_location(self) -> None:
        corpus = self.root / "mixed"
        generate_boundary_corpus(corpus, "mixed_boundary_tail")
        config = TrainConfig(microbatch_size=1, window_microbatches=2, worker_count=2)
        reference = run_reference_training(corpus, config)
        clean = run_parallel_training(corpus, config)
        self.assertTrue(compare_runs(reference, clean)["passed"])

        faulty = run_parallel_training(
            corpus,
            config,
            fault=FaultSpec(name="duplicate_shared_gradient", window_id=1, rank=1),
        )
        comparison = compare_runs(reference, faulty)
        self.assertFalse(comparison["passed"])
        violation = comparison["gradients"]["first_violation"]
        self.assertIsNotNone(violation)
        self.assertEqual(violation["window_id"], 1)
        self.assertEqual(violation["worker_rank"], 1)
        self.assertEqual(violation["step_id"], "BND-MIXED_BOUNDARY_TAIL-0003")

        double_commit = run_parallel_training(
            corpus,
            config,
            fault=FaultSpec(name="double_optimizer_commit", window_id=1),
        )
        commit_comparison = compare_runs(reference, double_commit)
        self.assertEqual(commit_comparison["optimizer"]["duplicate_windows"], [1])
        self.assertIsNotNone(commit_comparison["optimizer"]["first_drift"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

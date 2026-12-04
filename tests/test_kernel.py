from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gsb_scheduler.estimator import estimate_job
from gsb_scheduler.generator import generate_dataset
from gsb_scheduler.kernel import Kernel
from gsb_scheduler.runner import run_kernel
from gsb_scheduler.scoring import score_candidate
from gsb_scheduler.util import read_json, stable_hash
from gsb_scheduler.views import build_views
from tools.reference_scorer import compute_reference


SEED = 20261205


class KernelAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = generate_dataset(SEED)
        cls.kernel = Kernel(cls.dataset, persist=False)
        cls.snapshot = cls.kernel.run()

    def test_seed_is_deterministic_and_rebuildable(self) -> None:
        rebuilt = generate_dataset(SEED)
        self.assertEqual(self.dataset["dataset_hash"], rebuilt["dataset_hash"])
        self.assertEqual(
            stable_hash({key: value for key, value in self.dataset.items() if key != "dataset_hash"}),
            self.dataset["dataset_hash"],
        )
        other = generate_dataset(SEED + 1)
        self.assertNotEqual(self.dataset["dataset_hash"], other["dataset_hash"])

    def test_estimator_is_unique_and_recommends_overdeclared_reduction(self) -> None:
        job = next(
            item for item in self.dataset["jobs"] if item["job_id"] == "job-over-01"
        )
        first = estimate_job(job)
        second = estimate_job(job)
        self.assertEqual(first, second)
        self.assertIsNotNone(first["recommendation"])
        self.assertLess(
            first["recommendation"]["suggested_cpu"],
            first["recommendation"]["declared_cpu"],
        )
        self.assertLess(
            first["recommendation"]["suggested_mem_mb"],
            first["recommendation"]["declared_mem_mb"],
        )

    def test_scores_are_integer_factor_sums(self) -> None:
        checked = 0
        for evaluations in self.snapshot["evaluations"].values():
            for score in evaluations:
                checked += 1
                self.assertIsInstance(score["total_score"], int)
                self.assertEqual(
                    score["total_score"],
                    sum(factor["points"] for factor in score["factors"]),
                )
        self.assertGreater(checked, 0)

    def test_missing_affinity_has_structured_diagnostic(self) -> None:
        diagnostics = [
            diagnostic
            for diagnostic in self.snapshot["diagnostic_history"]
            if diagnostic["job_id"] == "job-aff-01"
        ]
        self.assertTrue(diagnostics)
        latest = diagnostics[-1]
        self.assertEqual(latest["category"], "AFFINITY_NO_MATCH")
        self.assertIn("affinity_tags", latest["triggered_constraints"])
        self.assertTrue(latest["candidate_evidence"])
        missing_node = next(
            evidence
            for evidence in latest["candidate_evidence"]
            if evidence["node_id"] == "node-06"
        )
        self.assertTrue(missing_node["node_affinity_labels_missing"])
        self.assertEqual(
            missing_node["downweight_reason"],
            "node_affinity_labels_missing",
        )

    def test_quota_shortage_has_numeric_evidence(self) -> None:
        diagnostics = [
            diagnostic
            for diagnostic in self.snapshot["diagnostic_history"]
            if diagnostic["job_id"] == "job-quota-01"
            and diagnostic["category"] == "QUOTA_INSUFFICIENT"
        ]
        self.assertTrue(diagnostics)
        latest = diagnostics[-1]
        self.assertIn(
            "cpu_quota",
            {item["constraint"] for item in latest["candidate_evidence"][0]["constraints"]},
        )
        constraint = next(
            item
            for item in latest["candidate_evidence"][0]["constraints"]
            if item["constraint"] == "cpu_quota"
        )
        self.assertGreater(constraint["shortfall"], 0)

    def test_unavailable_load_sample_is_explicitly_downweighted(self) -> None:
        kernel = Kernel(self.dataset, replay_mode=True, persist=False)
        load_event = next(
            event
            for event in self.dataset["events"]
            if event["type"] == "load"
            and event["sample"]["status"] == "unavailable"
        )
        for event in self.dataset["events"]:
            kernel.process_next_event(capture=False)
            if event["event_id"] == load_event["event_id"]:
                break
        job = kernel.jobs["job-aff-01"]
        node = kernel.nodes[load_event["node_id"]]
        score = score_candidate(
            job,
            node,
            kernel.logical_time,
            node["assigned_cpu"],
            node["assigned_mem_mb"],
        )
        load_factor = next(
            factor for factor in score["factors"] if factor["name"] == "load"
        )
        self.assertEqual(load_factor["points"], 0)
        self.assertTrue(load_factor["downweighted"])
        self.assertIsNotNone(load_factor["reason"])

    def test_high_priority_preemption_stops_at_minimum_and_migrates(self) -> None:
        record = next(
            item
            for item in self.snapshot["preemption_history"]
            if item["incoming_job_id"] == "job-hp-01"
        )
        self.assertEqual(record["target_node_id"], "node-02")
        self.assertIn("job-pre-01", record["victim_jobs"])
        self.assertGreaterEqual(record["freed_cpu"], record["shortfall_before_cpu"])
        self.assertGreaterEqual(
            record["freed_mem_mb"], record["shortfall_before_mem_mb"]
        )
        migration = record["victim_migrations"][0]
        self.assertEqual(migration["migration_status"], "migrated")
        self.assertEqual(migration["original_node_id"], "node-02")
        self.assertEqual(migration["target_node_id"], "node-01")
        self.assertEqual(migration["elapsed_ticks"], 8)
        self.assertTrue(
            migration["recovery_basis"]["group_guarantee"]["satisfied_after_removal"]
        )

    def test_group_guarantee_protects_jobs_from_preemption(self) -> None:
        diagnostic = next(
            item
            for item in self.snapshot["diagnostic_history"]
            if item["job_id"] == "job-hp-protected"
        )
        attempts = diagnostic["preemption_attempt"]["candidate_nodes"]
        protected = [
            candidate
            for node_attempt in attempts
            for candidate in node_attempt.get("protected_candidates", [])
            if candidate["reason"] == "group_guarantee_protected"
        ]
        self.assertTrue(protected)
        self.assertEqual(protected[0]["group"], "group-D")
        self.assertLess(
            protected[0]["usage_after_removal_cpu"],
            protected[0]["guaranteed_cpu"],
        )

    def test_local_incremental_matches_full_replay_each_event(self) -> None:
        self.assertEqual(len(self.kernel.verification_history), len(self.dataset["events"]))
        self.assertTrue(
            all(record["identical"] for record in self.kernel.verification_history)
        )
        for record in self.kernel.verification_history:
            self.assertIsNone(record["first_divergence"])
            self.assertEqual(record["message"], "no_divergence")

    def test_independent_reference_scorer_matches_values_and_rankings(self) -> None:
        result = compute_reference(self.dataset, self.snapshot)
        self.assertTrue(result["identical"])
        self.assertGreater(result["jobs_checked"], 0)
        self.assertEqual(result["estimate_mismatches"], [])
        self.assertEqual(result["score_mismatches"], [])
        self.assertEqual(result["ranking_mismatches"], [])

    def test_views_use_kernel_snapshot_values(self) -> None:
        views = build_views(self.snapshot)
        for job_id, evaluations in self.snapshot["evaluations"].items():
            self.assertEqual(
                views["by_job"][job_id]["current_node_scores"],
                evaluations,
            )
        for placement in self.snapshot["placements"]:
            view_placement = views["by_job"][placement["job_id"]]["current_placement"]
            self.assertEqual(view_placement, placement)
        node_migrations = views["by_node"]["node-01"]["preemption_records"]
        self.assertTrue(
            any(
                record.get("role") == "victim_migration_target"
                and record.get("job_id") == "job-pre-01"
                for record in node_migrations
            )
        )

    def test_snapshot_resume_matches_uninterrupted_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            complete_dir = root / "complete"
            interrupted_dir = root / "interrupted"
            complete = run_kernel(seed=SEED, out_dir=complete_dir)
            self.assertEqual(complete["run_status"], "complete")
            partial = run_kernel(
                seed=SEED,
                out_dir=interrupted_dir,
                max_events=5,
            )
            self.assertEqual(partial["run_status"], "partial")
            resumed = run_kernel(
                seed=SEED,
                out_dir=interrupted_dir,
                resume=True,
            )
            self.assertIsNotNone(resumed["resumed_from"])
            complete_snapshot = read_json(complete_dir / "final_snapshot.json")
            resumed_snapshot = read_json(interrupted_dir / "final_snapshot.json")
            for key in (
                "event_index",
                "logical_time",
                "jobs",
                "nodes",
                "placements",
                "evaluations",
                "diagnostic_history",
                "preemption_history",
                "requeue_history",
                "placement_history",
                "verification_history",
                "counters",
                "snapshot_checksum",
            ):
                self.assertEqual(
                    complete_snapshot[key],
                    resumed_snapshot[key],
                    msg=f"resume mismatch in {key}",
                )
            self.assertTrue(
                read_json(interrupted_dir / "local_vs_full.json")["all_identical"]
            )
            self.assertTrue(
                read_json(interrupted_dir / "reference_verification.json")["identical"]
            )

    def test_adjacent_snapshot_diff_locates_changed_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = run_kernel(seed=SEED, out_dir=Path(tmp))
            self.assertEqual(manifest["run_status"], "complete")
            diff = read_json(Path(tmp) / "snapshot_diff.json")
            self.assertIn("changed_jobs", diff)
            self.assertIn("changed_nodes", diff)
            self.assertIn("first_changed_job", diff)


if __name__ == "__main__":
    unittest.main()

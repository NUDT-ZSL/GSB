from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from artkernel.engine import (
    HARD_FORBIDDEN_REASONS,
    compare_plans,
    compute_plan,
    replay_events,
    run_incremental,
)
from artkernel.report import run_sample
from artkernel.sample import (
    SAMPLE_ID,
    build_sample,
    generate_sample,
    load_sample,
    state_from_sample,
)
from artkernel.util import canonical_json


class KernelAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.sample_root = Path(cls.tempdir.name) / "samples"
        cls.sample_dir = generate_sample(cls.sample_root, SAMPLE_ID)
        (
            cls.manifest,
            cls.topology,
            cls.policies,
            cls.state_data,
            cls.events_data,
            cls.sample_meta,
        ) = load_sample(cls.sample_dir)
        cls.initial_state = state_from_sample(
            cls.topology,
            cls.policies,
            cls.manifest,
            cls.state_data,
        )
        cls.events = cls.events_data["events"]
        cls.incremental, cls.audit, cls.final_state = run_incremental(
            cls.initial_state, cls.events
        )
        cls.full = compute_plan(
            replay_events(cls.initial_state, cls.events)
        )
        cls.comparison = compare_plans(cls.incremental, cls.full)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_sample_generation_is_deterministic(self) -> None:
        first = build_sample()
        second = build_sample()
        self.assertEqual(
            canonical_json(first), canonical_json(second)
        )
        with tempfile.TemporaryDirectory() as other_root:
            other_dir = generate_sample(Path(other_root), SAMPLE_ID)
            for filename in (
                "manifest.json",
                "topology.json",
                "policies.json",
                "state.json",
                "events.json",
                "sample.json",
            ):
                left = hashlib.sha256(
                    (self.sample_dir / filename).read_bytes()
                ).hexdigest()
                right = hashlib.sha256(
                    (other_dir / filename).read_bytes()
                ).hexdigest()
                self.assertEqual(left, right, filename)

    def test_policy_normalization_preserves_sources_and_overrides(
        self,
    ) -> None:
        policy = self.incremental["policy"]
        self.assertEqual(len(policy["catalogue"]), 3)
        schemas = {row["schema"] for row in policy["catalogue"]}
        self.assertEqual(
            schemas,
            {
                "channel-policy/v1",
                "channel-policy/v2",
                "channel-policy/v3",
            },
        )
        self.assertTrue(policy["overridden_rules"])
        for rule in policy["effective_rules"]:
            self.assertIn("document_id", rule["source"])
            self.assertIn("schema", rule["source"])
            self.assertIn("version", rule["source"])
            self.assertIn("declared_seq", rule["source"])
        overridden_ids = {
            row["rule_id"] for row in policy["overridden_rules"]
        }
        self.assertIn("pre-optional-deny", overridden_ids)
        self.assertIn("pre-all", overridden_ids)
        self.assertIn("dr-all", overridden_ids)

    def test_repo_cycle_scc_and_missing_topology_edge(self) -> None:
        topology = self.incremental["topology"]
        self.assertTrue(
            any(
                {"pre", "dr"}.issubset(set(cycle))
                for cycle in topology["cycles"]
            )
        )
        self.assertTrue(any(row["cyclic"] for row in topology["sccs"]))
        missing = [
            row
            for row in topology["required_paths"]
            if row["from"] == "prod" and row["to"] == "cold"
        ]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["code"], "MISSING_TOPOLOGY_EDGE")
        self.assertIn(
            "MISSING_TOPOLOGY_EDGE", topology["business_codes"]
        )
        pre_to_dr = next(
            row
            for row in topology["channel_reachability"]
            if row["source_channel"] == "pre-stable"
            and row["target_channel"] == "dr-stable"
        )
        self.assertTrue(pre_to_dr["structural_reachable"])

    def test_artifact_dependency_cycle(self) -> None:
        cycles = self.incremental["dependency_graph"]["cycles"]
        self.assertTrue(
            any(
                {
                    "acme/cycle-a@1.0.0",
                    "acme/cycle-b@1.0.0",
                }.issubset(set(cycle))
                for cycle in cycles
            )
        )
        for channel in ("pre-stable", "dr-stable"):
            row = self.incremental["decision_index"][
                f"{channel}|acme/cycle-a@1.0.0"
            ]
            self.assertEqual(row["decision"], "missing_dependency")
            self.assertEqual(row["reason_code"], "DEPENDENCY_CYCLE")

    def test_decisions_are_limited_to_four_values(self) -> None:
        values = {
            row["decision"] for row in self.incremental["decisions"]
        }
        self.assertTrue(
            values.issubset(
                {
                    "mirrorable",
                    "missing_dependency",
                    "capacity_insufficient",
                    "policy_forbidden",
                }
            )
        )
        self.assertEqual(len(self.incremental["decisions"]), 39)

    def test_quota_and_bandwidth_exact_boundaries(self) -> None:
        index = self.incremental["decision_index"]
        new = index["pre-stable|acme/new@1.1.0"]
        tiny = index["pre-stable|acme/tiny@1.0.0"]
        self.assertEqual(new["decision"], "mirrorable")
        self.assertEqual(new["quota_after_bytes"], 0)
        self.assertEqual(tiny["decision"], "capacity_insufficient")
        self.assertEqual(tiny["quota_projected_bytes"], -1)
        dr_batches = [
            row
            for row in self.incremental["batches"]
            if row["channel"] == "dr-stable"
        ]
        self.assertEqual(len(dr_batches), 1)
        self.assertEqual(dr_batches[0]["total_bytes"], 250)
        self.assertEqual(
            [row["artifact_id"] for row in dr_batches[0]["items"]],
            ["acme/dr-tool@1.0.0", "acme/audit@1.0.0"],
        )

    def test_batches_respect_dependency_order(self) -> None:
        positions: dict[tuple[str, str], int] = {}
        for position, row in enumerate(self.incremental["decisions"]):
            positions[(row["channel"], row["artifact_id"])] = position
        for batch in self.incremental["batches"]:
            self.assertLessEqual(
                batch["total_bytes"], batch["bandwidth_limit_bytes"]
            )
            for item in batch["items"]:
                decision = self.incremental["decision_index"][
                    f"{batch['channel']}|{item['artifact_id']}"
                ]
                for dependency_id in decision["dependencies"]:
                    dependency = self.incremental["decision_index"].get(
                        f"{batch['channel']}|{dependency_id}"
                    )
                    if dependency and dependency["needs_write"]:
                        self.assertLess(
                            positions[
                                (batch["channel"], dependency_id)
                            ],
                            positions[
                                (batch["channel"], item["artifact_id"])
                            ],
                        )

    def test_incremental_matches_independent_full_baseline(self) -> None:
        self.assertTrue(self.comparison["consistent"])
        self.assertIsNone(self.comparison["first_divergence"])
        self.assertTrue(self.comparison["mirrorable_match"])
        self.assertTrue(self.comparison["deferred_match"])
        self.assertTrue(self.comparison["forbidden_match"])
        self.assertTrue(
            self.comparison["first_blocking_dependency_match"]
        )

    def test_ledger_is_conserved_and_recomputable(self) -> None:
        ledger = self.incremental["ledger"]
        self.assertTrue(ledger["conserved"])
        self.assertEqual(ledger["discrepancies"], [])
        decision_bytes = sum(
            row["transfer_bytes"]
            for row in self.incremental["decisions"]
            if row["decision"] == "mirrorable" and row["needs_write"]
        )
        batch_bytes = sum(
            batch["total_bytes"] for batch in self.incremental["batches"]
        )
        self.assertEqual(ledger["totals"]["mirror_bytes"], decision_bytes)
        self.assertEqual(ledger["totals"]["mirror_bytes"], batch_bytes)
        for channel in ledger["channels"]:
            self.assertTrue(channel["conserved"])
            self.assertLessEqual(
                channel["disk_occupied_after_bytes"],
                channel["disk_quota_bytes"],
            )

    def test_cleanup_candidates_and_consistency(self) -> None:
        cleanup = self.incremental["cleanup"]
        candidates = {
            row["artifact_id"]: row for row in cleanup["candidates"]
        }
        self.assertEqual(
            candidates["acme/optional@1.0.0"]["reason_code"],
            "BROKEN_DEPENDENCY_CHAIN",
        )
        self.assertEqual(
            candidates["archive/legacy@0.9.0"]["reason_code"],
            "NO_CHANNEL_REFERENCE",
        )
        self.assertTrue(cleanup["consistency_audit"]["consistent"])
        candidate_ids = set(candidates)
        planned_ids = {
            row["artifact_id"]
            for row in self.incremental["decisions"]
            if row["decision"] == "mirrorable" and row["needs_write"]
        }
        deferred_ids = {
            row["artifact_id"]
            for row in self.incremental["decisions"]
            if row["decision"] == "capacity_insufficient"
        }
        forbidden_ids = {
            row["artifact_id"]
            for row in self.incremental["decisions"]
            if row["decision"] == "policy_forbidden"
            and row["reason_code"] in HARD_FORBIDDEN_REASONS
        }
        self.assertFalse(candidate_ids & planned_ids)
        self.assertFalse(candidate_ids & deferred_ids)
        self.assertFalse(candidate_ids & forbidden_ids)

    def test_event_closure_and_dual_checkpoints(self) -> None:
        audit = {row["seq"]: row for row in self.audit}
        self.assertIn(
            "acme/optional@1.0.0",
            audit[2]["affected_artifacts"],
        )
        self.assertIn("pre-stable", audit[4]["affected_channels"])
        self.assertIn("dr-stable", audit[4]["affected_channels"])
        self.assertEqual(audit[5]["type"], "topology_change")
        self.assertEqual(audit[5]["affected_channels"], ["dr-stable"])
        for row in self.audit:
            if "dual_caliber_check" in row:
                self.assertTrue(
                    row["dual_caliber_check"]["consistent"],
                    (row["seq"], row["dual_caliber_check"]),
                )

    def test_cli_writes_complete_output_set(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output_dir = Path(temp) / "reports"
            result = run_sample(
                self.sample_dir,
                output_dir,
                command="python3 main.py fixed-seed-621 reports",
            )
            self.assertTrue(result["comparison"]["consistent"])
            expected = {
                "summary.json",
                "decisions.json",
                "decisions.csv",
                "policies.normalized.json",
                "topology.json",
                "batches.json",
                "deferred.csv",
                "incremental.json",
                "full-baseline.json",
                "comparison.json",
                "ledger.json",
                "cleanup.json",
                "cleanup.csv",
                "batches.csv",
                "dual-review.json",
                "run-manifest.json",
            }
            self.assertTrue(
                expected.issubset(
                    {path.name for path in output_dir.iterdir()}
                )
            )
            summary = json.loads(
                (output_dir / "summary.json").read_text(encoding="utf-8")
            )
            self.assertTrue(summary["acceptance"]["incremental_equals_full"])
            self.assertTrue(
                summary["acceptance"]["boundary_samples_passed"]
            )
            manifest = json.loads(
                (output_dir / "run-manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(manifest["sample_id"], SAMPLE_ID)
            self.assertTrue(manifest["outputs"])


if __name__ == "__main__":
    unittest.main()

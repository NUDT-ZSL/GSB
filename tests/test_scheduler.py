from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from port_scheduler.checker import compare
from port_scheduler.config import normalize_scenario
from port_scheduler.engine import run_scenario
from port_scheduler.generator import build_scenario, build_truth
from port_scheduler.util import stable_json_dumps, write_json


class GeneratedProfileTests(unittest.TestCase):
    def test_hard_constraint_blocks_every_domain(self) -> None:
        raw = build_scenario(seed=17, profile="hard_block")
        result = run_scenario(raw)
        final = result["snapshots"][-1]["groups"][0]
        self.assertIn("hard_constraint_block", result["summary"]["branchFindings"])
        self.assertEqual(len(final["pendingPods"]), 3)
        self.assertTrue(
            all(
                item["reasonCode"] == "hard_constraint_blocked"
                for item in result["summary"]["pendingPods"]
            )
        )
        for snapshot in result["snapshots"]:
            for decision in snapshot["decisions"]:
                self.assertEqual(decision["status"], "unsatisfiable")
                self.assertIsNone(decision["node"])
        self.assertEqual(result["summary"]["scheduledBindings"], [])
        truth = build_truth(raw)
        self.assertIn("hard_constraint_block", truth["expectedBranches"])

    def test_soft_constraint_stacks_on_last_berth(self) -> None:
        raw = build_scenario(seed=18, profile="soft_stack")
        result = run_scenario(raw)
        final = result["snapshots"][-1]["groups"][0]
        constraints = final["constraints"]
        self.assertEqual(len(constraints[0]["domains"]), 1)
        counts = constraints[0]["counts"]
        self.assertGreater(list(counts.values())[0], 1)
        self.assertIn(
            "soft_constraint_stacking", result["summary"]["branchFindings"]
        )
        self.assertTrue(all(
            decision["status"] == "bound"
            for decision in result["decisions"]
        ))

    def test_label_missing_nodes_are_not_in_distribution(self) -> None:
        raw = build_scenario(seed=19, profile="label_missing")
        result = run_scenario(raw)
        truth = build_truth(raw)
        self.assertEqual(
            sorted(issue["node"] for issue in result["summary"]["labelIssues"]),
            truth["excludedLabelNodes"],
        )
        self.assertIn("label_missing", result["summary"]["branchFindings"])
        initial = result["snapshots"][0]["groups"][0]["constraints"][0]
        for excluded in truth["excludedLabelNodes"]:
            self.assertNotIn(excluded, initial["domains"])
            self.assertNotIn(
                excluded,
                {
                    node
                    for domain in initial["domains"]
                    for node in domain["nodes"]
                },
            )
        self.assertEqual(
            initial["counts"],
            {
                "berth-019-A": 1,
                "berth-019-B": 1,
                "berth-019-C": 0,
            },
        )

    def test_no_existing_match_has_explicit_conclusion(self) -> None:
        raw = build_scenario(seed=20, profile="no_existing_match")
        result = run_scenario(raw)
        baseline = result["snapshots"][0]["groups"][0]["constraints"][0]
        self.assertEqual(baseline["status"], "no_matching_pods")
        self.assertEqual(baseline["globalMatchingReplicaCount"], 0)
        self.assertIn(
            "no_existing_match", result["summary"]["branchFindings"]
        )

    def test_rebalance_suggestion_and_scale_down_accounting(self) -> None:
        raw = build_scenario(seed=21, profile="rebalance")
        result = run_scenario(raw)
        baseline = result["snapshots"][0]
        suggestion = baseline["rebalanceSuggestions"][0]
        self.assertEqual(suggestion["status"], "suggested")
        self.assertEqual(suggestion["currentSkew"], 3)
        self.assertEqual(suggestion["projectedSkew"], 2)
        self.assertTrue(suggestion["sourceDomain"])
        self.assertTrue(suggestion["destinationDomain"])
        after_scale = result["snapshots"][1]
        change = after_scale["skewChanges"][0]
        self.assertEqual(change["beforeObservedSkew"], 3)
        self.assertEqual(change["afterObservedSkew"], 2)
        self.assertEqual(change["deltaSkew"], -1)


class DeterminismAndCheckerTests(unittest.TestCase):
    def test_generator_bytes_are_stable(self) -> None:
        first = stable_json_dumps(build_scenario(seed=33, profile="soft_stack"))
        second = stable_json_dumps(build_scenario(seed=33, profile="soft_stack"))
        self.assertEqual(first, second)
        other = stable_json_dumps(build_scenario(seed=34, profile="soft_stack"))
        self.assertNotEqual(first, other)

    def test_engine_result_is_stable(self) -> None:
        raw = build_scenario(seed=35, profile="label_missing")
        first = stable_json_dumps(run_scenario(raw))
        second = stable_json_dumps(run_scenario(raw))
        self.assertEqual(first, second)

    def test_checker_matches_and_detects_tampering(self) -> None:
        raw = build_scenario(seed=36, profile="rebalance")
        scenario = normalize_scenario(raw)
        result = run_scenario(raw)
        self.assertEqual(compare(scenario, result), [])

        tampered = copy.deepcopy(result)
        tampered["bindings"][0]["node"] = "tampered-node"
        if tampered["decisions"]:
            tampered["decisions"][0]["status"] = "unsatisfiable"
        differences = compare(scenario, tampered)
        self.assertTrue(differences)
        self.assertTrue(any("binding" in row for row in differences))

    def test_checker_cli_returns_nonzero_for_difference(self) -> None:
        raw = build_scenario(seed=37, profile="hard_block")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scenario_path = root / "scenario.json"
            write_json(scenario_path, raw)
            result = run_scenario(raw)
            result["snapshots"][0]["groups"][0]["constraints"][0]["counts"] = {
                "wrong": 1
            }
            run_dir = root / "run"
            write_json(run_dir / "run.json", result)
            code, differences = __import__(
                "port_scheduler.checker", fromlist=["check_run"]
            ).check_run(scenario_path, run_dir)
            self.assertNotEqual(code, 0)
            self.assertTrue(any("counts" in row for row in differences))


class ScoringTests(unittest.TestCase):
    def test_equal_skew_delta_prefers_larger_free_capacity(self) -> None:
        raw = {
            "groups": [
                {
                    "name": "soft",
                    "pods": [],
                    "topologySpreadConstraints": [
                        {
                            "maxSkew": 1,
                            "whenUnsatisfiable": "ScheduleAnyway",
                            "topologyKey": "zone",
                            "labelSelector": {"matchLabels": {"app": "soft"}},
                        }
                    ],
                }
            ],
            "nodes": [
                {
                    "name": "node-a",
                    "labels": {"zone": "berth-a"},
                    "allocatablePods": 2,
                },
                {
                    "name": "node-b",
                    "labels": {"zone": "berth-b"},
                    "allocatablePods": 4,
                },
            ],
            "existingPods": [
                {
                    "name": "soft-a",
                    "labels": {"app": "soft"},
                    "nodeName": "node-a",
                },
                {
                    "name": "soft-b",
                    "labels": {"app": "soft"},
                    "nodeName": "node-b",
                },
            ],
            "events": [
                {
                    "t": 1,
                    "type": "rollout",
                    "group": "soft",
                    "pods": [{"name": "soft-new", "labels": {"app": "soft"}}],
                }
            ],
        }
        result = run_scenario(raw)
        decision = result["decisions"][0]
        self.assertEqual(decision["status"], "bound")
        self.assertEqual(decision["node"], "node-b")
        self.assertEqual(decision["candidateScores"][0]["node"], "node-b")
        self.assertEqual(decision["candidateScores"][0]["skewDelta"], 1)


class ExtraCoverageTests(unittest.TestCase):
    def test_invalid_group_does_not_bind_but_valid_group_does(self) -> None:
        raw = {
            "groups": [
                {
                    "name": "bad",
                    "pods": [],
                    "topologySpreadConstraints": [
                        {
                            "maxSkew": -1,
                            "whenUnsatisfiable": "DoNotSchedule",
                            "topologyKey": "zone",
                            "labelSelector": {"matchLabels": {"app": "bad"}},
                        }
                    ],
                },
                {
                    "name": "good",
                    "pods": [],
                    "topologySpreadConstraints": [
                        {
                            "maxSkew": 1,
                            "whenUnsatisfiable": "ScheduleAnyway",
                            "topologyKey": "zone",
                            "labelSelector": {"matchLabels": {"app": "good"}},
                        }
                    ],
                },
            ],
            "nodes": [
                {
                    "name": "node-a",
                    "labels": {"zone": "berth-a"},
                    "allocatablePods": 3,
                }
            ],
            "existingPods": [],
            "events": [
                {
                    "t": 1,
                    "type": "rollout",
                    "group": "bad",
                    "pods": [{"name": "bad-new", "labels": {"app": "bad"}}],
                },
                {
                    "t": 1,
                    "type": "rollout",
                    "group": "good",
                    "pods": [{"name": "good-new", "labels": {"app": "good"}}],
                },
            ],
        }
        result = run_scenario(raw)
        by_pod = {item["pod"]: item for item in result["decisions"]}
        self.assertEqual(by_pod["bad-new"]["status"], "invalid_constraint")
        self.assertIsNone(by_pod["bad-new"]["node"])
        self.assertEqual(by_pod["good-new"]["status"], "bound")
        self.assertEqual(by_pod["good-new"]["node"], "node-a")


if __name__ == "__main__":
    unittest.main()

"""Acceptance tests for topology-safe batches, pause attribution, and ledger replay."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scan_rollout.engine import compare_events, run_from_input
from scan_rollout.kernel import (
    apply_events,
    compare_plans,
    plan_batch,
    simulate_remaining,
    verify_state,
)
from scan_rollout.ledger import audit_ledger
from scan_rollout.model import canonical_json, normalize_input, snapshot_state
from scan_rollout.sample import generate_sample, generate_sample_text


def make_input(
    domain_counts: dict[str, int],
    *,
    min_per_domain: int = 2,
    max_unavailable: int = 2,
    capacities: dict[str, int] | None = None,
    enforce_available: bool = True,
) -> dict:
    nodes = []
    replicas = []
    for rack, count in sorted(domain_counts.items()):
        for index in range(count):
            node_id = f"node-{rack}-{index + 1}"
            nodes.append({"node_id": node_id, "rack": rack, "online": True})
            replicas.append(
                {
                    "replica_id": f"{rack}-pod-{index + 1:02d}",
                    "node_id": node_id,
                    "rack": rack,
                    "version": "v1",
                    "ready": True,
                }
            )
    total = len(replicas)
    return {
        "seed": 99,
        "nodes": nodes,
        "services": [
            {
                "service_id": "scan",
                "old_version": "v1",
                "new_version": "v2",
                "config": {
                    "max_unavailable": max_unavailable,
                    "min_replicas_per_domain": min_per_domain,
                    "max_pods_per_rack": capacities or {},
                    "min_available_replicas": total,
                    "enforce_available_lower_bound": enforce_available,
                },
                "replicas": replicas,
            }
        ],
    }


class NormalizationTests(unittest.TestCase):
    def test_missing_rack_is_separately_unassignable(self) -> None:
        raw = make_input({"rack-A": 2, "rack-B": 2}, min_per_domain=2)
        raw["services"][0]["replicas"].append(
            {
                "replica_id": "orphan-1",
                "node_id": "unmapped-node",
                "version": "v1",
                "ready": True,
            }
        )
        raw["services"][0]["config"]["min_available_replicas"] = 5
        state = normalize_input(raw)
        snapshot = snapshot_state(state)["services"][0]

        self.assertEqual(snapshot["assignable"], 4)
        self.assertEqual(snapshot["unassignable_count"], 1)
        self.assertEqual(
            snapshot["unassignable"][0]["reason"], "missing_rack_label"
        )
        self.assertEqual(
            [(row["domain"], row["total"]) for row in snapshot["domains"]],
            [("rack-A", 2), ("rack-B", 2)],
        )
        self.assertEqual(snapshot["balance"]["max_skew"], 0)
        self.assertEqual(snapshot["balance"]["sum_absolute_deviation_scaled"], 0)

        planned = plan_batch(state, 1)
        decision = next(
            item
            for item in planned["stalls"][0]["candidate_decisions"]
            if item["replica_id"] == "orphan-1"
        )
        self.assertEqual(decision["reason"], "missing_rack_label")
        self.assertEqual(planned["stalls"][0]["status"], "paused")

    def test_balance_deviation_is_exact(self) -> None:
        raw = make_input({"rack-A": 2, "rack-B": 2, "rack-C": 0}, min_per_domain=1)
        # Add an explicitly declared empty rack to the topology domain registry.
        raw["racks"] = ["rack-A", "rack-B", "rack-C"]
        state = normalize_input(raw)
        state["services"]["scan"]["domains"] = ["rack-A", "rack-B", "rack-C"]
        snapshot = snapshot_state(state)["services"][0]
        balance = snapshot["balance"]

        self.assertEqual(balance["total_assignable"], 4)
        self.assertEqual(balance["domain_count"], 3)
        self.assertEqual(balance["sum_absolute_deviation_scaled"], 8)
        self.assertEqual(balance["sum_absolute_deviation"], 2.666667)
        self.assertEqual(balance["max_skew"], 2)


class BatchSelectionTests(unittest.TestCase):
    def test_max_unavailable_is_upper_bound_and_lower_bound_is_hard(self) -> None:
        state = normalize_input(
            make_input(
                {"rack-A": 4, "rack-B": 2},
                min_per_domain=2,
                max_unavailable=3,
            )
        )
        plan = plan_batch(state, 1)
        action = plan["actions"]["scan"]
        evicted_ids = [item["replica_id"] for item in action["evictions"]]

        self.assertEqual(evicted_ids, ["rack-A-pod-01", "rack-A-pod-02"])
        self.assertLessEqual(len(evicted_ids), 3)
        after_evictions = action["distribution_after_evictions"]
        by_domain = {row["domain"]: row["total"] for row in after_evictions["domains"]}
        self.assertEqual(by_domain, {"rack-A": 2, "rack-B": 2})
        self.assertTrue(action["eviction_safety"]["ok"])

        decisions = {
            item["replica_id"]: item for item in action["candidate_decisions"]
        }
        self.assertEqual(decisions["rack-B-pod-01"]["reason"], "would_break_total_lower_bound")
        self.assertEqual(decisions["rack-B-pod-02"]["reason"], "would_break_total_lower_bound")
        self.assertEqual(decisions["rack-A-pod-01"]["decision"], "selected")
        self.assertEqual(decisions["rack-A-pod-02"]["decision"], "selected")

    def test_max_unavailable_one_selects_one_stable_replica(self) -> None:
        state = normalize_input(
            make_input(
                {"rack-A": 4, "rack-B": 4},
                min_per_domain=2,
                max_unavailable=1,
            )
        )
        plan = plan_batch(state, 1)
        action = plan["actions"]["scan"]
        self.assertEqual(
            [item["replica_id"] for item in action["evictions"]],
            ["rack-A-pod-01"],
        )

    def test_capacity_prevents_replacement_in_small_domain(self) -> None:
        state = normalize_input(
            make_input(
                {"rack-A": 3, "rack-B": 2},
                min_per_domain=2,
                max_unavailable=2,
                capacities={"rack-A": 3, "rack-B": 2},
            )
        )
        plan = plan_batch(state, 1)
        action = plan["actions"]["scan"]
        self.assertEqual(len(action["evictions"]), 1)
        self.assertEqual(action["evictions"][0]["domain"], "rack-A")
        self.assertTrue(all(item["domain"] != "rack-B" for item in action["creations"]))

        final_snapshot = action["distribution_after"]
        for row in final_snapshot["domains"]:
            self.assertFalse(row["over_capacity"], row)


class PauseAndVerificationTests(unittest.TestCase):
    def test_limit_sample_pauses_with_domain_attribution(self) -> None:
        state = normalize_input(
            make_input(
                {"rack-A": 3, "rack-B": 2},
                min_per_domain=2,
                max_unavailable=2,
                capacities={"rack-A": 3, "rack-B": 2},
            )
        )
        result = simulate_remaining(state)

        self.assertEqual(result["status"], "paused")
        self.assertEqual(len(result["pauses"]), 1)
        pause = result["pauses"][0]
        self.assertEqual(pause["batch_no"], 4)
        self.assertEqual(pause["status"], "paused")
        self.assertEqual(len(pause["conflicts"]), 1)
        conflict = pause["conflicts"][0]
        self.assertEqual(conflict["domain"], "rack-B")
        self.assertEqual(conflict["current_replicas"], 2)
        self.assertEqual(conflict["lower_bound"], 2)
        self.assertEqual(
            [item["replica_id"] for item in conflict["pending_evictions"]],
            ["rack-B-pod-01", "rack-B-pod-02"],
        )
        self.assertEqual(
            [batch["batch_no"] for batch in result["batches"]],
            [1, 2, 3],
        )
        final = verify_state(result["state"], statuses=result["statuses"])
        self.assertEqual(final["status"], "paused")
        self.assertEqual(final["old_version_remaining"][0]["count"], 2)

    def test_available_floor_blocks_ready_eviction(self) -> None:
        raw = make_input(
            {"rack-A": 4, "rack-B": 2},
            min_per_domain=2,
            max_unavailable=2,
            enforce_available=True,
        )
        raw["services"][0]["replicas"][0]["ready"] = False
        state = normalize_input(raw)
        state["services"]["scan"]["config"]["min_available_replicas"] = 6
        plan = plan_batch(state, 1)
        action = plan["actions"]["scan"]
        after = action["distribution_after_evictions"]
        available = {row["domain"]: row["available"] for row in after["domains"]}
        self.assertGreaterEqual(available["rack-A"], 2)
        self.assertTrue(action["eviction_safety"]["ok"])

    def test_missing_rack_leaves_service_partial_without_topology_conflict(self) -> None:
        raw = make_input({"rack-A": 1}, min_per_domain=0, max_unavailable=1)
        raw["services"][0]["replicas"].append(
            {
                "replica_id": "orphan-z",
                "node_id": "unknown-node",
                "version": "v1",
                "ready": True,
            }
        )
        state = normalize_input(raw)
        result = simulate_remaining(state)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["pauses"][0]["status"], "partial")
        self.assertEqual(result["pauses"][0]["conflicts"], [])


class DeterminismAndLedgerTests(unittest.TestCase):
    def test_generator_is_byte_stable_and_seed_sensitive(self) -> None:
        self.assertEqual(generate_sample_text(42), generate_sample_text(42))
        seeds = [1, 2, 3, 42, 43, 20261205]
        samples = [generate_sample(seed) for seed in seeds]
        totals = {len(sample["services"][0]["replicas"]) for sample in samples}
        deviations = {
            snapshot_state(normalize_input(sample))["services"][0]["balance"][
                "sum_absolute_deviation_scaled"
            ]
            for sample in samples
        }
        self.assertGreaterEqual(len(totals), 3)
        self.assertGreaterEqual(len(deviations), 3)

    def test_same_seed_gives_identical_adjudication(self) -> None:
        sample = generate_sample(20261205)
        with tempfile.TemporaryDirectory() as directory:
            first = run_from_input(
                sample, db_path=Path(directory) / "first.sqlite"
            )
            second = run_from_input(
                sample, db_path=Path(directory) / "second.sqlite"
            )
        self.assertEqual(canonical_json(first), canonical_json(second))

    def test_resume_matches_uninterrupted_and_audit_replays(self) -> None:
        sample = generate_sample(20261205)
        with tempfile.TemporaryDirectory() as directory:
            full_db = Path(directory) / "full.sqlite"
            resume_db = Path(directory) / "resume.sqlite"
            full = run_from_input(sample, db_path=full_db)
            interrupted = run_from_input(sample, db_path=resume_db, stop_after=2)
            resumed = run_from_input(sample, db_path=resume_db)
            audit = audit_ledger(full_db, run_id=full["run_id"])

            self.assertEqual(interrupted["status"], "interrupted")
            self.assertEqual(interrupted["ledger"]["committed_batches"], [1, 2])
            self.assertEqual(canonical_json(full["batches"]), canonical_json(resumed["batches"]))
            self.assertEqual(canonical_json(full["final"]), canonical_json(resumed["final"]))
            self.assertEqual(canonical_json(full["pauses"]), canonical_json(resumed["pauses"]))
            self.assertTrue(audit["ok"], audit["errors"])
            self.assertEqual(
                audit["checked_batches"],
                list(range(1, full["ledger"]["last_committed_batch"] + 1)),
            )

            with closing(sqlite3.connect(full_db)) as connection:
                duplicates = connection.execute(
                    """
                    SELECT service_id, replica_id, COUNT(*) AS n
                    FROM evictions GROUP BY service_id, replica_id
                    HAVING n > 1
                    """
                ).fetchall()
            self.assertEqual(duplicates, [])

    def test_pause_batch_comes_after_all_safe_committed_batches(self) -> None:
        sample = generate_sample(20261205)
        result = run_from_input(
            sample, db_path=Path(tempfile.mkdtemp()) / "ledger.sqlite"
        )
        self.assertEqual(result["status"], "paused")
        pause_batch = result["final"]["pause_summary"]["batch_no"]
        self.assertEqual(
            result["ledger"]["last_committed_batch"],
            pause_batch - 1,
        )
        conflict = result["final"]["pause_summary"]["conflicts"][0]
        self.assertEqual(conflict["domain"], "rack-A")
        self.assertEqual(conflict["current_replicas"], 2)
        self.assertEqual(conflict["lower_bound"], 2)


class EventRecomputeTests(unittest.TestCase):
    def _two_service_input(self) -> dict:
        raw = make_input({"rack-A": 1, "rack-B": 1}, min_per_domain=0, max_unavailable=1)
        service_one = raw["services"][0]
        service_one["service_id"] = "svc-a"
        for index, replica in enumerate(service_one["replicas"]):
            replica["replica_id"] = f"svc-a-{index + 1}"
        service_two = json.loads(json.dumps(service_one))
        service_two["service_id"] = "svc-b"
        for index, replica in enumerate(service_two["replicas"]):
            replica["replica_id"] = f"svc-b-{index + 1}"
        raw["services"].append(service_two)
        raw["events"] = [
            {
                "seq": 1,
                "type": "replica_ready",
                "replica_id": "svc-b-1",
                "ready": False,
            }
        ]
        return raw

    def test_only_affected_service_is_recomputed_and_plans_match(self) -> None:
        raw = self._two_service_input()
        state = normalize_input(raw)
        event_result = apply_events(state, raw["events"])
        self.assertEqual(event_result["affected_services"], ["svc-b"])

        with tempfile.TemporaryDirectory() as directory:
            comparison = compare_events(
                raw,
                db_path=Path(directory) / "ledger.sqlite",
                events=raw["events"],
                after_batch=0,
            )
        self.assertEqual(comparison["affected_services"], ["svc-b"])
        self.assertEqual(
            comparison["local_recompute"]["services_reused_from_baseline"],
            ["svc-a"],
        )
        self.assertTrue(comparison["comparison"]["consistent"])

    def test_divergence_reports_first_batch_and_field(self) -> None:
        local = {
            "batches": [
                {
                    "batch_no": 1,
                    "actions": {
                        "svc": {
                            "evictions": [
                                {"service_id": "svc", "replica_id": "pod-a"}
                            ]
                        }
                    },
                }
            ],
            "pauses": [],
        }
        full = {
            "batches": [
                {
                    "batch_no": 1,
                    "actions": {
                        "svc": {
                            "evictions": [
                                {"service_id": "svc", "replica_id": "pod-b"}
                            ]
                        }
                    },
                }
            ],
            "pauses": [],
        }
        comparison = compare_plans(local, full)
        self.assertFalse(comparison["consistent"])
        divergence = comparison["first_divergence"]
        self.assertEqual(divergence["batch_no"], 1)
        self.assertEqual(divergence["field"], "evictions")
        self.assertEqual(divergence["local"], [["svc", "pod-a"]])
        self.assertEqual(divergence["full"], [["svc", "pod-b"]])


if __name__ == "__main__":
    unittest.main()


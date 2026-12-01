#!/usr/bin/env python3
from __future__ import annotations

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from route_migration.analysis import analyze_dataset, compute_heat
from route_migration.cli import main as cli_main
from route_migration.common import BusinessError, canonical_json
from route_migration.config import DEFAULT_SEED, Workspace
from route_migration.dataset import load_dataset
from route_migration.executor import (
    apply_batch,
    execute_plan,
    initialize_state,
    load_state,
    validate_batch,
)
from route_migration.generator import generate_dataset, write_dataset
from route_migration.planner import build_batch_plan
from route_migration.reconcile import build_execution_reconciliation, reconcile_state
from route_migration.report import build_migration_report


def build_world(root: Path):
    workspace = Workspace(root / "data").ensure_dirs()
    write_dataset(workspace, DEFAULT_SEED)
    config, resources, events = load_dataset(workspace)
    analysis = analyze_dataset(resources, events, config)
    plan = build_batch_plan(resources, analysis)
    return workspace, config, resources, events, analysis, plan


class DecayReferenceTests(unittest.TestCase):
    def test_known_decay_values_and_order(self) -> None:
        config = {
            "stats_cutoff_ms": 100_000,
            "decay_base": 2,
            "decay_window_ms": 1_000,
            "heat_score_precision": 6,
        }
        events = [
            {
                "event_id": "E1",
                "resource_id": "A",
                "timestamp_ms": 99_000,
                "region": "east",
                "request_type": "audio_guide",
            },
            {
                "event_id": "E2",
                "resource_id": "A",
                "timestamp_ms": 100_000,
                "region": "east",
                "request_type": "audio_guide",
            },
            {
                "event_id": "E3",
                "resource_id": "A",
                "timestamp_ms": 101_000,
                "region": "south",
                "request_type": "audio_guide",
            },
            {
                "event_id": "E4",
                "resource_id": "B",
                "timestamp_ms": 99_000,
                "region": "north",
                "request_type": "route_video",
            },
        ]
        heat = compute_heat(events, config)
        by_id = {row["resource_id"]: row for row in heat["rows"]}
        self.assertEqual([row["resource_id"] for row in heat["rows"]], ["A", "B"])
        self.assertEqual(by_id["A"]["access_count"], 3)
        self.assertEqual(by_id["A"]["last_access_ms"], 101_000)
        self.assertAlmostEqual(by_id["A"]["heat_score_raw"], 0.5 + 1.0 + 2.0, places=12)
        self.assertAlmostEqual(by_id["B"]["heat_score_raw"], 0.5, places=12)
        self.assertEqual(by_id["A"]["heat_score"], 3.5)


class DeterministicGeneratorTests(unittest.TestCase):
    def test_same_seed_replays_identical_dataset(self) -> None:
        first = generate_dataset(DEFAULT_SEED)
        second = generate_dataset(DEFAULT_SEED)
        self.assertEqual(canonical_json(first), canonical_json(second))

        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first_ws = Workspace(Path(first_dir) / "data")
            second_ws = Workspace(Path(second_dir) / "data")
            write_dataset(first_ws, DEFAULT_SEED)
            write_dataset(second_ws, DEFAULT_SEED)
            self.assertEqual(first_ws.events_path.read_bytes(), second_ws.events_path.read_bytes())
            self.assertEqual(
                first_ws.resources_path.read_bytes(),
                second_ws.resources_path.read_bytes(),
            )
            self.assertEqual(
                first_ws.config_path.read_bytes(),
                second_ws.config_path.read_bytes(),
            )


class PipelinePlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_root = Path(tempfile.mkdtemp(prefix="route-migration-test-"))
        self.world = build_world(self.temp_root / "plan")
        (
            self.workspace,
            self.config,
            self.resources,
            self.events,
            self.analysis,
            self.plan,
        ) = self.world

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_root, ignore_errors=True)

    def test_sample_contracts_and_bandwidth(self) -> None:
        capacity = self.analysis["capacity"]
        self.assertEqual(capacity["over_capacity_tiers"], ["edge"])
        self.assertGreater(capacity["tiers"][0]["overage_bytes"], 0)

        recalls = {row["resource_id"]: row for row in self.analysis["recalls"]["rows"]}
        self.assertEqual(self.analysis["recalls"]["record_count"], 2)
        self.assertEqual(recalls["R-ARC-RECALL-01"]["target_tier"], "edge")
        self.assertEqual(recalls["R-ARC-RECALL-02"]["target_tier"], "regional")
        self.assertEqual(
            [row["resource_id"] for row in self.analysis["recalls"]["rows"]],
            ["R-ARC-RECALL-01", "R-ARC-RECALL-02"],
        )

        budget = self.config["batch_bandwidth_bytes"]
        planned_ids: list[str] = []
        for batch in self.plan["batches"]:
            item_bytes = sum(item["size_bytes"] for item in batch["resources"])
            self.assertEqual(item_bytes, batch["total_bytes"])
            self.assertLessEqual(batch["total_bytes"], budget)
            self.assertEqual(len(batch["resource_ids"]), len(set(batch["resource_ids"])))
            self.assertEqual(batch["resource_ids"], [item["resource_id"] for item in batch["resources"]])
            planned_ids.extend(batch["resource_ids"])
        self.assertEqual(len(planned_ids), len(set(planned_ids)))
        self.assertEqual(self.plan["deferred_operations"], [])

        rebuilt = build_batch_plan(self.resources, self.analysis)
        self.assertEqual(canonical_json(rebuilt), canonical_json(self.plan))

    def test_rejected_batches_return_stable_codes_and_do_not_mutate(self) -> None:
        state = initialize_state(self.workspace, self.plan, self.resources, self.config)
        first_batch = copy.deepcopy(self.plan["batches"][0])

        bad_bandwidth = copy.deepcopy(first_batch)
        bad_bandwidth["resources"].append(
            {
                "resource_id": "R-FAKE-OVERSIZE",
                "source_tier": first_batch["source_tier"],
                "target_tier": first_batch["target_tier"],
                "size_bytes": self.config["batch_bandwidth_bytes"] + 1,
                "heat_score": 0.0,
                "heat_score_raw": 0.0,
                "operation_kind": "eviction",
                "priority_order": 999,
            }
        )
        bad_bandwidth["total_bytes"] = sum(item["size_bytes"] for item in bad_bandwidth["resources"])
        with self.assertRaises(BusinessError) as context:
            validate_batch(bad_bandwidth, state, self.config)
        self.assertEqual(context.exception.code, "E_BATCH_BANDWIDTH_EXCEEDED")

        edge_promotion = self.plan["batches"][8]
        with self.assertRaises(BusinessError) as context:
            validate_batch(edge_promotion, state, self.config)
        self.assertEqual(context.exception.code, "E_BATCH_CAPACITY_EXCEEDED")

        conflict_state = copy.deepcopy(state)
        conflict_resource = first_batch["resource_ids"][0]
        conflict_state["resource_snapshot"][conflict_resource]["layer"] = "archive"
        with self.assertRaises(BusinessError) as context:
            validate_batch(first_batch, conflict_state, self.config)
        self.assertEqual(context.exception.code, "E_BATCH_STATE_CONFLICT")

        before_layers = copy.deepcopy(state["resource_snapshot"])
        with self.assertRaises(BusinessError):
            apply_batch(self.workspace, state, edge_promotion, self.config)
        self.assertEqual(state["resource_snapshot"], before_layers)


class RecoveryAndReportTests(unittest.TestCase):
    def test_partial_persistence_resume_matches_one_shot(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="route-migration-recovery-"))
        try:
            recovery_world = build_world(root / "recovery")
            rws, config, resources, events, analysis, plan = recovery_world

            partial_state = execute_plan(rws, plan, resources, config, max_batches=2)
            self.assertEqual(partial_state["status"], "running")
            self.assertEqual(
                sum(item["status"] == "completed" for item in partial_state["batch_progress"]),
                2,
            )
            reloaded = load_state(rws, config)
            ledger = reconcile_state(reloaded)
            self.assertEqual(sum(item["resource_count"] for item in ledger.values()), len(resources))

            final_state = execute_plan(rws, plan, resources, config)
            self.assertEqual(final_state["status"], "completed")
            reconciliation = build_execution_reconciliation(final_state, plan, resources, config)
            self.assertTrue(reconciliation["ok"], reconciliation)

            report = build_migration_report(
                config, resources, events, analysis, plan, final_state, reconciliation
            )
            edge = report["edge_hit_summary"]
            self.assertEqual(edge["before"]["edge_direct_hit_count"], 273)
            self.assertEqual(edge["after"]["edge_direct_hit_count"], 778)
            self.assertEqual(edge["delta"]["edge_direct_hit_count_delta"], 505)

            one_shot_root = root / "oneshot"
            one_world = build_world(one_shot_root)
            ows, oconfig, oresources, _oevents, _oanalysis, oplan = one_world
            one_state = execute_plan(ows, oplan, oresources, oconfig)
            self.assertEqual(
                final_state["resource_snapshot"],
                one_state["resource_snapshot"],
            )
            self.assertEqual(final_state["tiers"], one_state["tiers"])
            self.assertEqual(
                [item["status"] for item in final_state["batch_progress"]],
                ["completed"] * len(plan["batches"]),
            )

            tampered = copy.deepcopy(final_state)
            tampered["tiers"]["edge"]["used_bytes"] += 1
            with self.assertRaises(BusinessError) as context:
                reconcile_state(tampered)
            self.assertEqual(context.exception.code, "E_STATE_RECONCILE")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_cli_interruption_then_resume(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="route-migration-cli-"))
        data_dir = root / "data"
        try:
            paused_code = cli_main(
                ["--data-dir", str(data_dir), "run", "--reset", "--limit", "2"]
            )
            self.assertEqual(paused_code, 2)
            state_path = data_dir / "state" / "migration_state.json"
            self.assertTrue(state_path.exists())

            resumed_code = cli_main(["--data-dir", str(data_dir), "execute"])
            self.assertEqual(resumed_code, 0)
            state = __import__("json").loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "completed")
            reconciliation = __import__("json").loads(
                (data_dir / "output" / "reconciliation.json").read_text(encoding="utf-8")
            )
            self.assertTrue(reconciliation["ok"])
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

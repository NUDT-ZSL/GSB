from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from govcloud_kernel.errors import BusinessError
from govcloud_kernel.generator import (
    generated_devices,
    generated_events,
    generated_project,
)
from govcloud_kernel.graph import build_graph
from govcloud_kernel.loaders import parse_device_ledger, parse_project
from govcloud_kernel.placement import place_shards
from govcloud_kernel.reference import reference_verify
from govcloud_kernel.replan import incremental_replan
from govcloud_kernel.transfer import compute_transfers, edge_records
from govcloud_kernel.replan import compare_incremental_full

ROOT = Path(__file__).resolve().parents[1]


def sample_graph():
    project = parse_project(generated_project())
    ledger = parse_device_ledger(generated_devices())
    return build_graph(project), ledger


def custom_graph(items, capacities, compute_types=("gpu",)):
    project_payload = {
        "project_id": "fallback-fixture",
        "requests": [
            {
                "request_id": "req",
                "service_ids": ["svc"],
                "deadline_ms": 100,
            }
        ],
        "services": [
            {
                "service_id": "svc",
                "request_id": "req",
                "rack_affinity": "rack",
            }
        ],
        "shards": [
            {
                "shard_id": name,
                "service_id": "svc",
                "predecessors": [],
                "param_bytes": memory,
                "compute": compute,
                "input_shape": [1],
                "output_shape": [1],
                "compatible_device_types": list(compute_types),
            }
            for name, memory, compute in items
        ],
    }
    devices_payload = {
        "racks": [
            {
                "rack_id": "rack",
                "inter_rack_bandwidth_bytes_per_second": 1_000_000_000,
            }
        ],
        "devices": [
            {
                "device_id": f"dev-{index}",
                "rack_id": "rack",
                "device_type": "gpu",
                "memory_bytes": capacity,
                "compute_weight": 1,
                "bandwidth_bytes_per_second": 1_000_000_000,
            }
            for index, capacity in enumerate(capacities)
        ],
    }
    return (
        build_graph(parse_project(project_payload)),
        parse_device_ledger(devices_payload),
    )


class ParseTests(unittest.TestCase):
    def test_sample_parse_outputs_topology_and_resources(self):
        graph, _ = sample_graph()
        payload = graph.to_parse_dict()
        self.assertTrue(payload["validation_summary"]["valid"])
        self.assertEqual(payload["validation_summary"]["shard_count"], 14)
        self.assertEqual(payload["validation_summary"]["edge_count"], 11)
        positions = {
            shard_id: index for index, shard_id in enumerate(payload["topological_order"])
        }
        for edge in payload["edges"]:
            self.assertLess(positions[edge["source_shard"]], positions[edge["target_shard"]])
        self.assertEqual(len(payload["rationale_summary"]), 14)
        first = payload["shards"][0]
        self.assertGreater(first["resource_requirements"]["param_bytes"], 0)

    def test_cycle_reports_shard_id(self):
        payload = generated_project()
        by_id = {shard["shard_id"]: shard for shard in payload["shards"]}
        by_id["ocr-preprocess"]["predecessors"] = ["ocr-postprocess"]
        project = parse_project(payload)
        with self.assertRaises(BusinessError) as context:
            build_graph(project)
        self.assertEqual(context.exception.code, "GRAPH_CYCLE")
        self.assertIn(context.exception.shard_id, by_id)

    def test_invalid_param_bytes_reports_shard_id(self):
        payload = generated_project()
        payload["shards"][0]["param_bytes"] = 0
        with self.assertRaises(BusinessError) as context:
            parse_project(payload)
        self.assertEqual(context.exception.code, "SHARD_PARAM_BYTES_INVALID")
        self.assertEqual(context.exception.shard_id, payload["shards"][0]["shard_id"])

    def test_invalid_compute_and_shape(self):
        payload = generated_project()
        payload["shards"][0]["compute"] = "many"
        with self.assertRaises(BusinessError) as context:
            parse_project(payload)
        self.assertEqual(context.exception.code, "SHARD_COMPUTE_INVALID")
        self.assertEqual(context.exception.shard_id, payload["shards"][0]["shard_id"])

        payload = generated_project()
        payload["shards"][0]["output_shape"] = [1, -4]
        with self.assertRaises(BusinessError) as context:
            parse_project(payload)
        self.assertEqual(context.exception.code, "SHARD_TENSOR_SHAPE_INVALID")
        self.assertEqual(context.exception.shard_id, payload["shards"][0]["shard_id"])

    def test_missing_predecessor_is_rejected(self):
        payload = generated_project()
        target = payload["shards"][1]
        target["predecessors"] = ["missing-predecessor"]
        with self.assertRaises(BusinessError) as context:
            build_graph(parse_project(payload))
        self.assertEqual(context.exception.code, "GRAPH_PREDECESSOR_MISSING")
        self.assertEqual(context.exception.shard_id, target["shard_id"])


class PlacementTests(unittest.TestCase):
    def test_sample_placement_respects_all_hard_constraints(self):
        graph, ledger = sample_graph()
        result = place_shards(graph, ledger)
        self.assertFalse(result.fallback_used)
        for shard_id, device_id in result.placement.items():
            shard = graph.project.shards_by_id[shard_id]
            device = ledger.devices_by_id[device_id]
            self.assertTrue(device.active)
            self.assertIn(device.device_type, shard.compatible_device_types)
        for device_id, usage in result.device_usage.items():
            device = ledger.devices_by_id[device_id]
            self.assertLessEqual(usage["memory_used_bytes"], device.memory_bytes)
            if device.compute_capacity is not None:
                self.assertLessEqual(
                    usage["weighted_compute_load"],
                    device.compute_capacity + 1e-9,
                )
        self.assertEqual(set(result.placement), set(graph.project.shards_by_id))
        self.assertEqual(len(result.shard_rationales), 14)

    def test_compute_ascending_fallback_is_used(self):
        graph, ledger = custom_graph(
            [("a", 3, 1), ("b", 3, 1), ("c", 8, 1)],
            (10, 10),
        )
        result = place_shards(graph, ledger)
        self.assertTrue(result.fallback_used)
        self.assertIn("compute_ascending", result.method)
        self.assertEqual(result.fallback_order, ["a", "b", "c"])
        self.assertEqual(
            sorted(result.placement.values()),
            ["dev-0", "dev-0", "dev-1"],
        )
        for rationale in result.shard_rationales.values():
            self.assertIsNotNone(rationale["fallback_index"])

    def test_infeasible_placement_has_business_code(self):
        graph, ledger = custom_graph([("huge", 20, 1)], (10,))
        with self.assertRaises(BusinessError) as context:
            place_shards(graph, ledger)
        self.assertEqual(context.exception.code, "PLACEMENT_INFEASIBLE")
        self.assertEqual(context.exception.shard_id, "huge")
        self.assertEqual(context.exception.exit_code, 3)


class TransferTests(unittest.TestCase):
    def test_each_edge_and_request_cost(self):
        graph, ledger = sample_graph()
        result = place_shards(graph, ledger)
        transfer = compute_transfers(
            graph, ledger, result.placement, placement_result=result
        )
        self.assertEqual(len(transfer["edges"]), len(graph.edges))
        by_id = {edge["edge_id"]: edge for edge in transfer["edges"]}
        for edge in graph.edges:
            record = by_id[edge.edge_id]
            if record["cross_device"]:
                self.assertEqual(record["transferred_bytes"], edge.tensor_bytes)
                self.assertGreater(record["bandwidth_bytes_per_second"], 0)
            else:
                self.assertEqual(record["transferred_bytes"], 0)
                self.assertEqual(record["transfer_time_ms"], 0)
        for request_cost in transfer["request_costs"]:
            expected_bytes = sum(
                record["transferred_bytes"]
                for record in transfer["edges"]
                if record["request_id"] == request_cost["request_id"]
            )
            self.assertEqual(request_cost["transfer_bytes"], expected_bytes)
            self.assertEqual(
                request_cost["deadline_satisfied"],
                request_cost["transfer_time_ms"] <= request_cost["deadline_ms"],
            )
        bottleneck = transfer["bottlenecks"]["bottleneck_device"]
        max_device_bytes = max(
            item["incident_bytes"]
            for item in transfer["bottlenecks"]["device_traffic"].values()
        )
        self.assertEqual(bottleneck["incident_bytes"], max_device_bytes)
        self.assertIn("bottleneck_rack", transfer["bottlenecks"])


class ReplanTests(unittest.TestCase):
    def test_same_timestamp_failure_precedes_expansion_and_replay_is_stable(self):
        graph, ledger = sample_graph()
        events = generated_events()
        first = incremental_replan(graph, ledger, events)
        second = incremental_replan(graph, ledger, events)
        ordered = first["event_order"]
        self.assertEqual(ordered[0]["type"], "failure")
        self.assertEqual(ordered[1]["type"], "expansion")
        self.assertEqual(ordered[0]["at_ms"], ordered[1]["at_ms"])
        self.assertEqual(first["final_placement"], second["final_placement"])
        self.assertEqual(first["steps"], second["steps"])
        self.assertTrue(first["full_comparison"]["identical"])
        self.assertIsNone(first["full_comparison"]["first_mismatch"])

    def test_unaffected_placements_are_frozen(self):
        graph, ledger = sample_graph()
        initial = place_shards(graph, ledger)
        result = incremental_replan(
            graph,
            ledger,
            generated_events(),
            initial_result=initial,
        )
        initially_on_failed_gpu = {
            shard_id
            for shard_id, device_id in initial.placement.items()
            if device_id == "gpu-b1"
        }
        for step in result["steps"]:
            for shard_id in step["unaffected_shards"]:
                self.assertNotIn(shard_id, step["moved_shards"])
                if shard_id in initial.placement:
                    self.assertEqual(
                        step["placement_after"][shard_id],
                        initial.placement[shard_id],
                    )
            self.assertIn("device_usage_snapshot", step)
        self.assertTrue(initially_on_failed_gpu.issubset(set(result["moved_shards"])))

    def test_only_affected_edges_are_recomputed(self):
        graph, ledger = sample_graph()
        result = incremental_replan(graph, ledger, generated_events())
        step = result["steps"][0]
        incremental = step["incremental_transfer"]
        self.assertGreater(incremental["recomputed_edge_count"], 0)
        self.assertGreater(incremental["reused_edge_count"], 0)
        self.assertEqual(
            set(incremental["recomputed_edge_ids"]),
            set(step["affected_edges"]),
        )
        self.assertTrue(
            set(incremental["recomputed_edge_ids"]).isdisjoint(
                incremental["reused_edge_ids"]
            )
        )

    def test_first_mismatch_reports_incident_edges_and_values(self):
        graph, ledger = sample_graph()
        placement = place_shards(graph, ledger)
        reference = reference_verify(
            graph,
            ledger,
            placement.placement,
            reported_transfer=None,
        )
        alternative = reference["reference_placement"]
        self.assertIsNotNone(alternative)
        records = edge_records(graph, ledger, alternative)
        cache = {record["edge_id"]: record for record in records}
        comparison = compare_incremental_full(
            graph,
            ledger,
            alternative,
            cache,
        )
        if not comparison["placement_identical"]:
            first = comparison["first_mismatch"]
            self.assertIsNotNone(first)
            self.assertIn("incremental_device", first)
            self.assertIn("full_device", first)
            self.assertGreaterEqual(len(first["incremental_dependency_edges"]), 1)
            for edge in first["incremental_dependency_edges"]:
                self.assertIn("incremental", edge)
                self.assertIn("full", edge)


class ReferenceTests(unittest.TestCase):
    def test_reference_verifier_checks_every_shard_and_edge(self):
        graph, ledger = sample_graph()
        result = place_shards(graph, ledger)
        transfer = compute_transfers(
            graph, ledger, result.placement, placement_result=result
        )
        report = reference_verify(
            graph,
            ledger,
            result.placement,
            reported_transfer=transfer,
        )
        self.assertTrue(report["main_placement_valid"])
        self.assertEqual(len(report["shard_checks"]), len(graph.project.shards))
        self.assertEqual(
            report["traversal_order"],
            list(reversed(graph.topological_order)),
        )
        for shard in report["shard_checks"]:
            self.assertTrue(shard["main_feasible"])
            self.assertTrue(shard["checks"])
            for edge in shard["edge_checks"]:
                self.assertTrue(edge["matches_reported_transfer"])
                self.assertEqual(
                    edge["transferred_bytes"],
                    edge["tensor_bytes"] if edge["cross_device"] else 0,
                )
        summary = report["optimization_summary"]
        self.assertIn("before_total_transferred_bytes", summary)
        self.assertIn("after_total_transferred_bytes", summary)
        self.assertIn("saved_bytes", summary)

    def test_reference_reports_memory_overflow_as_infeasible(self):
        graph, ledger = sample_graph()
        result = place_shards(graph, ledger)
        devices = []
        for device in ledger.devices:
            if device.device_id == "gpu-b1":
                from dataclasses import replace

                devices.append(replace(device, memory_bytes=3 * 1024**3))
            else:
                devices.append(device)
        from govcloud_kernel.models import DeviceLedger

        constrained = DeviceLedger(racks=ledger.racks, devices=tuple(devices))
        report = reference_verify(
            graph,
            constrained,
            result.placement,
            reported_transfer=None,
        )
        self.assertFalse(report["main_placement_valid"])
        self.assertTrue(
            any(not shard["main_feasible"] for shard in report["shard_checks"])
        )


class CliTests(unittest.TestCase):
    def _run(self, *args):
        process = subprocess.run(
            [sys.executable, "-m", "govcloud_kernel", *args],
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        return process, json.loads(process.stdout)

    def test_all_six_subcommands_emit_json_with_rationale(self):
        commands = [
            ["parse"],
            ["place"],
            ["transfer"],
            ["replan"],
            ["compare"],
            ["verify"],
        ]
        for command in commands:
            process, payload = self._run(*command)
            self.assertEqual(process.returncode, 0, payload)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["command"], command[0])
            self.assertIn("rationale_summary", payload["data"])
            if command[0] == "replan":
                self.assertTrue(payload["data"]["full_comparison"]["identical"])
            if command[0] == "compare":
                self.assertTrue(payload["data"]["identical"])

    def test_invalid_input_exits_nonzero_with_business_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = generated_project()
            project["shards"][0]["param_bytes"] = -1
            invalid_path = Path(temporary) / "invalid.json"
            invalid_path.write_text(json.dumps(project), encoding="utf-8")
            process, payload = self._run("parse", "--project", str(invalid_path))
        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["exit_code"], process.returncode)
        self.assertEqual(payload["error"]["code"], "SHARD_PARAM_BYTES_INVALID")
        self.assertEqual(
            payload["error"]["shard_id"], generated_project()["shards"][0]["shard_id"]
        )

    def test_argument_errors_are_structured_json(self):
        process, payload = self._run("place", "--not-a-real-option")
        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["business_code"], "CLI_ARGUMENT_INVALID")

    def test_run_all_acceptance(self):
        process, payload = self._run("run-all", "--compact")
        self.assertEqual(process.returncode, 0, payload)
        self.assertTrue(payload["data"]["acceptance"]["all_checks_passed"])
        self.assertTrue(
            all(payload["data"]["acceptance"]["checks"].values())
        )

    def test_generate_is_reproducible(self):
        with tempfile.TemporaryDirectory() as first_dir:
            with tempfile.TemporaryDirectory() as second_dir:
                process1, payload1 = self._run(
                    "generate", "--out-dir", first_dir, "--compact"
                )
                process2, payload2 = self._run(
                    "generate", "--out-dir", second_dir, "--compact"
                )
                self.assertEqual(process1.returncode, 0)
                self.assertEqual(process2.returncode, 0)
                for name in ("project", "devices", "events"):
                    first = (Path(first_dir) / f"{name}.json").read_bytes()
                    second = (Path(second_dir) / f"{name}.json").read_bytes()
                    self.assertEqual(first, second)
                first_expected = Path(first_dir) / "expected" / "run-all.json"
                second_expected = Path(second_dir) / "expected" / "run-all.json"
                self.assertEqual(
                    first_expected.read_bytes(),
                    second_expected.read_bytes(),
                )


if __name__ == "__main__":
    unittest.main()

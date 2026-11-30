from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from molagg.kernel import (
    aggregate_with_plan,
    aggregation_fingerprint,
    build_bucket_plan,
    full_precision_settings,
    naive_reference,
)
from molagg.report import build_report
from molagg.schema import load_catalog


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples" / "molecular_graphs.json"
INVALID = ROOT / "samples" / "invalid_molecular_graphs.json"


class AggregationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_catalog(SAMPLES)

    def graph(self, graph_id: str):
        return self.catalog.graph_by_id(graph_id)

    def run_full(self, graph):
        plan = build_bucket_plan(graph)
        result = aggregate_with_plan(
            graph,
            plan,
            precision=full_precision_settings(graph),
        )
        return plan, result

    def test_sample_catalog_is_valid_and_covers_required_cases(self) -> None:
        self.assertEqual(len(self.catalog.graphs), 10)
        self.assertTrue(all(graph.valid for graph in self.catalog.graphs))
        ids = {graph.graph_id for graph in self.catalog.graphs}
        self.assertTrue(
            {
                "single_atom",
                "chain_butane",
                "dense_ring",
                "isolated_salt",
                "duplicate_bond_merge",
                "self_loop_metal",
            }.issubset(ids)
        )

    def test_invalid_graphs_have_locatable_error_objects(self) -> None:
        catalog = load_catalog(INVALID)
        by_id = {graph.graph_id: graph for graph in catalog.graphs}
        expected = {
            "invalid_degree": "DEGREE_MISMATCH",
            "invalid_dangling_edge": "DANGLING_EDGE_ID",
            "invalid_neighbor": "NEIGHBOR_OUT_OF_RANGE",
            "invalid_duplicate": "DUPLICATE_EDGE",
            "invalid_endpoint": "EDGE_ENDPOINT_MISMATCH",
        }
        for graph_id, code in expected.items():
            graph = by_id[graph_id]
            self.assertFalse(graph.valid)
            matching = [error for error in graph.errors if error["code"] == code]
            self.assertTrue(matching, graph_id)
            self.assertEqual(matching[0]["molecule_id"], graph_id)
            self.assertIn("node_id", matching[0])
        self.assertEqual(by_id["invalid_dangling_edge"].errors[0]["edge_id"], "missing_edge")
        duplicate = next(
            error
            for error in by_id["invalid_duplicate"].errors
            if error["code"] == "DUPLICATE_EDGE"
        )
        self.assertEqual(duplicate["node_id"], "C0")
        self.assertEqual(duplicate["edge_ids"], ["e0", "e1"])

    def test_bucket_plan_is_variable_length_and_reports_spread(self) -> None:
        dense = self.graph("dense_ring")
        plan = build_bucket_plan(dense)
        self.assertEqual(plan.buckets["high"].stats["node_count"], 1)
        self.assertEqual(plan.buckets["medium"].stats["node_count"], 7)
        high = plan.buckets["high"]
        self.assertEqual(len(high.offsets), high.node_ids.__len__() + 1)
        self.assertEqual(high.offsets[-1], len(high.units))
        self.assertEqual(high.stats["neighborhood_items"], high.stats["allocated_flat_slots"])

        revision = self.graph("revision_demo_v2")
        revision_plan = build_bucket_plan(revision)
        self.assertIn("R5", revision_plan.buckets["high"].node_ids)

    def test_fused_kernel_matches_naive_reference_for_all_graphs(self) -> None:
        for graph in self.catalog.graphs:
            _, fused = self.run_full(graph)
            reference = naive_reference(graph)
            self.assertEqual(set(fused.nodes), set(reference))
            for node_id in graph.sorted_node_ids():
                np.testing.assert_array_equal(
                    fused.nodes[node_id].aggregate,
                    reference[node_id],
                    err_msg=f"{graph.graph_id}:{node_id}",
                )

    def test_empty_neighborhood_uses_declared_constant_and_marker(self) -> None:
        graph = self.graph("single_atom")
        _, result = self.run_full(graph)
        node = result.nodes["Na0"]
        self.assertTrue(node.empty_neighborhood)
        self.assertTrue(node.empty_contribution_applied)
        np.testing.assert_array_equal(node.aggregate, np.array([0.05, 0.05, 0.05]))

    def test_self_loop_has_separate_coefficient_and_marker(self) -> None:
        graph = self.graph("self_loop_metal")
        _, result = self.run_full(graph)
        node = result.nodes["Fe0"]
        self.assertTrue(node.self_loop_present)
        self.assertEqual(node.self_loop_units, 1)
        expected_loop = (
            np.array([0.6, 0.2, -0.1]) * 0.8
            + np.array([0.7, -0.4, 0.2]) * 0.125
        ) * 0.5
        np.testing.assert_allclose(node.self_loop_contribution, expected_loop)
        expected_total = expected_loop + (
            np.array([0.3, -0.3, 0.5])
            + np.array([-0.2, 0.5, 0.3]) * 0.125
        )
        np.testing.assert_allclose(node.aggregate, expected_total)

    def test_duplicate_policies_are_distinct_and_do_not_merge_self_loops(self) -> None:
        merge_graph = self.graph("duplicate_bond_merge")
        dedupe_graph = self.graph("duplicate_bond_dedupe")
        _, merge_result = self.run_full(merge_graph)
        _, dedupe_result = self.run_full(dedupe_graph)
        merged = merge_result.nodes["C0"]
        deduped = dedupe_result.nodes["C0"]
        self.assertTrue(merged.duplicate_present)
        self.assertTrue(deduped.duplicate_present)
        self.assertEqual(merged.duplicate_edge_ids, ("e0", "e1"))
        self.assertFalse(np.array_equal(merged.aggregate, deduped.aggregate))
        _, loop_result = self.run_full(self.graph("self_loop_metal"))
        self.assertTrue(loop_result.nodes["Fe0"].self_loop_present)
        self.assertFalse(loop_result.nodes["Fe0"].duplicate_present)

    def test_repeated_exact_edge_id_is_not_double_counted_in_merge_mode(self) -> None:
        raw = json.loads(SAMPLES.read_text(encoding="utf-8"))
        graph_raw = next(graph for graph in raw["graphs"] if graph["id"] == "duplicate_bond_merge")
        graph_raw["nodes"][0]["adjacency"][1]["edge"] = "e0"
        graph_raw["nodes"][1]["adjacency"][1]["edge"] = "e0"
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "same_edge_id.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            catalog = load_catalog(path)
        graph = catalog.graph_by_id("duplicate_bond_merge")
        _, result = self.run_full(graph)
        c0 = result.nodes["C0"]
        expected = (
            np.array([0.4, 0.1, -0.3])
            + np.array([-0.6, 0.3, 0.8]) * 0.125
        )
        np.testing.assert_allclose(c0.aggregate, expected)
        self.assertEqual(c0.duplicate_edge_ids, ("e0",))

    def test_low_precision_bound_and_saturation_records(self) -> None:
        for graph in self.catalog.graphs:
            plan, full = self.run_full(graph)
            low = aggregate_with_plan(
                graph,
                plan,
                precision=graph.precision,
                low_precision=True,
            )
            for node_id, node in low.nodes.items():
                self.assertIn("theoretical_rounding_error_bound", node.quantization)
                if node.quantization["saturation_events"] == 0:
                    self.assertLessEqual(
                        node.quantization["max_abs_deviation_vs_full_precision"],
                        node.quantization["theoretical_rounding_error_bound"] + 1e-15,
                        f"{graph.graph_id}:{node_id}",
                    )
                    self.assertTrue(node.quantization["within_rounding_bound"])
            if graph.graph_id == "saturation_stress":
                stress = low.nodes["S0"]
                self.assertGreater(stress.quantization["saturation_events"], 0)
                self.assertFalse(stress.quantization["within_rounding_bound"])
        graph = self.graph("chain_butane")
        plan, _ = self.run_full(graph)
        uncompensated_precision = replace(graph.precision, compensated_sum=False)
        first = aggregate_with_plan(
            graph,
            plan,
            precision=uncompensated_precision,
            low_precision=True,
        )
        second = aggregate_with_plan(
            graph,
            plan,
            precision=uncompensated_precision,
            low_precision=True,
        )
        self.assertEqual(
            aggregation_fingerprint({node_id: node.aggregate for node_id, node in first.nodes.items()}),
            aggregation_fingerprint({node_id: node.aggregate for node_id, node in second.nodes.items()}),
        )
        self.assertTrue(
            all(
                node.quantization["within_rounding_bound"]
                for node in first.nodes.values()
            )
        )

    def test_repeated_runs_and_bucket_order_are_bitwise_identical(self) -> None:
        for graph in self.catalog.graphs:
            plan, full = self.run_full(graph)
            values = {node_id: node.aggregate for node_id, node in full.nodes.items()}
            fingerprint = aggregation_fingerprint(values)
            reversed_result = aggregate_with_plan(
                graph,
                plan,
                precision=graph.precision,
                low_precision=True,
                bucket_order=list(reversed(plan.bucket_order)),
            )
            repeated = aggregate_with_plan(
                graph,
                plan,
                precision=graph.precision,
                low_precision=True,
            )
            self.assertEqual(
                aggregation_fingerprint({node_id: node.aggregate for node_id, node in repeated.nodes.items()}),
                aggregation_fingerprint(
                    {node_id: node.aggregate for node_id, node in reversed_result.nodes.items()}
                ),
            )
            self.assertEqual(
                aggregation_fingerprint(
                    {
                        node_id: node.aggregate
                        for node_id, node in full.nodes.items()
                    }
                ),
                fingerprint,
            )

    def test_adjacency_and_graph_order_do_not_change_results(self) -> None:
        raw = json.loads(SAMPLES.read_text(encoding="utf-8"))
        raw["graphs"].reverse()
        for graph in raw["graphs"]:
            for node in graph["nodes"]:
                node["adjacency"].reverse()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "reordered.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            reordered = load_catalog(path)
        for graph in self.catalog.graphs:
            original = self.graph(graph.graph_id)
            _, original_result = self.run_full(original)
            _, reordered_result = self.run_full(reordered.graph_by_id(graph.graph_id))
            self.assertEqual(
                aggregation_fingerprint(
                    {node_id: node.aggregate for node_id, node in original_result.nodes.items()}
                ),
                aggregation_fingerprint(
                    {node_id: node.aggregate for node_id, node in reordered_result.nodes.items()}
                ),
            )

    def test_report_contains_all_acceptance_checks_and_stale_bucket_delta(self) -> None:
        report = build_report(SAMPLES, invalid_samples_path=INVALID)
        self.assertTrue(report["validation"]["all_sample_graphs_valid"])
        self.assertTrue(report["error_report"]["reference_comparison_passed"])
        self.assertTrue(report["error_report"]["determinism_passed"])
        self.assertTrue(
            report["error_report"]["low_precision"]["all_unsaturated_nodes_within_declared_bound"]
        )
        self.assertGreater(
            report["error_report"]["low_precision"]["total_saturation_events"],
            0,
        )
        self.assertTrue(
            report["validation_fixtures"]["summary"]["all_invalid_graphs_rejected"]
        )
        self.assertEqual(len(report["rebuild_accounting"]), 1)
        rebuild = report["rebuild_accounting"][0]
        self.assertTrue(rebuild["stale_plan_is_incorrect"])
        self.assertGreater(rebuild["stale_plan_deviation"]["inconsistent_node_count"], 0)
        self.assertGreater(rebuild["bucket_rebuild_ratio"], 0.0)
        self.assertFalse(report["run_accounting"]["materialized_message_matrix"])


if __name__ == "__main__":
    unittest.main()

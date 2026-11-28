from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kernel.aggregate import build_aggregate, verify_aggregate
from kernel.clustering import distance_terms
from kernel.generator import generate_sample, load_events
from kernel.models import Event, WindowSeed
from kernel.persistence import SQLiteStore
from kernel.pipeline import cluster_all_events
from kernel.propagation import MAX_GATEWAY_HOPS, verify_propagation
from kernel.runner import execute_run
from kernel.splitting import pair_incompatibilities, split_seed
from kernel.topology import load_topology
from kernel.validation import validate_input


class KernelFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir.name)
        clean_dir = cls.root / "clean"
        generate_sample(42, "clean", clean_dir)
        cls.clean_dir = clean_dir
        cls.events_path = clean_dir / "events.json"
        cls.topology_path = clean_dir / "topology.json"
        cls.events = load_events(cls.events_path)
        cls.topology = load_topology(cls.topology_path)
        cls.run_result = execute_run(
            cls.events_path,
            cls.topology_path,
            cls.root / "run",
            seed=42,
            variant="clean",
        )
        cls.result = cls.run_result["result"]
        cls.cluster_map = {
            cluster["cluster_id"]: cluster for cluster in cls.result["clusters"]
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()


class TestDeterminismAndCoverage(KernelFixture):
    def test_generator_is_byte_deterministic(self) -> None:
        second_dir = self.root / "clean-again"
        generate_sample(42, "clean", second_dir)
        for name in ("events.json", "topology.json", "manifest.json"):
            self.assertEqual(
                (self.clean_dir / name).read_bytes(),
                (second_dir / name).read_bytes(),
                name,
            )

    def test_mapping_covers_every_event_exactly_once(self) -> None:
        coverage = self.run_result["coverage"]
        self.assertTrue(coverage["complete"])
        self.assertEqual(coverage["event_count"], 43)
        self.assertEqual(coverage["mapping_count"], 43)
        self.assertEqual(coverage["trace_count"], 43)
        self.assertEqual(coverage["missing_event_ids"], [])
        self.assertEqual(coverage["extra_event_ids"], [])
        raw_ids = {event.event_id for event in self.events}
        mapped_ids = {
            event_id
            for cluster in self.result["clusters"]
            for event_id in cluster["member_event_ids"]
        }
        self.assertEqual(raw_ids, mapped_ids)
        self.assertEqual(len(mapped_ids), 43)
        self.assertEqual(
            self.result["meta"]["compression_ratio"],
            round(len(self.events) / len(self.result["clusters"]), 6),
        )

    def test_traceback_is_in_arrival_order(self) -> None:
        with SQLiteStore(self.root / "run" / "analysis.sqlite") as store:
            for cluster in self.result["clusters"]:
                trace = store.traceback(cluster["cluster_id"])
                self.assertEqual(
                    [item["event_id"] for item in trace],
                    sorted(
                        cluster["member_event_ids"],
                        key=lambda event_id: next(
                            event.arrival_seq
                            for event in self.events
                            if event.event_id == event_id
                        ),
                    ),
                )
                arrivals = [item["arrival_seq"] for item in trace]
                self.assertEqual(arrivals, sorted(arrivals))
                self.assertEqual(len(trace), cluster["member_count"])


class TestClusteringAndAggregates(KernelFixture):
    def test_no_cluster_contains_over_threshold_pair(self) -> None:
        threshold = self.topology.similarity_threshold
        for cluster in self.result["clusters"]:
            members = [Event.from_dict(item) for item in cluster["members"]]
            for left_index, left in enumerate(members):
                for right in members[left_index + 1 :]:
                    terms = distance_terms(left, right, self.topology)
                    self.assertLessEqual(
                        terms.total,
                        threshold + 1e-9,
                        f"{cluster['cluster_id']} {left.event_id}/{right.event_id}",
                    )

    def test_aggregates_use_real_event_times_and_are_recomputable(self) -> None:
        for cluster in self.result["clusters"]:
            members = [Event.from_dict(item) for item in cluster["members"]]
            aggregate = cluster["aggregate"]
            self.assertEqual(aggregate["start_time"], min(event.event_time for event in members))
            self.assertEqual(aggregate["end_time"], max(event.event_time for event in members))
            times = [item["event_time"] for item in aggregate["type_sequence"]]
            self.assertEqual(times, sorted(times))
            for event_type, peak in aggregate["peak_values"].items():
                expected = max(
                    event.value for event in members if event.event_type == event_type
                )
                self.assertEqual(peak["value"], round(expected, 6))
            self.assertEqual(
                verify_aggregate(aggregate, members, self.topology),
                [],
            )

    def test_timeline_lists_each_cluster_once(self) -> None:
        timeline_ids = [item["cluster_id"] for item in self.result["timeline"]]
        cluster_ids = [cluster["cluster_id"] for cluster in self.result["clusters"]]
        self.assertEqual(sorted(timeline_ids), sorted(cluster_ids))
        self.assertEqual(len(timeline_ids), len(set(timeline_ids)))
        self.assertEqual(
            [item["start_time"] for item in self.result["timeline"]],
            sorted(item["start_time"] for item in self.result["timeline"]),
        )
        for item in self.result["timeline"]:
            cluster = self.cluster_map[item["cluster_id"]]
            self.assertEqual(item["start_time"], cluster["aggregate"]["start_time"])
            self.assertEqual(item["end_time"], cluster["aggregate"]["end_time"])
            self.assertTrue(item["lanes"])
        self.assertEqual(
            sum(len(lane["clusters"]) for lane in self.result["timeline_index"]),
            sum(len(item["lanes"]) for item in self.result["timeline"]),
        )


class TestPropagation(KernelFixture):
    def test_edges_and_paths_follow_time_and_gateway_adjacency(self) -> None:
        ambiguous_clusters = 0
        for cluster in self.result["clusters"]:
            members = [Event.from_dict(item) for item in cluster["members"]]
            propagation = cluster["propagation"]
            self.assertEqual(verify_propagation(propagation, members, self.topology), [])
            for edge in propagation["edges"]:
                source = next(event for event in members if event.event_id == edge["source_event_id"])
                target = next(event for event in members if event.event_id == edge["target_event_id"])
                self.assertGreaterEqual(target.event_time, source.event_time)
                hops = self.topology.gateway_distance(source.node_id, target.node_id)
                self.assertIsNotNone(hops)
                self.assertLessEqual(hops, MAX_GATEWAY_HOPS)
            for path in propagation["paths"]:
                times = [
                    next(event for event in members if event.event_id == event_id).event_time
                    for event_id in path["event_ids"]
                ]
                self.assertEqual(times, sorted(times))
            candidates = propagation["source_candidates"]
            if candidates:
                self.assertEqual([item["rank"] for item in candidates], list(range(1, len(candidates) + 1)))
                self.assertEqual(
                    [item["score"] for item in candidates],
                    sorted((item["score"] for item in candidates), reverse=True),
                )
                self.assertTrue(all(item["basis"] for item in candidates))
            if propagation["ambiguous_source"]:
                ambiguous_clusters += 1
                self.assertGreaterEqual(len(candidates), 2)
                self.assertIn("do not force a unique source", propagation["ambiguity_reason"])
        self.assertGreaterEqual(ambiguous_clusters, 1)

    def test_timeline_annotates_operational_nodes(self) -> None:
        marker_kinds = {
            marker["kind"]
            for item in self.result["timeline"]
            for marker in item["markers"]
        }
        self.assertIn("shutdown", marker_kinds)
        self.assertIn("data_retransmission", marker_kinds)
        self.assertIn("calibration_action", marker_kinds)
        self.assertIn("recovery_confirmation", marker_kinds)
        shutdown_cluster = next(
            cluster
            for cluster in self.result["clusters"]
            if cluster["aggregate"]["type_counts"].get("shutdown") == 1
        )
        self.assertIn(
            "shutdown",
            [marker["kind"] for marker in shutdown_cluster["aggregate"]["markers"]],
        )


class TestLateRecomputation(KernelFixture):
    def test_late_events_recompute_only_their_window_and_match_batch(self) -> None:
        self.assertTrue(self.result["incremental_consistency"]["checked"])
        self.assertTrue(self.result["incremental_consistency"]["matches_batch"])
        self.assertEqual(len(self.result["late_records"]), 4)
        for record in self.result["late_records"]:
            self.assertTrue(record["unaffected_clusters_unchanged"])
            self.assertIn(record["event_id"], record["diff"]["affected_event_ids"])
            self.assertTrue(
                all(item["unchanged"] for item in record["unaffected_windows"])
            )
            self.assertEqual(
                record["window_index"],
                next(
                    event.event_time // 60
                    for event in self.events
                    if event.event_id == record["event_id"]
                ),
            )

    def test_unaffected_windows_have_identical_cluster_fields(self) -> None:
        early_events = [event for event in self.events if event.arrival_seq < 90]
        _, early_windows = cluster_all_events(early_events, self.topology)
        final_windows = {
            window: [
                cluster
                for cluster in self.run_result["result"]["clusters"]
                if cluster["window_index"] == window
            ]
            for window in (2, 3, 4)
        }
        for window in (2, 3, 4):
            expected = [cluster.to_dict() for cluster in early_windows[window]]
            self.assertEqual(final_windows[window], expected, f"window {window}")

class TestSplitAudit(KernelFixture):
    def test_baseline_isolated_event_is_split_with_basis(self) -> None:
        self.assertEqual(len(self.result["splits"]), 1)
        record = self.result["splits"][0]
        self.assertEqual(record["member_event_ids"], ["EV-0005"])
        self.assertTrue(record["isolated"])
        criteria = {item["criterion"] for item in record["basis"]}
        self.assertIn("type_value_conflict", criteria)
        for item in record["basis"]:
            if item["criterion"] == "type_value_conflict":
                self.assertGreater(item["value_relative_difference"], item["threshold"])
        owner = next(
            cluster
            for cluster in self.result["clusters"]
            if "EV-0005" in cluster["member_event_ids"]
        )
        self.assertEqual(owner["cluster_id"], record["cluster_id"])
        self.assertEqual(owner["member_count"], 1)
        for cluster in self.result["clusters"]:
            if cluster["cluster_id"] == owner["cluster_id"]:
                continue
            self.assertNotIn("EV-0005", cluster["member_event_ids"])

    def test_remaining_clusters_are_consistent_after_split(self) -> None:
        self.assertTrue(self.result["verification"]["aggregate_consistent"])
        self.assertTrue(self.result["verification"]["propagation_consistent"])
        for cluster in self.result["clusters"]:
            members = [Event.from_dict(item) for item in cluster["members"]]
            aggregate = build_aggregate(
                members,
                self.topology,
                cluster_id=cluster["cluster_id"],
                window_index=cluster["window_index"],
            )
            self.assertEqual(
                verify_aggregate(cluster["aggregate"], members, self.topology),
                [],
            )
            self.assertEqual(
                verify_propagation(cluster["propagation"], members, self.topology),
                [],
            )
            self.assertEqual(aggregate["member_count"], cluster["member_count"])

    def test_cross_lab_disconnected_pair_is_incompatible(self) -> None:
        left = next(event for event in self.events if event.node_id == "INS-A1-01")
        right = next(event for event in self.events if event.node_id == "INS-B1-01")
        findings = pair_incompatibilities(
            left, right, self.topology, self.topology.similarity_threshold
        )
        self.assertTrue(
            any(item["criterion"] == "cross_lab_disconnected_gateway" for item in findings)
        )
        self.assertFalse(self.topology.gateway_connected(left.node_id, right.node_id))

    def test_forced_cross_lab_mismerge_is_split_out(self) -> None:
        left = next(
            event
            for event in self.events
            if event.node_id == "INS-A1-01" and event.event_type == "reading_limit"
        )
        right = next(
            event
            for event in self.events
            if event.node_id == "INS-B1-01" and event.event_type == "reading_limit"
        )
        seed = WindowSeed(
            window_index=0,
            provisional_id="W0000-P-FORCED",
            members=tuple(sorted((left, right), key=lambda event: event.canonical_key)),
        )
        outcomes = split_seed(seed, self.topology, self.topology.similarity_threshold)
        self.assertEqual(len(outcomes), 2)
        split_outcome = next(outcome for outcome in outcomes if not outcome.is_main)
        self.assertEqual(
            [event.event_id for event in split_outcome.members],
            [right.event_id],
        )
        criteria = {
            item["criterion"]
            for record in split_outcome.split_records
            for item in record["basis"]
        }
        self.assertIn("cross_lab_disconnected_gateway", criteria)


class TestVariantsAndReport(KernelFixture):
    def test_type_conflict_variant_locates_events(self) -> None:
        variant_dir = self.root / "type_conflict"
        generate_sample(42, "type_conflict", variant_dir)
        events = load_events(variant_dir / "events.json")
        topology = load_topology(variant_dir / "topology.json")
        validation = validate_input(events, topology)
        self.assertFalse(validation["ok"])
        finding = next(
            item
            for item in validation["findings"]
            if item["code"] == "mutually_exclusive_event_types"
        )
        self.assertEqual(finding["node_id"], "INS-A1-01")
        self.assertEqual(
            sorted(finding["event_ids"]),
            ["EV-CONFLICT-01", "EV-CONFLICT-02"],
        )

    def test_topology_break_variant_locates_missing_edge(self) -> None:
        variant_dir = self.root / "topology_break"
        generate_sample(42, "topology_break", variant_dir)
        events = load_events(variant_dir / "events.json")
        topology = load_topology(variant_dir / "topology.json")
        validation = validate_input(events, topology)
        self.assertFalse(validation["ok"])
        finding = next(
            item for item in validation["findings"] if item["code"] == "group_gateway_edge_missing"
        )
        self.assertEqual(finding["edge"], "E-GRP-A2-GW-A2")
        self.assertEqual(finding["gateway_id"], "GW-A2")

    def test_trace_report_has_every_cluster_section(self) -> None:
        report = self.run_result["trace_report"]
        self.assertIn("成员覆盖", report)
        self.assertIn("扩散路径", report)
        self.assertIn("拆分记录", report)
        self.assertIn("归并映射: 全覆盖", report)
        for cluster in self.result["clusters"]:
            self.assertIn(f"[{cluster['cluster_id']}]", report)
        self.assertIn("unaffected_windows_unchanged=True", report)
        self.assertIn("EV-0005", report)


if __name__ == "__main__":
    unittest.main()

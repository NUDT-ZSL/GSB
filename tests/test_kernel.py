from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from attribution_kernel.acceptance import _single_burst_scenario
from attribution_kernel.cli import main as cli_main
from attribution_kernel.common import load_json, write_json
from attribution_kernel.engine import sort_request_events
from attribution_kernel.generator import generate_dataset
from attribution_kernel.pipeline import load_dataset, run_pipeline
from attribution_kernel.topology import parse_topology


class KernelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_topology_validation_records_each_rejection(self) -> None:
        topology = parse_topology(
            {
                "topology_version": "test-invalid",
                "nodes": [
                    {"id": "fp1", "role": "forward_proxy", "address": "10.0.0.1", "port": 8080},
                    {"id": "fp1", "role": "reverse_proxy", "address": "10.0.0.2", "port": 8443},
                    {"id": "bad-addr", "role": "reverse_proxy", "address": "bad", "port": 8443},
                    {"id": "bad-port", "role": "job_queue", "address": "10.0.0.3", "port": 0},
                    {"id": "rp1", "role": "reverse_proxy", "address": "10.0.0.2", "port": 8443},
                    {"id": "q1", "role": "job_queue", "address": "10.0.0.3", "port": 6379},
                ],
                "edges": [
                    {"id": "self", "source": "fp1", "target": "fp1", "direction": "uplink", "base_latency_ms": 1},
                    {"id": "missing", "source": "fp1", "target": "ghost", "direction": "uplink", "base_latency_ms": 1},
                    {"id": "ok", "source": "fp1", "target": "rp1", "direction": "uplink", "base_latency_ms": 1},
                ],
            }
        )
        codes = {item.reason_code for item in topology.rejections}
        self.assertIn("duplicate_node_id", codes)
        self.assertIn("invalid_address", codes)
        self.assertIn("invalid_port", codes)
        self.assertIn("self_loop", codes)
        self.assertIn("missing_target_node", codes)
        self.assertEqual(len(topology.nodes), 3)
        self.assertEqual(len(topology.edges), 1)

    def test_same_timestamp_events_are_ordered_by_sequence(self) -> None:
        events = [
            {"request_id": "R1", "seq": 2, "time_ms": 100, "event_type": "connection_closed"},
            {"request_id": "R1", "seq": 1, "time_ms": 100, "event_type": "connection_established"},
            {"request_id": "R1", "seq": 3, "time_ms": 90, "event_type": "connect_begin"},
        ]
        ordered = sort_request_events(events)
        self.assertEqual([event["seq"] for event in ordered], [3, 1, 2])

    def test_single_burst_truth_and_cli_query(self) -> None:
        data_dir = _single_burst_scenario(self.root)
        output_dir = self.root / "out"
        exit_code = cli_main(["run", "--data-dir", str(data_dir), "--output-dir", str(output_dir)])
        self.assertEqual(exit_code, 0)

        result = load_json(output_dir / "analysis_result.json")
        request = result["requests"][0]
        segments = {item["edge_id"]: item for item in request["segment_details"]}
        self.assertEqual(segments["e-fp-rp-up"]["latency_ms"], 210)
        self.assertEqual(segments["e-fp-rp-up"]["dropped_bytes"], 250)
        self.assertEqual(request["bidirectional_total_ms"], 360)
        attribution = request["attribution"]
        self.assertEqual(attribution["primary_edge_id"], "e-fp-rp-up")
        self.assertEqual(attribution["primary_direction"], "uplink")

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            query_code = cli_main(
                [
                    "query",
                    "--output-dir",
                    str(output_dir),
                    "--request-id",
                    "ACC-0001",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(query_code, 0)
        view = json.loads(buffer.getvalue())
        self.assertEqual(view["attribution"]["primary_edge_id"], "e-fp-rp-up")
        self.assertEqual(view["segment_details"][1]["dropped_bytes"], 250)

    def test_recovery_match_and_version_conflict_cli_artifact(self) -> None:
        data_dir = self.root / "data"
        output_dir = self.root / "out"
        generate_dataset(data_dir, seed=1234, request_count=8, teacher_count=2)
        self.assertEqual(cli_main(["run", "--data-dir", str(data_dir), "--output-dir", str(output_dir)]), 0)

        recovery_code = cli_main(["recover", "--data-dir", str(data_dir), "--output-dir", str(output_dir)])
        self.assertEqual(recovery_code, 0)
        comparison = load_json(output_dir / "recovery_comparison.json")["comparison"]
        self.assertTrue(comparison["matched"])
        self.assertEqual(comparison["difference_count"], 0)

        changed_data = self.root / "changed-data"
        shutil.copytree(data_dir, changed_data)
        topology_path = changed_data / "topology.json"
        topology = load_json(topology_path)
        topology["topology_version"] = "TOPOLOGY-VERSION-CHANGED"
        write_json(topology_path, topology)

        conflict_code = cli_main(
            ["recover", "--data-dir", str(changed_data), "--output-dir", str(output_dir)]
        )
        self.assertEqual(conflict_code, 2)
        conflict = load_json(output_dir / "version_conflict.json")
        self.assertEqual(conflict["status"], "version_conflict")
        self.assertTrue(
            any(item["reason_code"] == "topology_version_conflict" for item in conflict["details"]["conflicts"])
        )

    def test_unattributed_request_is_explicit(self) -> None:
        data_dir = self.root / "healthy-data"
        output_dir = self.root / "healthy-out"
        generate_dataset(data_dir, seed=4321, request_count=4, teacher_count=2)
        context = run_pipeline(data_dir, output_dir)
        unattributed = [
            request
            for request in context["result"]["requests"]
            if request["attribution"]["attribution_status"] == "unattributed"
        ]
        self.assertTrue(unattributed)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli_main(
                [
                    "query",
                    "--output-dir",
                    str(output_dir),
                    "--request-id",
                    unattributed[0]["request_id"],
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn("未归因", buffer.getvalue())

    def test_dataset_loader_accepts_standard_files(self) -> None:
        data_dir = self.root / "load-data"
        generate_dataset(data_dir, seed=55, request_count=2, teacher_count=1)
        data = load_dataset(data_dir)
        self.assertEqual(len(data["requests"]), 2)
        self.assertGreater(len(data["events"]), 0)
        self.assertGreater(len(data["health_samples"]), 0)


if __name__ == "__main__":
    unittest.main()

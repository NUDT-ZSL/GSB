from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


class TileRingEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from tile_ring import run_simulation

        cls.temp = tempfile.TemporaryDirectory(prefix="tile-ring-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.output = Path(cls.temp.name) / "output"
        cls.manifest = run_simulation(
            DATA / "nodes.json",
            DATA / "requests.json",
            DATA / "events.json",
            cls.output,
        )

    def read_json(self, relative: str):
        with (self.output / relative).open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def read_jsonl(self, relative: str):
        with (self.output / relative).open("r", encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def test_successful_manifest_and_self_check(self) -> None:
        self.assertEqual(self.manifest["status"], "ok")
        self.assertEqual(self.manifest["counts"]["requests"], 1800)
        self.assertEqual(self.manifest["counts"]["ring_states"], 7)
        self.assertEqual(self.read_json("self_check.json")["status"], "ok")

    def test_every_weighted_ring_has_expected_vnode_count(self) -> None:
        expected = {
            "ring_initial.json": 1472,
            "ring_event_001.json": 1664,
            "ring_event_002.json": 1600,
            "ring_event_003.json": 1856,
            "ring_event_004.json": 1984,
            "ring_event_005.json": 1920,
            "ring_event_006.json": 2048,
        }
        for filename, vnode_count in expected.items():
            ring = self.read_json(filename)
            self.assertEqual(ring["total_virtual_nodes"], vnode_count)
            self.assertEqual(len(ring["virtual_nodes"]), vnode_count)
            self.assertEqual(
                len({item["digest"] for item in ring["virtual_nodes"]}),
                vnode_count,
            )
            for node in ring["nodes"]:
                count = sum(
                    item["node_id"] == node["node_id"]
                    for item in ring["virtual_nodes"]
                )
                self.assertEqual(count, node["weight"] * ring["virtual_nodes_per_weight"])

    def test_incremental_checks_cover_full_rebuild_and_match(self) -> None:
        summary = self.read_json("run_summary.json")
        self.assertEqual(len(summary["incremental_checks"]), 3)
        for item in summary["incremental_checks"]:
            self.assertTrue(item["all_fields_equal"])
            check = self.read_json(item["check_file"])
            self.assertTrue(check["full_rebuild_comparison"]["all_fields_equal"])
            self.assertEqual(check["full_rebuild_comparison"]["mismatch_count"], 0)
            self.assertLess(
                check["covered_request_count"],
                check["total_request_count"],
            )
            incremental = self.read_jsonl(check["incremental_assignment_file"])
            full = self.read_jsonl(check["full_rebuild_assignment_file"])
            self.assertEqual(incremental, full)

    def test_deleted_node_requests_are_all_accounted_for(self) -> None:
        remap_summary = self.read_json("remap_summary.json")
        deletion = next(
            item for item in remap_summary["by_event"] if item["op"] == "remove_node"
        )
        self.assertTrue(deletion["deleted_node_accounting_ok"])
        self.assertEqual(
            deletion["deleted_node_transferred_count"],
            deletion["deleted_node_request_count_before_event"],
        )
        self.assertEqual(
            deletion["by_reason"].get("source_node_deleted"),
            deletion["deleted_node_transferred_count"],
        )

    def test_query_returns_exact_batch_record_and_structured_miss(self) -> None:
        from query import query_combined

        initial = self.read_jsonl("assignments_initial.jsonl")
        request_key = initial[0]["request_key"]
        result = query_combined(self.output, request_key=request_key)
        self.assertEqual(result["status"], "ok")
        trajectory = result["request"]["trajectory"]
        self.assertEqual(len(trajectory), 7)
        for state_record, queried in zip(
            [
                self.read_jsonl("assignments_initial.jsonl")[0],
                *[
                    self.read_jsonl(f"assignments_event_{sequence:03d}.jsonl")[0]
                    for sequence in range(1, 7)
                ],
            ],
            trajectory,
        ):
            self.assertEqual(state_record, queried)

        missing = query_combined(self.output, request_key="99/0/0")
        self.assertEqual(missing["status"], "not_found")
        self.assertEqual(missing["business_code"], "E_REQUEST_NOT_FOUND")
        self.assertEqual(missing["request"]["trajectory"], [])

    def test_independent_verifier_rebuilds_outputs(self) -> None:
        from verify import verify

        result = verify(
            DATA / "nodes.json",
            DATA / "requests.json",
            DATA / "events.json",
            self.output,
        )
        self.assertEqual(result["status"], "ok", result["errors"][:3])
        self.assertEqual(result["checks"]["incremental_events_checked"], 3)

    def test_repeated_run_is_byte_identical(self) -> None:
        from tile_ring import run_simulation

        second_output = Path(self.temp.name) / "output-second"
        run_simulation(
            DATA / "nodes.json",
            DATA / "requests.json",
            DATA / "events.json",
            second_output,
        )
        first_files = {
            path.relative_to(self.output).as_posix(): path.read_bytes()
            for path in self.output.rglob("*")
            if path.is_file()
        }
        second_files = {
            path.relative_to(second_output).as_posix(): path.read_bytes()
            for path in second_output.rglob("*")
            if path.is_file()
        }
        self.assertEqual(first_files, second_files)


class TileRingValidationTests(unittest.TestCase):
    def test_invalid_weight_stops_before_summaries(self) -> None:
        from tile_ring import run_simulation

        with tempfile.TemporaryDirectory(prefix="tile-ring-invalid-") as temp:
            temp_path = Path(temp)
            with (DATA / "nodes.json").open("r", encoding="utf-8") as handle:
                nodes = json.load(handle)
            nodes["nodes"][0]["weight"] = 0
            nodes_path = temp_path / "nodes.json"
            with nodes_path.open("w", encoding="utf-8") as handle:
                json.dump(nodes, handle)
            output = temp_path / "output"
            manifest = run_simulation(
                nodes_path,
                DATA / "requests.json",
                DATA / "events.json",
                output,
            )
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["business_code"], "E_WEIGHT_INVALID")
            self.assertTrue((output / "self_check.json").exists())
            self.assertFalse((output / "affinity_stats.json").exists())
            self.assertFalse((output / "ledger.json").exists())

    def test_duplicate_ring_digest_uses_ring_mismatch_code(self) -> None:
        from tile_ring import run_simulation

        with tempfile.TemporaryDirectory(prefix="tile-ring-collision-") as temp:
            output = Path(temp) / "output"
            with mock.patch("tile_ring._hash_digest", return_value="0" * 64):
                manifest = run_simulation(
                    DATA / "nodes.json",
                    DATA / "requests.json",
                    DATA / "events.json",
                    output,
                )
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["business_code"], "E_RING_MISMATCH")
            self_check = json.loads((output / "self_check.json").read_text(encoding="utf-8"))
            self.assertEqual(self_check["status"], "failed")
            self.assertTrue(self_check["errors"])
            self.assertFalse((output / "affinity_stats.json").exists())


if __name__ == "__main__":
    unittest.main()

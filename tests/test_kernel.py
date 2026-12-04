"""Unit and integration tests for the GSB kernel (stdlib unittest only).

Run from the repository root:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from gsb_kernel import engine
from gsb_kernel.cli import main as cli_main
from gsb_kernel.hashcore import (
    HASH_SPACE,
    build_intervals,
    fnv1a64,
    hash_fields,
)
from gsb_kernel.ledger import Ledger
from gsb_kernel.loader import load_bundle
from gsb_kernel.migration import find_minimal_migration
from gsb_kernel.models import AppConfig, Member, Stream
from gsb_kernel.shaping import compute_shaping

REPO = Path(__file__).resolve().parent.parent
SAMPLES = REPO / "samples"
OVERLOAD = SAMPLES / "scenarios" / "overload"
FAULT_SCEN = SAMPLES / "scenarios" / "fault"


def make_stream(stream_id: str, priority: int = 2, bandwidth: float = 20.0) -> Stream:
    return Stream(
        stream_id=stream_id,
        src_ip=f"10.0.0.{(abs(hash(stream_id)) % 250) + 1}",
        src_port=20000 + (abs(hash(stream_id)) % 40000),
        dst_ip="172.16.0.1",
        dst_port=9000,
        protocol="UDP",
        priority=priority,
        bandwidth_mbps=bandwidth,
        frame_size_bytes=1200,
        burst_frames=4,
    )


class HashCoreTests(unittest.TestCase):
    def test_fnv64_offset_vector_and_determinism(self) -> None:
        self.assertEqual(fnv1a64(b""), 14695981039346656037)
        h1 = hash_fields(1, "TCP", "10.0.0.1", 1234, "172.16.0.1", 9000)
        h2 = hash_fields(1, "TCP", "10.0.0.1", 1234, "172.16.0.1", 9000)
        self.assertEqual(h1, h2)
        self.assertIsInstance(h1, int)
        self.assertTrue(0 <= h1 < HASH_SPACE)
        self.assertNotEqual(h1, hash_fields(1, "TCP", "10.0.0.1", 1234, "172.16.0.1", 9001))
        self.assertNotEqual(h1, hash_fields(2, "TCP", "10.0.0.1", 1234, "172.16.0.1", 9000))

    def test_weighted_intervals_partition_space(self) -> None:
        plan = build_intervals(["A", "B", "C"], [1, 1, 1])
        self.assertEqual(plan.ends[-1], HASH_SPACE)
        self.assertEqual(plan.starts[0], 0)
        total_width = sum(e - s for s, e in zip(plan.starts, plan.ends))
        self.assertEqual(total_width, HASH_SPACE)
        self.assertEqual(plan.owner(plan.ends[0]), "B")
        self.assertEqual(plan.owner(0), "A")
        self.assertEqual(plan.owner(HASH_SPACE - 1), "C")

    def test_weight_shapes_interval_share(self) -> None:
        plan = build_intervals(["heavy", "light"], [3, 1])
        heavy_width = plan.width("heavy")
        light_width = plan.width("light")
        self.assertGreater(heavy_width, 2 * light_width)
        self.assertAlmostEqual(heavy_width / light_width, 3.0, delta=0.05)


class LoaderValidationTests(unittest.TestCase):
    def test_invalid_entries_get_codes_and_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            streams = {"streams": [
                {"stream_id": "OK-1", "src_ip": "10.1.1.1", "src_port": 10001,
                 "dst_ip": "172.1.1.1", "dst_port": 9000, "protocol": "TCP",
                 "priority": "high", "bandwidth_mbps": 10,
                 "burst": {"frame_size_bytes": 1500, "burst_frames": 4}},
                {"stream_id": "BAD-PORT", "src_ip": "10.1.1.2",
                 "dst_ip": "172.1.1.2", "protocol": "UDP", "priority": 2,
                 "bandwidth_mbps": 10,
                 "burst": {"frame_size_bytes": 1500, "burst_frames": 4}},
                {"stream_id": "BAD-BW", "src_ip": "10.1.1.3", "src_port": 10003,
                 "dst_ip": "172.1.1.3", "dst_port": 9000, "protocol": "TCP",
                 "priority": 2, "bandwidth_mbps": -1,
                 "burst": {"frame_size_bytes": 1500, "burst_frames": 4}},
                {"stream_id": "BAD-PRIO", "src_ip": "10.1.1.4", "src_port": 10004,
                 "dst_ip": "172.1.1.4", "dst_port": 9000, "protocol": "TCP",
                 "priority": 7, "bandwidth_mbps": 10,
                 "burst": {"frame_size_bytes": 1500, "burst_frames": 4}},
            ]}
            members = {"members": [
                {"link_id": "OK-L", "capacity_mbps": 100, "current_utilization": 0.5,
                 "health": "healthy", "weight": 2},
                {"link_id": "BAD-CAP", "capacity_mbps": 0, "health": "healthy"},
                {"link_id": "BAD-HEALTH", "capacity_mbps": 100, "health": "weird"},
                {"link_id": "BAD-UTIL", "capacity_mbps": 100, "current_utilization": 2.0,
                 "health": "healthy"},
            ]}
            (root / "streams.json").write_text(json.dumps(streams), encoding="utf-8")
            (root / "members.json").write_text(json.dumps(members), encoding="utf-8")
            bundle = load_bundle(root / "streams.json", root / "members.json")
            self.assertEqual([s.stream_id for s in bundle.streams], ["OK-1"])
            self.assertEqual([m.link_id for m in bundle.members], ["OK-L"])
            codes = {(i.ref_id, i.code) for i in bundle.issues}
            self.assertIn(("BAD-PORT", "E_STREAM_FIVETUPLE_INCOMPLETE"), codes)
            self.assertIn(("BAD-BW", "E_STREAM_BANDWIDTH_INVALID"), codes)
            self.assertIn(("BAD-PRIO", "E_STREAM_PRIORITY_INVALID"), codes)
            self.assertIn(("BAD-CAP", "E_MEMBER_CAPACITY_INVALID"), codes)
            self.assertIn(("BAD-HEALTH", "E_MEMBER_HEALTH_INVALID"), codes)
            self.assertIn(("BAD-UTIL", "E_MEMBER_UTILIZATION_INVALID"), codes)
            self.assertEqual(bundle.streams[0].priority, 1)
            self.assertEqual(bundle.members[0].weight, 2.0)


class LedgerLoadTests(unittest.TestCase):
    def test_main_samples_load_into_ledger_with_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            bundle = load_bundle(
                SAMPLES / "streams.json", SAMPLES / "members.json",
                SAMPLES / "faults.json", SAMPLES / "config.json")
            result = engine.run_load(bundle, db, reset=True)
            self.assertEqual(result["counts"]["streams_loaded"], 26)
            self.assertEqual(result["counts"]["members_loaded"], 5)
            self.assertEqual(result["counts"]["validation_issues"], 6)
            with Ledger(db) as ledger:
                counts = ledger.table_counts()
                self.assertEqual(counts["ownership_ledger"], 26)
                self.assertEqual(counts["current_assignments"], 26)
                self.assertEqual(counts["validation_errors"], 6)
                stream_hist = ledger.history_for_stream("S-2026-003")
                stages = [e["stage"] for e in stream_hist["ownership_history"]]
                self.assertEqual(stages, ["initial"])
                member_hist = ledger.history_for_member("L-05")
                self.assertTrue(any(e["to_link_id"] == "L-05"
                                    for e in member_hist["ownership_history"]))


class MigrationTests(unittest.TestCase):
    def test_committed_overload_scenario_minimum_one_and_constraints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "over.db"
            bundle = load_bundle(
                OVERLOAD / "streams.json", OVERLOAD / "members.json",
                OVERLOAD / "faults.json", OVERLOAD / "config.json")
            engine.run_load(bundle, db, reset=True)
            result = engine.run_migrate(bundle, db)
            plan = result["plans"][0]
            self.assertEqual(plan["source_link_id"], "M-A")
            self.assertTrue(plan["feasible"])
            self.assertEqual(plan["min_stream_count"], 1)
            after = {m["link_id"]: m for m in result["member_metrics_after"]}
            self.assertLess(after["M-A"]["utilization"], 0.80)
            for lid, metric in after.items():
                if lid != "M-A":
                    self.assertLessEqual(metric["utilization"], 0.80 + 1e-9)
            with Ledger(db) as ledger:
                items = ledger.migration_items(plan["migration_id"])
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["from_link_id"], "M-A")
                self.assertIn(items[0]["to_link_id"], {"M-B", "M-C"})

    def test_solo_member_is_infeasible(self) -> None:
        streams = [make_stream(f"SO-{i:03d}", bandwidth=20.0) for i in range(6)]
        members = {"Solo": Member("Solo", 100.0, 1.0, "healthy", 1.0)}
        assignment = {s.stream_id: "Solo" for s in streams}
        plan = find_minimal_migration(
            "Solo", streams=streams, members=members, assignment=assignment,
            threshold=0.85, migration_id="solo")
        self.assertFalse(plan.feasible)
        self.assertEqual(plan.blocking["code"], "NO_ELIGIBLE_TARGET")

    def test_target_headroom_blocks_combination(self) -> None:
        streams = [make_stream(f"A-{i}", bandwidth=20.0) for i in range(5)]
        streams += [make_stream(f"B-{i}", bandwidth=20.0) for i in range(3)]
        streams += [make_stream("B-X", bandwidth=10.0)]
        members = {
            "A": Member("A", 100.0, 1.0, "healthy", 1.0),
            "B": Member("B", 100.0, 0.7, "healthy", 1.0),
        }
        assignment = {s.stream_id: ("A" if s.stream_id.startswith("A-") else "B")
                      for s in streams}
        plan = find_minimal_migration(
            "A", streams=streams, members=members, assignment=assignment,
            threshold=0.85, migration_id="headroom")
        self.assertFalse(plan.feasible)
        self.assertIn(plan.blocking["code"],
                      {"INSUFFICIENT_TARGET_THRESHOLD_HEADROOM", "NO_FEASIBLE_COMBINATION"})

    def test_dry_run_does_not_mutate_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "over.db"
            bundle = load_bundle(
                OVERLOAD / "streams.json", OVERLOAD / "members.json",
                OVERLOAD / "faults.json", OVERLOAD / "config.json")
            engine.run_load(bundle, db, reset=True)
            ledger_before = Ledger(db)
            before = ledger_before.current_assignment_map()
            ledger_before.close()
            result = engine.run_migrate(bundle, db, dry_run=True)
            ledger_after = Ledger(db)
            after = ledger_after.current_assignment_map()
            ledger_after.close()
            self.assertEqual(before, after)
            self.assertTrue(result["plans"][0]["feasible"])


class FaultTests(unittest.TestCase):
    def test_fault_remap_and_recovery_hold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "fault.db"
            bundle = load_bundle(
                FAULT_SCEN / "streams.json", FAULT_SCEN / "members.json",
                FAULT_SCEN / "faults.json", FAULT_SCEN / "config.json")
            engine.run_load(bundle, db, reset=True)
            fault_result = engine.run_fault(bundle, db, event_id="F-SYN-1")
            fault_event = fault_result["event_results"][0]
            self.assertEqual(fault_event["switch_count"], 3)
            self.assertEqual({f["from_link_id"] for f in fault_event["affected_flows"]},
                             {"F-B"})
            ledger = Ledger(db)
            owners_after_fault = ledger.current_assignment_map()
            ledger.close()

            recover_result = engine.run_fault(bundle, db, event_id="F-SYN-2")
            recover_event = recover_result["event_results"][0]
            self.assertEqual(recover_event["return_state"], "pending_return")
            self.assertFalse(recover_event["reverted"])

            ledger = Ledger(db)
            owners_after_recover = ledger.current_assignment_map()
            self.assertEqual(owners_after_fault, owners_after_recover)
            runtime = ledger.runtime_map()["F-B"]
            self.assertEqual(runtime["return_state"], "pending_return")
            switches = ledger.list_fault_switches()
            self.assertEqual(len(switches), 3)
            self.assertTrue(all(s["reason"] for s in switches))
            holds = ledger.conn.execute(
                "SELECT COUNT(*) c FROM ownership_ledger WHERE stage='recovery_hold'").fetchone()["c"]
            self.assertEqual(holds, 3)
            ledger.close()


class ShapingTests(unittest.TestCase):
    def test_high_priority_loss_cap_and_capacity_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "shape.db"
            bundle = load_bundle(
                SAMPLES / "streams.json", SAMPLES / "members.json",
                SAMPLES / "faults.json", SAMPLES / "config.json")
            engine.run_load(bundle, db, reset=True)
            assignment = Ledger(db).current_assignment_map()
            result = compute_shaping(
                bundle.streams, bundle.members, assignment,
                AppConfig(bundle.config.to_dict()))
            cap_high = float(bundle.config.shaping["loss_cap"]["1"])
            for row in result.rows:
                if row["priority"] == 1:
                    self.assertLessEqual(
                        row["drop_rate"], cap_high + 1e-12,
                        f"high-priority drop on {row['link_id']} exceeded cap")
            for total in result.totals:
                self.assertTrue(total["within_capacity"])
                self.assertLessEqual(
                    total["max_period_sent_bytes"],
                    total["cap_per_period_bytes"] + 1e-6)
                self.assertGreater(total["cap_per_period_bytes"], 0)


class CliTests(unittest.TestCase):
    def test_cli_load_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "cli.db"
            buf = io.StringIO()
            argv = [
                "load", "--reset", "--json", "--db", str(db),
                "--streams", str(OVERLOAD / "streams.json"),
                "--members", str(OVERLOAD / "members.json"),
                "--config", str(OVERLOAD / "config.json"),
                "--faults", str(SAMPLES / "faults.json"),
                "--report-dir", str(Path(tmp) / "reports"),
            ]
            with contextlib.redirect_stdout(buf):
                code = cli_main(argv)
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["action"], "load")
            self.assertEqual(payload["counts"]["streams_loaded"], 8)
            self.assertEqual(payload["counts"]["members_loaded"], 3)
            self.assertTrue((Path(tmp) / "reports" / "normalized_streams.json").exists())

    def test_cli_query_unknown_stream_returns_empty_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "q.db"
            bundle = load_bundle(
                OVERLOAD / "streams.json", OVERLOAD / "members.json",
                SAMPLES / "faults.json", OVERLOAD / "config.json")
            engine.run_load(bundle, db, reset=True)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli_main(["query", "--json", "--db", str(db),
                                 "--stream", "DOES-NOT-EXIST"])
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertIsNone(payload["current"])
            self.assertEqual(payload["ownership_history"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

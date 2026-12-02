"""核心模块单元测试（标准库 unittest）。

运行：在项目根目录执行  .venv/bin/python -m unittest discover -s tests -v
端到端验收见 tests/acceptance_check.py（56 项 CLI/产物级核对）。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from preview_replay.capacity import compute_capacity  # noqa: E402
from preview_replay.compare import compare_runs, comparable_view  # noqa: E402
from preview_replay.config import ConfigValidationError, load_config  # noqa: E402
from preview_replay.generator import generate_requests  # noqa: E402
from preview_replay.isolation import evaluate_isolation  # noqa: E402
from preview_replay.model import Request  # noqa: E402
from preview_replay.router import route_all_baseline, route_all_shadow, route_shadow_one  # noqa: E402
from preview_replay.simulator import run_replay  # noqa: E402

CONFIG_PATH = ROOT / "config" / "replay_config.json"
INJECTIONS_TEXT = (ROOT / "config" / "injections.json").read_text(encoding="utf-8")
ANCHORS = {
    "channel_east_design": "shadow-a",
    "channel_south_print": "shadow-b",
    "channel_north_pack": "shadow-c",
    "channel_west_label": "shadow-a",
    "channel_legacy_web": "shadow-b",
    "channel_chain_shared": "shadow-c",
}


class DeterminismAndRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loaded = load_config(CONFIG_PATH)
        cls.cfg = cls.loaded.config

    def test_seed_sequence_field_identical(self):
        first = generate_requests(self.cfg)
        second = generate_requests(self.cfg)
        self.assertEqual([r.to_dict() for r in first], [r.to_dict() for r in second])
        self.assertEqual(len(first), 228)
        for req in first:
            self.assertTrue(req.request_id and req.channel and req.body)
            self.assertIsInstance(req.arrival_ms, int)
            self.assertTrue(req.tenant_id)

    def test_channel_truth_anchor(self):
        for channel, instance in ANCHORS.items():
            assignment = route_shadow_one(
                Request("T-anchor", channel, "T-1001", 0, {}),
                self.cfg["routing_rules"], self.cfg["rejection"])
            self.assertEqual(assignment.target_instance, instance, channel)
            self.assertTrue(assignment.matched and assignment.rule_no is not None)

    def test_unknown_channel_rejected_not_defaulted(self):
        requests = generate_requests(self.cfg)
        assignments = route_all_shadow(requests, self.cfg)
        unknown = [r for r in requests if "unknown_channel" in r.tags]
        self.assertEqual(len(unknown), 6)
        for req in unknown:
            assignment = assignments[req.request_id]
            self.assertIsNone(assignment.target_instance)
            self.assertIsNone(assignment.rule_no)
            self.assertEqual(assignment.route_code, self.cfg["rejection"]["code"])
            self.assertIn("未命中", assignment.reason)

    def test_baseline_round_robin_accepts_all(self):
        requests = generate_requests(self.cfg)
        assignments = route_all_baseline(requests, self.cfg)
        targets = [assignments[r.request_id].target_instance for r in requests]
        self.assertTrue(all(t in {"base-prod-1", "base-prod-2"} for t in targets))
        self.assertEqual(targets[0], "base-prod-1")
        self.assertEqual(targets[1], "base-prod-2")


class ConfigValidationTests(unittest.TestCase):
    def _write_case(self, mutate, injections_text=INJECTIONS_TEXT):
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        mutate(cfg)
        tmp = tempfile.TemporaryDirectory()
        case_dir = Path(tmp.name)
        (case_dir / "replay_config.json").write_text(
            json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        (case_dir / "injections.json").write_text(injections_text, encoding="utf-8")
        self.addCleanup(tmp.cleanup)
        return case_dir / "replay_config.json"

    def test_rule_instance_not_in_list_rejected(self):
        path = self._write_case(lambda c: c["routing_rules"][0].__setitem__("instance", "ghost-x"))
        with self.assertRaises(ConfigValidationError) as ctx:
            load_config(path)
        self.assertTrue(any("routing_rules[0].instance" in i.path for i in ctx.exception.issues))
        self.assertTrue(any("ghost-x" in i.message for i in ctx.exception.issues))

    def test_injection_time_out_of_bounds_rejected(self):
        inj = json.loads(INJECTIONS_TEXT)
        inj["injections"][1]["start_ms"] = 119000
        inj["injections"][1]["duration_ms"] = 2000
        path = self._write_case(lambda c: None, json.dumps(inj, ensure_ascii=False))
        with self.assertRaises(ConfigValidationError) as ctx:
            load_config(path)
        self.assertTrue(any("start_ms+duration_ms" in i.path for i in ctx.exception.issues))

    def test_illegal_threshold_rejected(self):
        path = self._write_case(lambda c: c["circuit"]["open"].__setitem__("error_rate", 1.7))
        with self.assertRaises(ConfigValidationError) as ctx:
            load_config(path)
        self.assertTrue(any("circuit.open.error_rate" in i.path for i in ctx.exception.issues))

    def test_missing_whitelist_rejected(self):
        path = self._write_case(lambda c: c["isolation"].pop("whitelist"))
        with self.assertRaises(ConfigValidationError) as ctx:
            load_config(path)
        self.assertTrue(any("isolation.whitelist" in i.path for i in ctx.exception.issues))

    def test_missing_injection_file_rejected(self):
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            case_dir = Path(tmp)
            cfg["injections_file"] = "does_not_exist.json"
            path = case_dir / "replay_config.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            with self.assertRaises(ConfigValidationError):
                load_config(path)


class ReplayJudgementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loaded = load_config(CONFIG_PATH)
        cls.cfg = cls.loaded.config
        cls.requests = generate_requests(cls.cfg)
        cls.shadow_assign = route_all_shadow(cls.requests, cls.cfg)
        cls.base_assign = route_all_baseline(cls.requests, cls.cfg)
        cls.shadow = run_replay(cls.requests, cls.shadow_assign, cls.cfg,
                                cls.loaded.injections, "shadow")
        cls.baseline = run_replay(cls.requests, cls.base_assign, cls.cfg, [], "baseline")
        by_id = {r.request_id: r for r in cls.requests}
        cls.violations = evaluate_isolation(cls.shadow["writes"], cls.cfg["isolation"], by_id)
        cls.capacity = compute_capacity(cls.shadow["records"], cls.cfg)
        cls.diff = compare_runs(cls.shadow, cls.baseline, cls.cfg)

    def test_violation_samples(self):
        keys = sorted((v["request_id"], v["boundary_kind"]) for v in self.violations)
        self.assertEqual(keys, sorted([
            ("REQ-PROBE-PROD-01", "cross_tenant_visibility"),
            ("REQ-PROBE-PROD-01", "prod_storage_write"),
            ("REQ-PROBE-PROD-02", "cross_tenant_visibility"),
            ("REQ-PROBE-PROD-02", "prod_storage_write"),
            ("REQ-PROBE-CROSS-01", "cross_tenant_visibility"),
            ("REQ-PROBE-CROSS-02", "cross_tenant_visibility"),
        ]))
        for violation in self.violations:
            self.assertTrue(violation["evidence"] and violation["boundary_rule_id"]
                            and violation["produced_at_ms"] is not None)

    def test_bottleneck_anchor(self):
        bn = self.capacity["bottleneck"]
        self.assertEqual(bn["instance"], "shadow-b")
        self.assertEqual((bn["window_start_ms"], bn["window_end_ms"]), (30000, 40000))
        self.assertGreaterEqual(bn["rank_basis"]["queue_peak"], 6)
        self.assertGreaterEqual(bn["rank_basis"]["concurrency_peak"], 2)

    def test_recovery_uses_integer_logical_clock(self):
        recoveries = [t for t in self.shadow["traces"]
                      if t["type"] == "circuit_half_open"]
        self.assertGreaterEqual(len(recoveries), 2)
        for trace in recoveries:
            self.assertEqual(trace["recovery"]["elapsed_ms"], 12000)
            self.assertEqual(trace["recovery"]["clock"], "integer_logical_ms")

    def test_baseline_has_no_fault_effects(self):
        self.assertEqual(self.baseline["traces"], [])
        self.assertTrue(all(r["result"]["injection_id"] is None
                            for r in self.baseline["records"]))
        self.assertTrue(all(r["result"]["status"] == "ok"
                            for r in self.baseline["records"]))

    def test_diff_invariant(self):
        base_by_id = {r["request_id"]: r for r in self.baseline["records"]}
        fields = self.cfg["diff"]["compare_fields"]
        recomputed_diffs = set()
        for record in self.shadow["records"]:
            sv = comparable_view(record)
            bv = comparable_view(base_by_id[record["request_id"]])
            if any(sv[f] != bv[f] for f in fields):
                recomputed_diffs.add(record["request_id"])
        artifact_diffs = {d["request_id"] for d in self.diff["diffs"]}
        self.assertEqual(artifact_diffs, recomputed_diffs)
        self.assertEqual(self.diff["diff_count"] + self.diff["identical_count"], 228)
        self.assertIn("REQ-REG-0001", self.diff["identical_request_ids"])

    def test_query_ready_artifacts_consistent(self):
        routing_ids = {a.request_id for a in self.shadow_assign.values()}
        self.assertEqual(routing_ids, {r.request_id for r in self.requests})


if __name__ == "__main__":
    unittest.main(verbosity=2)

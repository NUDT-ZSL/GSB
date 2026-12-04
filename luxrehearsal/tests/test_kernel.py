"""手工推演单元测试：最小数据集上逐条核对公式、状态机三层原因、异常码与复现性。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from luxeval.cli import main as cli_main  # noqa: E402
from luxeval.engine import run_evaluation  # noqa: E402
from luxeval.jsonio import canonical_dumps, write_json  # noqa: E402
from luxeval.rules import classify_tolerance, risk_score, risk_level  # noqa: E402
from luxeval.validate import load_input_dir  # noqa: E402


def policy(**overrides):
    base = {
        "state_horizon_tick": 1000,
        "confirm_timeout_periods": 3,
        "stale_after_periods": 2,
        "risk": {"breach_ratio": 0.08, "amplitude_full_scale": 0.30,
                 "duration_full_ticks": 3600, "high_score": 70.0, "medium_score": 40.0},
        "approval": {"high_risk_block_count": 3, "high_risk_conditional_count": 1,
                     "hist_nonconfirm_high": 0.30, "hist_dev_high": 0.30,
                     "hist_elevated_nonconfirm": 0.15, "hist_elevated_dev": 0.20,
                     "rollback_intolerable_block": 1, "watch_score_min": 20.0},
        "rollback": {"confirm_timeout_ticks": 300, "horizon_tick": 2000,
                     "tolerance_ratio": 0.05, "step_alert_ratio": 0.08},
    }
    base.update(overrides)
    return base


def event(time, etype, **payload):
    return {"type": etype, "time": time, **payload}


def normalize_events(events):
    events = sorted(events, key=lambda e: e["time"])
    for i in range(1, len(events)):
        if events[i]["time"] <= events[i - 1]["time"]:
            events[i]["time"] = events[i - 1]["time"] + 1
    for i, ev in enumerate(events, start=1):
        ev["seq"] = i
    return events


def minimal_world(events=None, pol=None, targets=None, channels=None, terminals=None,
                  topology=None, history_records=None, rollback_steps=None):
    channels = channels or [
        {"channel_id": "C1", "name": "通道1", "zone": "Z1", "baseline_version": "v1", "active": True},
    ]
    terminals = terminals or [
        {"terminal_id": "T1", "name": "终端1", "zone": "Z1", "role": "lamp",
         "subscribed_channels": ["C1"], "report_period_ticks": 100},
    ]
    targets = targets if targets is not None else [
        {"kind": "channel", "channel_id": "C1", "from_version": "v1", "to_version": "v2",
         "level_ratio": 0.5},
    ]
    topology = topology or {
        "channel_dependencies": [],
        "terminal_links": [],
        "exhibit_dependencies": [
            {"exhibit_id": "E1", "terminal_id": "T1", "channel_id": "C1", "weight": 1.0},
        ],
    }
    rollback_steps = rollback_steps if rollback_steps is not None else [
        {"step_no": 1, "step_id": "RB1", "at_tick": 500, "depends_on": [],
         "title": "回滚 T1/C1",
         "bindings": [{"terminal_id": "T1", "channel_id": "C1",
                       "changed_version": "v2", "baseline_version": "v1", "restore_version": "v1"}]},
    ]
    history_records = history_records if history_records is not None else [
        {"record_id": "H1", "change_id": "CH1", "occurred_tick": 1, "zone": "Z1",
         "change_type": "dimming_reparam", "terminal_total": 1, "confirmed_count": 1,
         "nonconfirm_count": 0, "failed_count": 0, "affected_exhibit_count": 1,
         "deviated_exhibit_count": 0},
    ]
    return {
        "terminals": {"schema": "x", "terminals": terminals},
        "channels": {"schema": "x", "channels": channels},
        "subscriptions": {"schema": "x", "edges": [
            {"terminal_id": t["terminal_id"], "channel_id": c}
            for t in terminals for c in t["subscribed_channels"]]},
        "topology": {"schema": "x", **topology},
        "exhibits": {"schema": "x", "exhibits": [
            {"exhibit_id": "E1", "name": "展项1", "zone": "Z1",
             "baseline_lux": 100.0, "design_lux": 50.0}]},
        "events": {"schema": "x", "events": normalize_events(events or [])},
        "change": {"schema": "x", "change_id": "CHG-TEST", "title": "测试变更",
                   "change_type": "dimming_reparam", "seed": 1, "issued_at_tick": 100,
                   "targets": targets, "policy": pol or policy(),
                   "rollback_script": {"script_id": "RB-TEST", "steps": rollback_steps}},
        "history": {"schema": "x", "records": history_records},
        "baseline": {"schema": "x", "exhibits": [
            {"exhibit_id": "E1", "baseline_lux": 100.0, "baseline_samples": []}]},
    }


def write_world(world: dict, directory: str) -> str:
    names = {
        "terminals": "terminals.json", "channels": "channels.json",
        "subscriptions": "subscriptions.json", "topology": "topology.json",
        "exhibits": "exhibits.json", "events": "events.json", "change": "change.json",
        "history": "history.json", "baseline": "baseline_snapshot.json",
    }
    for key, filename in names.items():
        write_json(os.path.join(directory, filename), world[key])
    return directory


def evaluate_world(world: dict) -> dict:
    with tempfile.TemporaryDirectory(prefix="luxeval-test-") as tmp:
        write_world(world, tmp)
        data = load_input_dir(tmp)
        return run_evaluation(data, tmp)


class FormulaTests(unittest.TestCase):
    def test_risk_score_hand_computed(self):
        rp = policy()["risk"]
        parts = risk_score(0.15, 3600, rp)
        self.assertAlmostEqual(parts["amplitude_points"], 25.0, places=6)
        self.assertAlmostEqual(parts["duration_points"], 50.0, places=6)
        self.assertAlmostEqual(parts["risk_score"], 75.0, places=6)
        self.assertEqual(risk_level(75.0, rp), "high")

    def test_risk_low_and_boundary(self):
        rp = policy()["risk"]
        parts = risk_score(0.05, 600, rp)  # 8.333 + 8.333 = 16.667
        self.assertAlmostEqual(parts["risk_score"], 16.6667, places=3)
        self.assertEqual(risk_level(parts["risk_score"], rp), "low")
        self.assertEqual(risk_level(70.0, rp), "high")   # 边界含等号
        self.assertEqual(risk_level(39.99, rp), "low")
        self.assertEqual(risk_level(40.0, rp), "medium")

    def test_tolerance_boundary_strict(self):
        self.assertEqual(classify_tolerance(0.0499, 0.05), "within_tolerance")
        self.assertEqual(classify_tolerance(0.05, 0.05), "within_tolerance")
        self.assertEqual(classify_tolerance(0.0501, 0.05), "intolerable")


class TerminalStateMachineTests(unittest.TestCase):
    def _fresh_statuses(self, until=950, step=100, phase=120):
        return [event(t, "terminal_status", terminal_id="T1", status="online")
                for t in range(phase, until + 1, step)]

    def test_confirmed_in_time(self):
        events = self._fresh_statuses()
        events.append(event(200, "terminal_confirm", terminal_id="T1", channel_id="C1",
                            config_version="v2", result="applied", phase="forward"))
        report = evaluate_world(minimal_world(events=events))
        row = report["terminal_states"][0]
        self.assertEqual(row["state"], "confirmed")
        self.assertEqual(row["reason_code"], "CONFIRMED_APPLIED")
        self.assertEqual(row["decision_tick"], 200)

    def test_confirm_timeout_layer(self):
        events = self._fresh_statuses()
        report = evaluate_world(minimal_world(events=events))  # 无确认；deadline=400 < H=1000
        row = report["terminal_states"][0]
        self.assertEqual(row["state"], "propagation_failed")
        self.assertEqual(row["reason_code"], "FAIL_CONFIRM_TIMEOUT")
        self.assertEqual(row["decision_tick"], 400)

    def test_unconfirmed_still_within_window(self):
        pol = policy(state_horizon_tick=350)  # deadline=400，窗口未到
        events = self._fresh_statuses(until=340)
        report = evaluate_world(minimal_world(events=events, pol=pol))
        row = report["terminal_states"][0]
        self.assertEqual(row["state"], "unconfirmed")
        self.assertEqual(row["reason_code"], "PENDING_CONFIRM")
        self.assertEqual(row["decision_tick"], 350)

    def test_stale_after_confirmation(self):
        # 确认在 200；状态回报在 260 后停止；过期窗 2*100=200 → 660 判过期
        events = [event(120, "terminal_status", terminal_id="T1", status="online"),
                  event(260, "terminal_status", terminal_id="T1", status="online"),
                  event(200, "terminal_confirm", terminal_id="T1", channel_id="C1",
                        config_version="v2", result="applied", phase="forward")]
        report = evaluate_world(minimal_world(events=events))
        row = report["terminal_states"][0]
        self.assertEqual(row["state"], "stale")
        self.assertEqual(row["reason_code"], "STALE_REPORT_EXPIRED")
        self.assertEqual(row["decision_tick"], 460)  # last report 260 + 200

    def test_channel_missing_layer(self):
        channels = [{"channel_id": "C1", "name": "通道1", "zone": "Z1",
                     "baseline_version": "v1", "active": False, "retired_at_tick": 50}]
        report = evaluate_world(minimal_world(channels=channels))
        row = report["terminal_states"][0]
        self.assertEqual(row["state"], "propagation_failed")
        self.assertEqual(row["reason_code"], "FAIL_CHANNEL_MISSING")
        self.assertEqual(row["decision_tick"], 100)  # 下发时刻

    def test_upstream_unconfirmed_layer(self):
        # U1 中继 → T1；U1 超时未确认，T1 自身也无确认 → L2 优先于 L3
        terminals = [
            {"terminal_id": "U1", "name": "上游中继", "zone": "Z1", "role": "relay",
             "subscribed_channels": ["C1"], "report_period_ticks": 100},
            {"terminal_id": "T1", "name": "终端1", "zone": "Z1", "role": "lamp",
             "subscribed_channels": ["C1"], "report_period_ticks": 100},
        ]
        topology = {
            "channel_dependencies": [],
            "terminal_links": [{"from_terminal": "U1", "to_terminal": "T1", "relation": "relay"}],
            "exhibit_dependencies": [
                {"exhibit_id": "E1", "terminal_id": "T1", "channel_id": "C1", "weight": 1.0}],
        }
        world = minimal_world(terminals=terminals, topology=topology)
        report = evaluate_world(world)
        by_id = {t["terminal_id"]: t for t in report["terminal_states"]}
        self.assertEqual(by_id["U1"]["reason_code"], "FAIL_CONFIRM_TIMEOUT")
        self.assertEqual(by_id["T1"]["state"], "propagation_failed")
        self.assertEqual(by_id["T1"]["reason_code"], "FAIL_UPSTREAM_UNCONFIRMED")
        self.assertEqual(by_id["T1"]["decision_tick"], 400)


class RiskAttributionTests(unittest.TestCase):
    def test_risk_and_attribution_hand_computed(self):
        # 单绑定：新档比例 0.5（设计照度=基准*0.5=50），终端未生效仍为基准 →
        # 观测照度 100 → 相对设计偏差 +1.0；持续 12 个采样 ×100? 用 cadence 600 网格
        measurements = []
        for k in range(12):
            measurements.append(event(2000 + k * 600, "exhibit_measurement",
                                      exhibit_id="E1", lux=100.0, sample_index=k,
                                      cadence_ticks=600))
        world = minimal_world(events=measurements)
        report = evaluate_world(world)
        risk = report["risk"]["exhibits"][0]
        self.assertEqual(risk["risk_level"], "high")
        self.assertAlmostEqual(risk["max_abs_rel_deviation"], 1.0, places=5)
        self.assertEqual(risk["breach_sample_count"], 12)
        self.assertEqual(risk["breach_duration_ticks"], 7200)
        # 归因：weight=1, e=1（未确认）, r=0.5, design_factor=0.5 → (1-0.5)/0.5 = 1.0
        term = risk["attribution"][0]
        self.assertAlmostEqual(term["attributed_rel_deviation"], 1.0, places=5)
        self.assertAlmostEqual(risk["model_steady_rel_deviation"], 1.0, places=5)


class ValidationErrorCodeTests(unittest.TestCase):
    def _run_cli(self, world) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory(prefix="luxeval-err-") as tmp:
            in_dir = os.path.join(tmp, "in")
            os.makedirs(in_dir)
            write_world(world, in_dir)
            out = os.path.join(tmp, "report.json")
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                code = cli_main(["evaluate", "--input", in_dir, "--output", out, "--no-markdown"])
            try:
                payload = json.loads(buf.getvalue())
            except json.JSONDecodeError:
                payload = {}
            return code, payload

    def test_missing_input_dir_is_e_io(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = cli_main(["evaluate", "--input", "/nonexistent/luxeval-dir",
                             "--output", "/tmp/x.json", "--no-markdown"])
        self.assertEqual(code, 2)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["error"]["code"], "E_IO")

    def test_dangling_terminal_ref(self):
        world = minimal_world()
        world["topology"]["exhibit_dependencies"][0]["terminal_id"] = "GHOST"
        code, payload = self._run_cli(world)
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "E_REF_TERMINAL")

    def test_dangling_channel_ref_in_ledger(self):
        world = minimal_world()
        world["terminals"]["terminals"][0]["subscribed_channels"] = ["GHOST-CH"]
        world["subscriptions"]["edges"] = [
            {"terminal_id": "T1", "channel_id": "GHOST-CH"}]
        code, payload = self._run_cli(world)
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "E_REF_CHANNEL")

    def test_topology_cycle(self):
        channels = [
            {"channel_id": "C1", "name": "c1", "zone": "Z1", "baseline_version": "v1"},
            {"channel_id": "C2", "name": "c2", "zone": "Z1", "baseline_version": "v1"},
        ]
        terminals = [{"terminal_id": "T1", "name": "t1", "zone": "Z1", "role": "lamp",
                      "subscribed_channels": ["C1"], "report_period_ticks": 100}]
        topology = {
            "channel_dependencies": [
                {"from_channel": "C1", "to_channel": "C2"},
                {"from_channel": "C2", "to_channel": "C1"}],
            "terminal_links": [],
            "exhibit_dependencies": [
                {"exhibit_id": "E1", "terminal_id": "T1", "channel_id": "C1", "weight": 1.0}],
        }
        world = minimal_world(channels=channels, terminals=terminals, topology=topology)
        code, payload = self._run_cli(world)
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "E_CYCLE_TOPO")

    def test_non_monotonic_events(self):
        world = minimal_world(events=[
            event(500, "exhibit_measurement", exhibit_id="E1", lux=50.0),
            event(400, "exhibit_measurement", exhibit_id="E1", lux=50.0),
        ])
        # 直接构造未归一化的逆序事件文件
        with tempfile.TemporaryDirectory(prefix="luxeval-ord-") as tmp:
            in_dir = os.path.join(tmp, "in")
            os.makedirs(in_dir)
            write_world(world, in_dir)
            # write_world 会 normalize；这里直接覆写 events.json 为逆序
            write_json(os.path.join(in_dir, "events.json"),
                       {"schema": "x", "events": [
                           {"type": "exhibit_measurement", "time": 500, "exhibit_id": "E1", "lux": 50.0},
                           {"type": "exhibit_measurement", "time": 400, "exhibit_id": "E1", "lux": 50.0}]})
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                code = cli_main(["evaluate", "--input", in_dir,
                                 "--output", os.path.join(tmp, "r.json"), "--no-markdown"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(buf.getvalue())["error"]["code"], "E_EVENT_ORDER")

    def test_rollback_dependency_cycle(self):
        steps = [
            {"step_no": 1, "step_id": "RB1", "at_tick": 500, "depends_on": ["RB2"],
             "bindings": [{"terminal_id": "T1", "channel_id": "C1",
                           "restore_version": "v1"}]},
            {"step_no": 2, "step_id": "RB2", "at_tick": 520, "depends_on": ["RB1"],
             "bindings": [{"terminal_id": "T1", "channel_id": "C1",
                           "restore_version": "v1"}]},
        ]
        world = minimal_world(rollback_steps=steps)
        code, payload = self._run_cli(world)
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "E_ROLLBACK_CYCLE")


class ReproducibilityTests(unittest.TestCase):
    def test_same_input_same_bytes(self):
        events = [event(200, "terminal_confirm", terminal_id="T1", channel_id="C1",
                        config_version="v2", result="applied", phase="forward")]
        world = minimal_world(events=events)
        report1 = evaluate_world(world)
        report2 = evaluate_world(world)
        self.assertEqual(canonical_dumps(report1), canonical_dumps(report2))


if __name__ == "__main__":
    unittest.main(verbosity=2)

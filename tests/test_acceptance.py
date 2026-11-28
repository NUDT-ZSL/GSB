"""验收测试：参考直通模拟器核对 + 人工标注熔断时刻 + 续算一致性。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pdcguard import errors, generator, model, snapshot
from pdcguard.simulator import Simulator

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_chain(nodes):
    chain, topo, err = model.validate_chain({"chain_id": "t", "nodes": nodes})
    assert not err, err
    return chain, topo


def node_conf(nid, deps=(), rate=100, capacity=200, reserved=2, **over):
    conf = {
        "id": nid,
        "depends_on": list(deps),
        "rate_limit": {"rate": rate, "capacity": capacity, "reserved": reserved},
        "breaker": {
            "window": 3, "failure_threshold": 0.5, "timeout_threshold": 1.0,
            "half_open_probes": 2, "half_open_success": 2,
            "recover_threshold": 0.2, "stable_ticks": 3,
        },
        "degrade": {"gear_escalate_ticks": 100, "gears": [
            {"level": 1, "sample_ratio": 0.9, "limit_factor": 1.0}]},
    }
    for key, value in over.items():
        conf[key] = value
    return conf


def quiet_scenario(ticks=20, normal=(5, 5), events=None):
    return {
        "seed": 7, "ticks": ticks,
        "arrivals": {"gateway": [0, 0], "fee_control": [0, 0], "normal": list(normal)},
        "base_latency_ms": 20, "timeout_ms": 200, "base_failure": 0.0,
        "events": events or [],
    }


class TestValidation(unittest.TestCase):
    def test_error_list_sorted_with_codes(self):
        raw = {"chain_id": "bad", "nodes": [
            {"id": "b", "depends_on": ["c"]},
            {"id": "c", "depends_on": ["b"]},
            node_conf("a", rate=-1),
            node_conf("d", breaker={"window": 3, "failure_threshold": 1.5,
                                    "timeout_threshold": 0.5, "half_open_probes": 2,
                                    "half_open_success": 1, "recover_threshold": 0.2,
                                    "stable_ticks": 2}),
            node_conf("e", breaker={"window": 3, "failure_threshold": 0.5,
                                    "timeout_threshold": 0.5, "half_open_probes": 0,
                                    "half_open_success": 1, "recover_threshold": 0.2,
                                    "stable_ticks": 2}),
            node_conf("f", degrade={"gear_escalate_ticks": 2, "gears": [
                {"level": 1, "sample_ratio": 0.2, "limit_factor": 0.5},
                {"level": 2, "sample_ratio": 0.5, "limit_factor": 0.4}]}),
            node_conf("g", reserved=300),
            node_conf("h", deps=["zz"]),
        ]}
        chain, topo, err = model.validate_chain(raw)
        self.assertIsNone(chain)
        self.assertEqual(topo, [])
        keys = [(e["node"], e["code"]) for e in err]
        self.assertEqual(keys, sorted(keys))
        by_node = {}
        for e in err:
            by_node.setdefault(e["node"], set()).add(e["code"])
        self.assertIn(errors.E_CYCLE, by_node["b"])
        self.assertIn(errors.E_CYCLE, by_node["c"])
        self.assertIn(errors.E_NEGATIVE, by_node["a"])
        self.assertIn(errors.E_THRESHOLD, by_node["d"])
        self.assertIn(errors.E_PROBES, by_node["e"])
        self.assertIn(errors.E_GEAR, by_node["f"])
        self.assertIn(errors.E_RESERVED, by_node["g"])
        self.assertIn(errors.E_UNKNOWN_DEP, by_node["h"])

    def test_topo_order(self):
        chain, topo = make_chain([
            node_conf("store", deps=["parse"]),
            node_conf("master"),
            node_conf("parse", deps=["front"]),
            node_conf("front", deps=["master"]),
        ])
        self.assertEqual(topo, ["master", "front", "parse", "store"])
        self.assertEqual(chain["entries"], ["master"])
        self.assertEqual(chain["downstream"]["parse"], ["store"])


class TestReferenceAdmission(unittest.TestCase):
    """独立参考逐时刻直通模拟器：只实现令牌桶准入，与治理器逐时刻核对。"""

    def reference_run(self, chain, scenario):
        tokens = {nid: float(chain["nodes"][nid]["rate_limit"]["capacity"])
                  for nid in chain["topo"]}
        pending = {nid: [] for nid in chain["topo"]}
        out = {}
        for tick in range(scenario["ticks"]):
            arrivals = {nid: [] for nid in chain["topo"]}
            for nid in chain["entries"]:
                arrivals[nid].extend(generator.entry_arrivals(scenario, nid, tick))
            for nid in chain["topo"]:
                arrivals[nid].extend(pending[nid])
                pending[nid] = []
            for nid in chain["topo"]:
                rl = chain["nodes"][nid]["rate_limit"]
                tokens[nid] = min(float(rl["capacity"]), tokens[nid] + rl["rate"])
                queue = arrivals[nid]
                admitted, rejected = [], []
                ordered = [r for r in queue if r[1] != "normal"]
                ordered += [r for r in queue if r[1] == "normal"]
                for req_id, cls in ordered:
                    if cls == "normal":
                        ok = tokens[nid] - 1.0 >= rl["reserved"]
                    else:
                        ok = tokens[nid] >= 1.0
                    if ok:
                        tokens[nid] -= 1.0
                        admitted.append(req_id)
                    else:
                        rejected.append(req_id)
                load = len(admitted)
                for req_id in admitted:
                    cls = req_id.split(":")[2]
                    res = generator.request_outcome(scenario, chain, nid, tick, req_id, load)
                    if not res["failure"] and not res["timeout"]:
                        for d in chain["downstream"][nid]:
                            pending[d].append([req_id, cls])
                out[(tick, nid)] = (sorted(admitted), sorted(rejected),
                                    round(tokens[nid], 6))
        return out

    def test_admission_matches_reference(self):
        chain, topo = make_chain([
            node_conf("a", rate=6, capacity=8, reserved=2),
            node_conf("b", deps=["a"], rate=5, capacity=7, reserved=1),
            node_conf("c", deps=["b"], rate=9, capacity=12, reserved=3),
        ])
        scenario = quiet_scenario(ticks=25, normal=(8, 12))
        scenario["arrivals"]["gateway"] = [1, 2]
        scenario["arrivals"]["fee_control"] = [0, 1]
        sim = Simulator(chain, scenario)
        expected = self.reference_run(chain, scenario)
        for tick in range(scenario["ticks"]):
            for rec in sim.step(tick):
                exp_adm, exp_rej, exp_tokens = expected[(tick, rec["node"])]
                self.assertEqual(sorted(rec["admitted"]), exp_adm,
                                 "tick {} node {}".format(tick, rec["node"]))
                self.assertEqual(sorted(r["id"] for r in rec["rejected"]), exp_rej,
                                 "tick {} node {}".format(tick, rec["node"]))
                self.assertEqual(rec["tokens"], exp_tokens,
                                 "tick {} node {}".format(tick, rec["node"]))
                self.assertEqual(rec["breaker"], "CLOSED")


class TestBreakerAnnotated(unittest.TestCase):
    """人工标注期望熔断/恢复时刻：失败尖峰注入于时刻 10..12。"""

    def test_breaker_lifecycle(self):
        chain, _ = make_chain([
            node_conf("a"),
            node_conf("b", deps=["a"]),
        ])
        scenario = quiet_scenario(ticks=20, events=[
            {"type": "failure_spike", "node": "a", "start": 10, "end": 12, "failure": 1.0},
        ])
        sim = Simulator(chain, scenario)
        lifecycle = []
        for tick in range(20):
            for rec in sim.step(tick):
                if rec["node"] != "a":
                    continue
                for event in rec["events"]:
                    lifecycle.append((event["type"], tick))
        # 人工标注：窗口=3，时刻 11 窗口(9,10,11)失败率 10/15>0.5 熔断打开；
        # 打开即切入降级档位 1；
        # 尖峰止于 12，13/14/15 连续稳定且窗口失败率回落 <0.2，
        # 时刻 15 先解除限流再转半开，时刻 16 探测成功闭合。
        self.assertEqual(lifecycle, [
            ("breaker_open", 11),
            ("gear_switch", 11),
            ("limit_lifted", 15),
            ("half_open", 15),
            ("breaker_closed", 16),
        ])
        # 降级削减了下游 b 的负载
        self.assertGreater(sim.metrics["reduction"]["b"], 0)
        self.assertGreater(sim.metrics["nodes"]["a"]["degraded"], 0)

    def test_half_open_failure_restores_limit(self):
        chain, _ = make_chain([node_conf("a")])
        scenario = quiet_scenario(ticks=30, events=[
            {"type": "failure_spike", "node": "a", "start": 5, "end": 7, "failure": 1.0},
            {"type": "failure_spike", "node": "a", "start": 11, "end": 11, "failure": 1.0},
        ])
        sim = Simulator(chain, scenario)
        lifecycle = []
        for tick in range(30):
            for rec in sim.step(tick):
                for event in rec["events"]:
                    lifecycle.append((event["type"], tick, rec["gear"]))
        types = [item[0] for item in lifecycle]
        self.assertIn("half_open_failed", types)
        idx = types.index("half_open_failed")
        self.assertEqual(types[idx - 2], "limit_lifted")
        self.assertEqual(types[idx - 1], "half_open")
        # 回退到打开后保持原限流等级（gear 恢复为解除前档位）
        self.assertEqual(lifecycle[idx][2], 1)


class TestSnapshotResume(unittest.TestCase):
    def test_resume_trace_identical(self):
        chain_raw = generator.generate_chain(42)
        chain, _, err = model.validate_chain(chain_raw)
        self.assertEqual(err, [])
        scenario = generator.generate_scenario(42, 50)
        fp = snapshot.fingerprint(chain_raw, scenario)

        full = Simulator(chain, scenario)
        full_records = []
        for tick in range(50):
            full_records.extend(full.step(tick))

        part = Simulator(chain, scenario)
        head_records = []
        for tick in range(20):
            head_records.extend(part.step(tick))
        snap = json.loads(json.dumps(part.to_snapshot(20, fp)))
        snapshot.check_fingerprint(snap, fp)
        resumed = Simulator.from_snapshot(chain, scenario, snap)
        tail_records = []
        for tick in range(20, 50):
            tail_records.extend(resumed.step(tick))

        self.assertEqual(full_records, head_records + tail_records)
        self.assertEqual(full.metrics, resumed.metrics)

    def test_fingerprint_mismatch_rejected(self):
        chain_raw = generator.generate_chain(42)
        scenario = generator.generate_scenario(42, 30)
        fp = snapshot.fingerprint(chain_raw, scenario)
        snap = {"version": 1, "fingerprint": fp, "next_tick": 5, "state": {}, "metrics": {}}
        scenario["timeout_ms"] = 999
        other = snapshot.fingerprint(chain_raw, scenario)
        with self.assertRaises(snapshot.SnapshotError) as ctx:
            snapshot.check_fingerprint(snap, other)
        self.assertEqual(ctx.exception.code, errors.E_SNAP_FINGERPRINT)


class TestCli(unittest.TestCase):
    def run_cli(self, *argv):
        return subprocess.run(
            [sys.executable, "-m", "pdcguard"] + list(argv),
            cwd=REPO, capture_output=True, text=True)

    def test_validate_invalid_chain_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = {"chain_id": "x", "nodes": [
                {"id": "a", "depends_on": ["b"]}, {"id": "b", "depends_on": ["a"]}]}
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(bad, fh)
            proc = self.run_cli("validate", "--chain", path)
            self.assertEqual(proc.returncode, 2)
            self.assertIn(errors.E_CYCLE, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])

    def test_invalid_event_reported_not_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            chain_raw = generator.generate_chain(1)
            scenario = generator.generate_scenario(1, 30)
            scenario["events"].append(
                {"type": "failure_spike", "node": "ghost", "start": 1, "end": 2, "failure": 0.5})
            scenario["events"].append(
                {"type": "load_surge", "node": "master", "start": 5, "end": 99, "multiplier": 2})
            chain_path = os.path.join(tmp, "chain.json")
            scenario_path = os.path.join(tmp, "scenario.json")
            with open(chain_path, "w", encoding="utf-8") as fh:
                json.dump(chain_raw, fh)
            with open(scenario_path, "w", encoding="utf-8") as fh:
                json.dump(scenario, fh)
            proc = self.run_cli("run", "--chain", chain_path,
                                "--scenario", scenario_path, "--out", tmp)
            self.assertEqual(proc.returncode, 4)
            self.assertIn(errors.E_EVENT, proc.stderr)

    def test_cli_resume_fingerprint_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            chain_path = os.path.join(tmp, "chain.json")
            scenario_path = os.path.join(tmp, "scenario.json")
            out_dir = os.path.join(tmp, "out")
            self.assertEqual(self.run_cli(
                "gen", "--seed", "9", "--ticks", "30", "--out", tmp).returncode, 0)
            proc = self.run_cli("run", "--chain", chain_path, "--scenario", scenario_path,
                                "--out", out_dir, "--snapshot-every", "10")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(scenario_path, encoding="utf-8") as fh:
                scenario = json.load(fh)
            scenario["base_failure"] = 0.5
            with open(scenario_path, "w", encoding="utf-8") as fh:
                json.dump(scenario, fh)
            proc = self.run_cli("resume", "--chain", chain_path, "--scenario", scenario_path,
                                "--snapshot", os.path.join(out_dir, "snapshots",
                                                           "snapshot_0010.json"),
                                "--out", os.path.join(tmp, "out2"))
            self.assertEqual(proc.returncode, 3)
            self.assertIn(errors.E_SNAP_FINGERPRINT, proc.stderr)


if __name__ == "__main__":
    unittest.main()

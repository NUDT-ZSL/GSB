"""验收测试：以依赖图真值逐实体核对启用顺序与归因，覆盖四类样本分支与增量一致性。

运行：
    python3 -m unittest discover -s tests -v
    或：python3 run.py test / python3 run.py verify
"""

import heapq
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from ferrydiag.generate import DEFAULT_SEED, generate_sample  # noqa: E402
from ferrydiag.graph import build_graph  # noqa: E402
from ferrydiag.incremental import (  # noqa: E402
    compare_timelines,
    run_incremental,
)
from ferrydiag.pipeline import run_pipeline  # noqa: E402
from ferrydiag.schedule import run_full_timeline  # noqa: E402


# ---------------------------------------------------------------------------
# 独立预言机：按任务约定的规则从样本 + 时刻上下文重新推导期望序列
# （与 ferrydiag.schedule 的实现相互独立，用于验收核对）
# ---------------------------------------------------------------------------
def oracle_tick(sample, diagnosis, context):
    comps = {c["cid"]: c for c in sample["components"]}
    entities = {e["id"]: e for e in sample["entities"]}
    structural = diagnosis["structural_defects"]

    def auth_gate(comp):
        if comp.get("auth_gate"):
            return comp["auth_gate"]
        owner = entities[comp["entity_id"]]
        return comp["entity_id"] if owner["type"] == "gate" else owner.get("serves_gate")

    def eligible(comp):
        if comp.get("switch_required", True) and not context["switch"][comp["entity_id"]]:
            return False
        if comp.get("tide_in") is not None and context["tide"] not in comp["tide_in"]:
            return False
        if comp.get("auth_required") and not context["auth"].get(auth_gate(comp), False):
            return False
        return True

    phase = {}
    for cid, comp in comps.items():
        if not eligible(comp):
            phase[cid] = "ineligible"
        elif cid in structural:
            phase[cid] = "defect"
        else:
            phase[cid] = "ready"

    conflict_components = set()
    suppressed = set()
    for rule in sample["mutex_rules"]:
        candidates = []
        for cid in rule["components"]:
            comp = comps[cid]
            if eligible(comp) and cid not in structural:
                candidates.append((comp.get("priority", 0), comp["cost"], cid))
        if not candidates:
            continue
        top_priority = max(item[0] for item in candidates)
        top = sorted(cid for prio, _cost, cid in candidates if prio == top_priority)
        if len(top) > 1:
            conflict_components.update(top)
        else:
            winner = top[0]
            for _prio, _cost, cid in candidates:
                if cid != winner:
                    suppressed.add(cid)

    for cid in conflict_components:
        phase[cid] = "conflict"
    for cid in suppressed:
        phase[cid] = "suppressed"

    enabled = set()

    def can_enable(cid, stack):
        if cid in enabled:
            return True
        if cid not in comps or phase.get(cid) != "ready" or cid in stack:
            return False
        stack.add(cid)
        for prereq in comps[cid].get("depends_on", []):
            if not can_enable(prereq, stack):
                stack.discard(cid)
                return False
        stack.discard(cid)
        enabled.add(cid)
        return True

    for cid in comps:
        can_enable(cid, set())

    def kahn(nodes, intra_entity=None):
        node_set = set(nodes)
        indegree = {cid: 0 for cid in node_set}
        out_adj = {cid: [] for cid in node_set}
        for cid in node_set:
            for prereq in comps[cid].get("depends_on", []):
                if prereq not in node_set:
                    continue
                if intra_entity is not None and comps[prereq]["entity_id"] != intra_entity:
                    continue
                out_adj[prereq].append(cid)
                indegree[cid] += 1
        heap = [(comps[cid]["cost"], cid) for cid in node_set if indegree[cid] == 0]
        heapq.heapify(heap)
        order = []
        while heap:
            _cost, cid = heapq.heappop(heap)
            order.append(cid)
            for nxt in sorted(out_adj[cid]):
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    heapq.heappush(heap, (comps[nxt]["cost"], nxt))
        assert len(order) == len(node_set)
        return order

    entity_sequences = {}
    for entity_id in entities:
        own_enabled = [cid for cid in enabled if comps[cid]["entity_id"] == entity_id]
        entity_sequences[entity_id] = kahn(own_enabled, intra_entity=entity_id)
    global_order = kahn(list(enabled))
    return entity_sequences, global_order, enabled


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="ferry-accept-")
        cls.root = Path(cls.tmp.name) / "ws"
        cls.result = run_pipeline(root=cls.root, seed=DEFAULT_SEED)
        cls.round_dir = Path(cls.result["round_dir"])
        cls.sample = generate_sample(DEFAULT_SEED)
        cls.graph = build_graph(cls.sample)
        cls.diagnosis = cls.graph["diagnosis"]
        cls.snapshots = json.loads((cls.round_dir / "snapshots.json").read_text(encoding="utf-8"))
        cls.attribution = json.loads((cls.round_dir / "attribution.json").read_text(encoding="utf-8"))
        cls.compare = json.loads((cls.round_dir / "incremental_compare.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # ---- 6. 固定种子可复现 ----
    def test_01_seed_generation_deterministic(self):
        self.assertEqual(generate_sample(DEFAULT_SEED), generate_sample(DEFAULT_SEED))
        self.assertNotEqual(generate_sample(DEFAULT_SEED), generate_sample(DEFAULT_SEED + 1))

    def test_02_repeated_runs_byte_identical_artifacts(self):
        with tempfile.TemporaryDirectory(prefix="ferry-repro-") as tmp:
            root_a = Path(tmp) / "a"
            root_b = Path(tmp) / "b"
            run_pipeline(root=root_a, seed=DEFAULT_SEED)
            run_pipeline(root=root_b, seed=DEFAULT_SEED)
            manifest_a = json.loads(
                (root_a / "snapshots" / "rounds" / "round_0001" / "round_manifest.json")
                .read_text(encoding="utf-8")
            )
            manifest_b = json.loads(
                (root_b / "snapshots" / "rounds" / "round_0001" / "round_manifest.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(manifest_a["artifact_hashes"], manifest_b["artifact_hashes"])
            self.assertEqual(manifest_a["content_sha256"], manifest_b["content_sha256"])
            self.assertEqual(
                (root_a / "data" / f"sample_seed_{DEFAULT_SEED}.json").read_bytes(),
                (root_b / "data" / f"sample_seed_{DEFAULT_SEED}.json").read_bytes(),
            )

    def test_03_same_root_second_round_has_no_sequence_changes(self):
        with tempfile.TemporaryDirectory(prefix="ferry-version-") as tmp:
            root = Path(tmp) / "ws"
            first = run_pipeline(root=root, seed=DEFAULT_SEED)
            second = run_pipeline(root=root, seed=DEFAULT_SEED)
            self.assertEqual(first["round_id"], "round_0001")
            self.assertEqual(second["round_id"], "round_0002")
            diff = second["version_diff"]
            self.assertEqual(diff["status"], "compared")
            self.assertFalse(diff["changed"])
            self.assertEqual(diff["changed_entities"], [])
            pointer = json.loads((root / "snapshots" / "pointer.json").read_text())
            self.assertEqual(pointer["latest_round"], "round_0002")
            self.assertTrue((root / "snapshots" / "rounds" / "round_0001" / "snapshots.json").exists())
            self.assertTrue((root / "snapshots" / "rounds" / "round_0002" / "attribution.json").exists())

    # ---- 3. 依赖断裂分支 ----
    def test_04_missing_prerequisite_branch(self):
        missing = self.diagnosis["missing_prerequisites"]
        self.assertEqual(len(missing), 1)
        record = missing[0]
        self.assertEqual(record["edge_id"], "DEP-0008")
        self.assertEqual(record["missing_prerequisite"], "C03.seal_sensor")
        self.assertEqual(record["broken_edge"],
                         {"src": "C03.seal_sensor", "dst": "C03.door"})
        self.assertEqual(record["affected_component"], "C03.door")
        self.assertEqual(record["affected_entities"], ["C03", "G02"])
        self.assertEqual(record["blocking_gates"], ["G02"])
        self.assertIn("G02.gangway", record["downstream_components"])
        self.assertIn("C03.door", self.diagnosis["structural_defects"])
        defect = self.diagnosis["structural_defects"]["C03.door"][0]
        self.assertEqual(defect["defect"], "MISSING_PREREQUISITE")

        # 快照中 t4（事件#3 高潮）G02.gangway 被阻挡，归因边指向 DEP-0008
        t4 = self.snapshots["ticks"][4]
        self.assertEqual(t4["event_seq"], 3)
        g02 = t4["entities"]["G02"]
        self.assertNotIn("G02.gangway", g02["sequence"])
        state = g02["states"]["G02.gangway"]
        self.assertEqual(state["state"], "blocked")
        self.assertEqual(state["basis"]["edge_id"], "DEP-0023")
        self.assertEqual(state["basis"]["prerequisite_state"], "disabled_defect")
        chain_source = next(
            s for s in self.attribution["dangling_sources"]
            if s["component"] == "G02.gangway" and s["event_seq"] == 3
        )
        self.assertEqual(chain_source["root_code"], "MISSING_PREREQUISITE")
        self.assertEqual(chain_source["blocking_gate"], "G02")

    def test_05_cycle_branch(self):
        cycles = self.diagnosis["cycles"]
        self.assertEqual(len(cycles), 1)
        cycle = cycles[0]
        self.assertEqual(cycle["cycle_id"], "CYC-01")
        self.assertEqual(set(cycle["nodes"]), {"C02.door", "C02.lock"})
        self.assertEqual(set(cycle["edge_ids"]), {"DEP-0004", "DEP-0006"})
        self.assertEqual(cycle["blocking_gates"], ["G02"])
        self.assertIn("G02.ramp", cycle["downstream_components"])
        for cid in ("C02.door", "C02.lock"):
            self.assertEqual(
                self.diagnosis["structural_defects"][cid][0]["defect"],
                "CYCLE_DEPENDENCY",
            )

        # t2（事件#1）低潮激活 G02.ramp，但被循环链阻挡
        t2 = self.snapshots["ticks"][2]
        self.assertEqual(t2["event_seq"], 1)
        ramp_state = t2["entities"]["G02"]["states"]["G02.ramp"]
        self.assertEqual(ramp_state["state"], "blocked")
        self.assertEqual(ramp_state["basis"]["edge_id"], "DEP-0025")
        self.assertEqual(ramp_state["basis"]["src"], "C02.door")
        source = next(
            s for s in self.attribution["dangling_sources"]
            if s["component"] == "G02.ramp" and s["event_seq"] == 1
        )
        self.assertEqual(source["root_code"], "CYCLE_DEPENDENCY")
        chain_cids = [node["cid"] for node in source["chain"]]
        self.assertIn("C02.door", chain_cids)
        self.assertIn("C02.lock", chain_cids)

    # ---- 4. 互斥裁决分支 ----
    def test_06_mutex_priority_and_conflict(self):
        arbitrations = self.attribution["mutex_arbitrations"]
        g01_ev0 = next(a for a in arbitrations
                       if a["group_id"] == "G01.bridge" and a["event_seq"] == 0)
        self.assertEqual(g01_ev0["outcome"], "RESOLVED_PRIORITY")
        self.assertEqual(g01_ev0["winner"], "G01.gangway")
        self.assertEqual(g01_ev0["final_enabled"], ["G01.gangway"])

        g01_ev1 = next(a for a in arbitrations
                       if a["group_id"] == "G01.bridge" and a["event_seq"] == 1)
        self.assertEqual(g01_ev1["outcome"], "RESOLVED_PRIORITY")
        self.assertEqual(g01_ev1["winner"], "G01.ramp")

        conflict = next(a for a in arbitrations
                        if a["group_id"] == "G03.vip_bridge" and a["event_seq"] == 1)
        self.assertEqual(conflict["outcome"], "E_CONFLICT")
        self.assertEqual(conflict["conflict_code"], "E_CONFLICT")
        self.assertEqual(set(conflict["conflicting_components"]),
                         {"G03.vip_gangway", "G03.vip_ramp"})
        self.assertEqual(conflict["final_enabled"], [])
        t2_g03 = self.snapshots["ticks"][2]["entities"]["G03"]
        self.assertNotIn("G03.vip_gangway", t2_g03["sequence"])
        self.assertNotIn("G03.vip_ramp", t2_g03["sequence"])
        self.assertEqual(t2_g03["states"]["G03.vip_gangway"]["state"], "mutex_conflict")
        self.assertEqual(t2_g03["states"]["G03.vip_ramp"]["state"], "mutex_conflict")

    # ---- 2. 顺序与独立预言机逐实体核对 ----
    def test_07_all_tick_sequences_match_independent_oracle(self):
        for tick in self.snapshots["ticks"]:
            expected_entities, expected_global, expected_enabled = oracle_tick(
                self.sample, self.diagnosis, tick["context"]
            )
            for entity_id, expected_seq in expected_entities.items():
                actual_seq = tick["entities"][entity_id]["sequence"]
                self.assertEqual(
                    actual_seq, expected_seq,
                    msg=f"t{tick['tick_index']} {entity_id} 序列与预言机不符: "
                        f"actual={actual_seq} expected={expected_seq}",
                )
                # 真值不变量：序列内无重复、且满足全部实体内部依赖边方向
                self.assertEqual(len(actual_seq), len(set(actual_seq)))
                position = {cid: i for i, cid in enumerate(actual_seq)}
                for cid in actual_seq:
                    for prereq in self.graph["comp_by_id"][cid].get("depends_on", []):
                        if prereq in position:
                            self.assertLess(
                                position[prereq], position[cid],
                                msg=f"{tick['tick_index']} {entity_id}: "
                                    f"{prereq} 必须先于 {cid}",
                            )
            self.assertEqual(tick["global_enable_order"], expected_global,
                             msg=f"t{tick['tick_index']} 全局顺序与预言机不符")
            # 全局顺序满足所有启用边
            gpos = {cid: i for i, cid in enumerate(tick["global_enable_order"])}
            for cid in tick["global_enable_order"]:
                for prereq in self.graph["comp_by_id"][cid].get("depends_on", []):
                    if prereq in gpos:
                        self.assertLess(gpos[prereq], gpos[cid])

    def test_08_stable_within_entity_across_runs(self):
        # 同一种子第二次全量计算，序列与首轮逐实体相同
        ticks_again = run_full_timeline(self.sample, self.graph)
        for first, second in zip(self.snapshots["ticks"], ticks_again):
            for entity_id in first["entities"]:
                self.assertEqual(
                    first["entities"][entity_id]["sequence"],
                    second["entities"][entity_id]["sequence"],
                )

    # ---- 5. 增量 vs 全量 ----
    def test_09_incremental_matches_full_inprocess(self):
        full_ticks = run_full_timeline(self.sample, self.graph)
        inc_ticks, impact = run_incremental(self.sample, self.graph)
        report = compare_timelines(full_ticks, inc_ticks)
        self.assertTrue(report["consistent"], msg=json.dumps(report["mismatches"], ensure_ascii=False))
        self.assertIsNone(report["first_mismatch"])
        self.assertEqual(report["state_mismatch_count"], 0)
        self.assertTrue(report["global_order_consistent"])
        # 每个事件都给出了闭包受影响实体
        self.assertEqual(len(impact), len(self.sample["events"]))
        for record in impact:
            self.assertTrue(record["affected_entities"])
            self.assertIn(record["event_seq"], range(len(self.sample["events"])))

    def test_10_compare_locates_first_mismatch_entity_and_event(self):
        full_ticks = run_full_timeline(self.sample, self.graph)
        inc_ticks, _ = run_incremental(self.sample, self.graph)
        # 人为篡改事件 #3（tick_index=4）G02 的增量序列，比对器必须定位
        target = inc_ticks[4]["entities"]["G02"]
        target["sequence"] = list(reversed(target["sequence"]))
        report = compare_timelines(full_ticks, inc_ticks)
        self.assertFalse(report["consistent"])
        first = report["first_mismatch"]
        self.assertIsNotNone(first)
        self.assertEqual(first["entity_id"], "G02")
        self.assertEqual(first["event_seq"], 3)
        self.assertEqual(first["tick_index"], 4)

    # ---- 8. 持久化布局与 CLI ----
    def test_11_persisted_files_complete(self):
        required = [
            "sample.json", "assembly.json", "edges.json", "graph_diagnosis.json",
            "snapshots.json", "attribution.json", "incremental_compare.json",
            "version_diff.json", "report.md", "round_manifest.json",
        ]
        for name in required:
            self.assertTrue((self.round_dir / name).exists(), msg=name)
        for entity in self.sample["entities"]:
            self.assertTrue((self.round_dir / "entity_views" / f"{entity['id']}.md").exists())
            self.assertTrue(
                (Path(self.result["entity_view_dir"]) / f"{entity['id']}.md").exists()
            )
        self.assertTrue(Path(self.result["report_path"]).exists())

    def test_12_cli_run_subprocess(self):
        with tempfile.TemporaryDirectory(prefix="ferry-cli-") as tmp:
            target = Path(tmp) / "cli_ws"
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "run.py"), "run", "--root", str(target)],
                cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            self.assertTrue((target / "snapshots" / "rounds" / "round_0001"
                             / "snapshots.json").exists())
            self.assertTrue((target / "diagnostics" / "diagnostic_report.md").exists())
            self.assertIn("一致", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)

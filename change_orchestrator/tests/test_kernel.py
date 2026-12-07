"""裁决内核测试：覆盖三类冲突归因、最小批次、批内先后、增量一致、
确定性、SQLite 回读、HTTP 接口与容量/环边界。仅使用标准库 unittest。

运行：
    cd change_orchestrator
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from orchestrator import samplegen, storage
from orchestrator.baseline import verify_baseline_dir, verify_annotation, load_annotation
from orchestrator.incremental import run_incremental_scenario
from orchestrator.pipeline import adjudicate_dir, adjudicate_docs
from orchestrator.server import start_background

SEED_DIR = PROJECT_ROOT / "samples" / "seed_window"
BASE_DIR = PROJECT_ROOT / "samples" / "baseline_small"
INC_DIR = PROJECT_ROOT / "samples" / "incremental_case"


def setUpModule() -> None:
    # 保证测试自包含：先按固定种子刷新样本与标注
    samplegen.generate_all(PROJECT_ROOT, samplegen.SEED)


class TestSampleGeneration(unittest.TestCase):
    def test_fixed_seed_regeneration_byte_stable(self) -> None:
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            samplegen.generate_all(d1, seed=20261208)
            samplegen.generate_all(d2, seed=20261208)
            files1 = {p.relative_to(d1): p.read_bytes()
                      for p in Path(d1).rglob("*") if p.is_file()}
            files2 = {p.relative_to(d2): p.read_bytes()
                      for p in Path(d2).rglob("*") if p.is_file()}
            self.assertEqual(set(files1), set(files2))
            for rel, content in files1.items():
                self.assertEqual(content, files2[rel], f"不稳定文件: {rel}")

    def test_known_anchors_present(self) -> None:
        changes = json.loads((SEED_DIR / "changes.json").read_text(encoding="utf-8"))["changes"]
        ids = {c.get("change_id") for c in changes}
        for anchor in ("CHG-TRD-CFG-01", "CHG-ACC-CFG-01", "CHG-ORD-DEPLOY-01",
                       "CHG-ORD-DDL-01", "CHG-BILL-SCHEMA-01",
                       "CHG-CYC-A-01", "CHG-CYC-B-01"):
            self.assertIn(anchor, ids)
        ann = load_annotation(BASE_DIR)
        self.assertEqual(ann["min_batches"], 4)
        self.assertEqual(len(ann["conflict_pairs"]), 9)


class TestBaselineAnnotation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = adjudicate_dir(BASE_DIR)
        cls.annotation = load_annotation(BASE_DIR)
        cls.verification = verify_annotation(cls.result, cls.annotation)

    def test_all_annotation_checks_pass(self) -> None:
        self.assertTrue(self.verification["ok"],
                        msg=json.dumps(self.verification["failed_checks"], ensure_ascii=False))

    def test_conflict_edges_and_types(self) -> None:
        pair = self.result.analysis.pair_between("CHG-01", "CHG-03")
        self.assertIsNotNone(pair)
        self.assertEqual(set(pair.conflict_types),
                         {"upstream_downstream", "shared_resource"})
        self.assertTrue(pair.basis["upstream_downstream"][0]["indirect"])
        ss = self.result.analysis.pair_between("CHG-01", "CHG-06")
        self.assertEqual(ss.conflict_types, ["same_service"])
        closure_edge = self.result.analysis.pair_between("CHG-03", "CHG-06")
        self.assertIn("upstream_downstream", closure_edge.conflict_types)

    def test_min_batches_proven(self) -> None:
        self.assertEqual(self.result.solve.min_conflict_batches, 4)
        self.assertTrue(self.result.solve.optimal_proven)
        self.assertEqual(len(self.result.batches), 4)

    def test_reference_order_exact(self) -> None:
        self.assertEqual(
            [b.ordered_change_ids for b in self.result.batches],
            self.annotation["reference_batches"])

    def test_verify_baseline_dir_entrypoint(self) -> None:
        report = verify_baseline_dir(BASE_DIR)
        self.assertTrue(report["ok"])


class TestSeedKernel(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = adjudicate_dir(SEED_DIR)

    def test_incident_pair_caught_with_two_types(self) -> None:
        pair = self.result.analysis.pair_between("CHG-TRD-CFG-01", "CHG-ACC-CFG-01")
        self.assertIsNotNone(pair)
        self.assertEqual(pair.primary_type, "upstream_downstream")
        self.assertIn("shared_resource", pair.conflict_types)
        self.assertIn("upstream_downstream", pair.conflict_types)
        ud = pair.basis["upstream_downstream"][0]
        self.assertGreaterEqual(len(ud["path"]), 3)  # 传递闭包间接链路
        res = pair.basis["shared_resource"][0]
        self.assertEqual(res["resource_id"], "res_cfg_trade_core")

    def test_three_conflict_classes_all_present(self) -> None:
        primary = {p.primary_type for p in self.result.analysis.pairs}
        self.assertEqual(
            primary,
            {"upstream_downstream", "shared_resource", "same_service"})
        multi = self.result.analysis.pair_between("CHG-ORD-DEPLOY-01", "CHG-ORD-DDL-01")
        self.assertSetEqual(set(multi.conflict_types),
                            {"same_service", "shared_resource"})

    def test_invalid_applications_with_sources(self) -> None:
        codes = {issue.code for inv in self.result.invalid for issue in inv.issues}
        for code in ("missing_change_id", "unknown_service", "outside_window",
                     "invalid_duration", "missing_field"):
            self.assertIn(code, codes)
        self.assertEqual(len(self.result.invalid), 6)
        for inv in self.result.invalid:
            self.assertTrue(all(i.source for i in inv.issues))

    def test_batches_independent_within_capacity(self) -> None:
        self.assertTrue(self.result.verification.ok,
                        msg=json.dumps(self.result.verification.violations,
                                       ensure_ascii=False))
        for batch in self.result.batches:
            self.assertLessEqual(batch.duration_minutes, self.result.window.minutes)
            ids = sorted(batch.change_ids)
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    self.assertIsNone(
                        self.result.analysis.pair_between(ids[i], ids[j]),
                        f"批次 {batch.batch_index} 内存在冲突 {ids[i]}-{ids[j]}")

    def test_dependency_order_overrides_slot_order(self) -> None:
        pos = self.result.verification.global_positions
        # 复盘对端：账户服务是上游（经闭包），尽管其计划 offset 更晚，也必须先于交易变更
        self.assertLess(pos["CHG-ACC-CFG-01"], pos["CHG-TRD-CFG-01"])
        for edge in self.result.analysis.precedence_edges:
            if edge.before in self.result.placed_ids and edge.after in self.result.placed_ids:
                self.assertLess(pos[edge.before], pos[edge.after])

    def test_advice_for_every_unscheduled_change(self) -> None:
        by_id = {a.change_id: a for a in self.result.advice}
        self.assertEqual(set(by_id), {"CHG-BILL-SCHEMA-01",
                                      "CHG-CYC-A-01", "CHG-CYC-B-01"})
        self.assertEqual(by_id["CHG-BILL-SCHEMA-01"].action, "split")
        self.assertTrue(any(e["kind"] == "duration_capacity"
                           for e in by_id["CHG-BILL-SCHEMA-01"].basis_entries))
        self.assertEqual(by_id["CHG-CYC-A-01"].action, "reschedule")
        self.assertTrue(by_id["CHG-CYC-A-01"].targets)
        self.assertTrue(any(e["kind"] == "precedence_cycle"
                            for e in by_id["CHG-CYC-B-01"].basis_entries))
        rows = {r["change_id"]: r for r in self.result.adjudicated_rows}
        self.assertEqual(rows["CHG-TRD-CFG-01"]["verdict"], "scheduled")
        self.assertEqual(rows["CHG-CYC-A-01"]["verdict"], "unscheduled")

    def test_capacity_split_exercised(self) -> None:
        split_batches = [b for b in self.result.batches if b.capacity_split]
        self.assertTrue(split_batches, "种子样本应出现容量切分批次")
        heavy = next(b for b in self.result.batches if "CHG-SCH-HEAVY-01" in b.change_ids)
        ord_deploy = next(b for b in self.result.batches
                          if "CHG-ORD-DEPLOY-01" in b.change_ids)
        self.assertEqual(heavy.change_ids, ["CHG-SCH-HEAVY-01"])
        self.assertLess(heavy.batch_index, ord_deploy.batch_index)

    def test_deterministic_fingerprint(self) -> None:
        again = adjudicate_dir(SEED_DIR)
        self.assertEqual(again.result_fingerprint, self.result.result_fingerprint)
        self.assertEqual(again.to_report_dict()["batches"],
                         self.result.to_report_dict()["batches"])


class TestIncrementalConsistency(unittest.TestCase):
    def test_shipped_add_and_remove_scenarios_consistent(self) -> None:
        mutations = json.loads((INC_DIR / "mutations.json").read_text(encoding="utf-8"))["cases"]
        self.assertEqual(len(mutations), 4)
        for mutation in mutations:
            report = run_incremental_scenario(INC_DIR, mutation)
            comp = report["comparison"]
            self.assertTrue(comp["consistent"],
                            msg=json.dumps(comp.get("first_diff"), ensure_ascii=False))
            self.assertIsNone(comp["first_diff"])
            self.assertGreaterEqual(comp["compared_change_count"], 3)
            self.assertTrue(report["incremental_verification_ok"],
                            msg=json.dumps(report["incremental_verification"]["violations"],
                                           ensure_ascii=False))

    def test_connected_chain_add_touches_k4_subgraph(self) -> None:
        mutations = json.loads((INC_DIR / "mutations.json").read_text(encoding="utf-8"))["cases"]
        case = next(m for m in mutations if m["case"] == "add_connected_chain")
        report = run_incremental_scenario(INC_DIR, case)
        nodes = set(report["affected_subgraph"]["nodes"])
        self.assertEqual(nodes, {"INC-NEW-C3", "INC-C1", "INC-C2", "INC-C3"})
        self.assertEqual(report["local_recompute"]["solve"]["batch_count"], 4)
        self.assertTrue(report["comparison"]["consistent"])

    def test_add_isolated_affected_subgraph_scope(self) -> None:
        mutations = json.loads((INC_DIR / "mutations.json").read_text(encoding="utf-8"))["cases"]
        add_case = next(m for m in mutations if m["case"] == "add_isolated")
        report = run_incremental_scenario(INC_DIR, add_case)
        self.assertEqual(report["affected_subgraph"]["nodes"], ["INC-NEW-ISO"])
        self.assertEqual(len(report["local_recompute"]["batches"]), 1)

    def test_revoke_scenario_rows(self) -> None:
        mutations = json.loads((INC_DIR / "mutations.json").read_text(encoding="utf-8"))["cases"]
        remove_case = next(m for m in mutations if m["case"] == "revoke_isolated")
        report = run_incremental_scenario(INC_DIR, remove_case)
        ids = {row["change_id"] for row in report["comparison"]["per_change_rows"]}
        self.assertNotIn("INC-ISO-1", ids)
        self.assertIn("INC-C1", ids)

    def test_revoke_core_scenario_consistent(self) -> None:
        mutations = json.loads((INC_DIR / "mutations.json").read_text(encoding="utf-8"))["cases"]
        case = next(m for m in mutations if m["case"] == "revoke_core_c3")
        report = run_incremental_scenario(INC_DIR, case)
        self.assertTrue(report["comparison"]["consistent"])
        ids = {row["change_id"] for row in report["comparison"]["per_change_rows"]}
        self.assertNotIn("INC-C3", ids)


class TestSQLiteReadback(unittest.TestCase):
    def test_persist_and_readback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "kernel.db"
            result = adjudicate_dir(SEED_DIR)
            info = storage.persist_result(db, result, seed=samplegen.SEED)
            self.assertEqual(info["counts"]["conflict_pairs"], len(result.analysis.pairs))

            rb = storage.readback_change(db, "WIN-SEED-20261215", "CHG-TRD-CFG-01")
            self.assertIsNotNone(rb["change"])
            self.assertIsNotNone(rb["batch_assignment"])
            types = {t for c in rb["conflicts"] for t in c["conflict_types"]}
            self.assertIn("upstream_downstream", types)
            self.assertIn("shared_resource", types)
            counterparts = {c["counterpart"] for c in rb["conflicts"]}
            self.assertIn("CHG-ACC-CFG-01", counterparts)
            self.assertEqual(rb["recorded_run"]["result_fingerprint"],
                             result.result_fingerprint)

            advice_rb = storage.readback_change(db, "WIN-SEED-20261215", "CHG-CYC-A-01")
            self.assertEqual(advice_rb["advice"]["recommended_action"], "reschedule")
            self.assertTrue(advice_rb["advice"]["basis_entries"])

            windows = storage.list_windows(db)
            self.assertTrue(any(w["window_id"] == "WIN-SEED-20261215" for w in windows))

            # 重跑幂等：窗口行不重复、成员数不变
            storage.persist_result(db, result, seed=samplegen.SEED)
            conn = storage.connect(db)
            try:
                n_changes = conn.execute(
                    "SELECT COUNT(*) FROM changes WHERE window_id=?",
                    ("WIN-SEED-20261215",)).fetchone()[0]
                n_members = conn.execute(
                    "SELECT COUNT(*) FROM batch_members WHERE window_id=?",
                    ("WIN-SEED-20261215",)).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(n_changes, len(result.changes))
            self.assertEqual(n_members, len(result.placed_ids))


class TestHttpReadback(unittest.TestCase):
    def test_api_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "kernel.db"
            storage.persist_result(db, adjudicate_dir(SEED_DIR))
            httpd, thread = start_background(db, host="127.0.0.1", port=0)
            try:
                host, port = httpd.server_address
                with urllib.request.urlopen(
                        f"http://{host}:{port}/api/health", timeout=5) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                url = (f"http://{host}:{port}/api/readback?window_id=WIN-SEED-20261215"
                       "&change_id=CHG-TRD-CFG-01")
                with urllib.request.urlopen(url, timeout=5) as resp:
                    rb = json.loads(resp.read().decode("utf-8"))
                self.assertIsNotNone(rb["batch_assignment"])
                with urllib.request.urlopen(
                        f"http://{host}:{port}/api/windows", timeout=5) as resp:
                    windows = json.loads(resp.read().decode("utf-8"))["windows"]
                self.assertTrue(windows)
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2)


class TestSyntheticEdgeCases(unittest.TestCase):
    def _docs(self, window_minutes: int, changes: list[dict],
              deps: dict | None = None, resources: dict | None = None) -> dict:
        return {
            "window": {"window_id": "WIN-T", "start": "2026-12-01T00:00:00+08:00",
                        "window_minutes": window_minutes,
                        "rules": {"same_service_mutex": True,
                                  "capacity_accounting": "serial_sum",
                                  "batch_capacity_minutes": window_minutes}},
            "changes": {"changes": changes},
            "dependencies": deps or {"services": [
                {"service_id": "s1"}, {"service_id": "s2"}]},
            "resources": resources or {"resources": []},
        }

    def _adjudicate(self, docs: dict):
        return adjudicate_docs(docs["window"], docs["changes"],
                                docs["dependencies"], docs["resources"])

    def test_overlong_change_becomes_split_advice(self) -> None:
        docs = self._docs(60, [
            {"change_id": "X-BIG", "team": "t", "service_id": "s1",
             "change_type": "schema_change", "offset_minutes": 0,
             "duration_minutes": 90, "planned_end_minute": 60,
             "shared_resources": []},
            {"change_id": "X-OK", "team": "t", "service_id": "s2",
             "change_type": "config_change", "offset_minutes": 10,
             "duration_minutes": 10, "shared_resources": []},
        ])
        result = self._adjudicate(docs)
        self.assertEqual(len(result.invalid), 0)
        self.assertEqual({a.change_id for a in result.advice}, {"X-BIG"})
        self.assertEqual(result.advice[0].action, "split")
        self.assertEqual([cid for b in result.batches for cid in b.ordered_change_ids],
                         ["X-OK"])
        self.assertTrue(result.verification.ok)

    def test_explicit_precedence_cycle_blocks_both(self) -> None:
        docs = self._docs(120, [
            {"change_id": "Y-A", "team": "t", "service_id": "s1",
             "change_type": "config_change", "offset_minutes": 0,
             "duration_minutes": 10, "shared_resources": ["r1"],
             "order_after": ["Y-B"]},
            {"change_id": "Y-B", "team": "t", "service_id": "s2",
             "change_type": "config_change", "offset_minutes": 10,
             "duration_minutes": 10, "shared_resources": ["r1"],
             "order_after": ["Y-A"]},
        ], resources={"resources": [{"resource_id": "r1", "kind": "config_namespace"}]})
        result = self._adjudicate(docs)
        self.assertEqual(set(result.cycle_nodes), {"Y-A", "Y-B"})
        actions = {a.change_id: a.action for a in result.advice}
        self.assertEqual(actions, {"Y-A": "reschedule", "Y-B": "reschedule"})
        self.assertEqual(result.batches, [])

    def test_triangle_needs_three_batches(self) -> None:
        docs = self._docs(120, [
            {"change_id": "T1", "team": "t", "service_id": "sa",
             "change_type": "deploy", "offset_minutes": 0, "duration_minutes": 5,
             "shared_resources": ["r"], },
            {"change_id": "T2", "team": "t", "service_id": "sb",
             "change_type": "deploy", "offset_minutes": 5, "duration_minutes": 5,
             "shared_resources": ["r"]},
            {"change_id": "T3", "team": "t", "service_id": "sc",
             "change_type": "deploy", "offset_minutes": 10, "duration_minutes": 5,
             "shared_resources": ["r"]},
        ], deps={"services": [{"service_id": s} for s in ("sa", "sb", "sc")],
                 "dependencies": [
                     {"downstream": "sa", "upstream": "sb"},
                     {"downstream": "sb", "upstream": "sc"}]},
           resources={"resources": [{"resource_id": "r"}]})
        result = self._adjudicate(docs)
        self.assertEqual(result.solve.min_conflict_batches, 3)
        self.assertEqual(len(result.batches), 3)
        self.assertTrue(result.verification.ok)


class TestCLISmoke(unittest.TestCase):
    def test_cli_verify_and_incremental_exit_zero(self) -> None:
        from orchestrator.cli import main
        self.assertEqual(main(["verify-baseline", "--window-dir", str(BASE_DIR),
                              "--out", str(PROJECT_ROOT / "outputs" / "test_baseline.json")]), 0)
        self.assertEqual(main(["incremental-demo", "--case-dir", str(INC_DIR),
                              "--out", str(PROJECT_ROOT / "outputs" / "test_inc.json")]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

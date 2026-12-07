"""换热分片回收内核的单元/验收测试（仅标准库 unittest，亦可被 pytest 收集）。"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from heat_reclaim.catalog import normalize_catalog  # noqa: E402
from heat_reclaim.cli import main as cli_main  # noqa: E402
from heat_reclaim.closure import build_protection  # noqa: E402
from heat_reclaim.expiry import evaluate_expiry  # noqa: E402
from heat_reclaim.generator import generate_all  # noqa: E402
from heat_reclaim.incremental import reports_equivalent  # noqa: E402
from heat_reclaim.integrity import check_integrity  # noqa: E402
from heat_reclaim.ledger import DecisionLedger  # noqa: E402
from heat_reclaim.pipeline import run_pipeline  # noqa: E402
from heat_reclaim.reclaim import build_reclaim_plan  # noqa: E402
from heat_reclaim.verify import run_verify  # noqa: E402


def row(session, index, size, when, station="ST-X", report_id=None):
    data = {
        "report_id": report_id or f"R-{session}-{index}-{when}",
        "session_id": session,
        "shard_index": index,
        "bytes": size,
        "logical_time": when,
        "station_id": station,
    }
    return data


class CatalogTests(unittest.TestCase):
    def test_dedup_keeps_latest_and_counts_overwrites(self):
        reports = [
            row("S1", 0, 100, "2026-10-01T00:00:00Z", report_id="A"),
            row("S1", 0, 120, "2026-10-01T02:00:00Z", report_id="B"),
            row("S1", 0, 150, "2026-10-01T01:00:00Z", report_id="C"),  # 乱序：时间较早
            row("S1", 1, 200, "2026-10-01T03:00:00Z"),
        ]
        catalog = normalize_catalog(reports)
        shard = catalog.shards["S1#p000"]
        self.assertEqual(shard.bytes, 120)  # 最晚时刻 02:00 的 B 胜出
        self.assertEqual(shard.winner_report_id, "B")
        self.assertEqual(shard.report_count, 3)
        self.assertEqual(shard.overwrite_count, 2)
        session = catalog.sessions["S1"]
        self.assertEqual(session.total_overwrite_count, 2)
        self.assertEqual(session.last_active_at.isoformat(), "2026-10-01T03:00:00+00:00")
        self.assertEqual(session.total_bytes, 320)

    def test_same_timestamp_later_file_row_wins(self):
        reports = [
            row("S2", 0, 100, "2026-10-01T00:00:00Z", report_id="first"),
            row("S2", 0, 200, "2026-10-01T00:00:00Z", report_id="second"),
        ]
        catalog = normalize_catalog(reports)
        self.assertEqual(catalog.shards["S2#p000"].bytes, 200)
        self.assertEqual(catalog.shards["S2#p000"].winner_report_id, "second")


class ProtectionTests(unittest.TestCase):
    def _catalog(self):
        return normalize_catalog(
            [
                row("S-A", 0, 100, "2026-10-01T00:00:00Z"),
                row("S-A", 1, 100, "2026-10-01T01:00:00Z"),
                row("S-B", 0, 100, "2026-10-02T00:00:00Z"),
            ]
        )

    def test_transitive_object_closure_and_multi_source(self):
        catalog = self._catalog()
        objects = [
            {"object_id": "OBJ-LEAF", "references": ["S-A#p000"]},
            {"object_id": "OBJ-BUNDLE", "references": [], "composed_of": ["OBJ-LEAF"]},
        ]
        policies = {
            "rules": [
                {"policy_id": "POL-1", "version": "v3", "enabled": True,
                 "selector": {"session_prefix": "S-A"}},
                {"policy_id": "POL-OFF", "version": "v1", "enabled": False,
                 "selector": {"all_sessions": True}},
            ]
        }
        protection = build_protection(catalog, objects, policies)
        sources = protection.sources_of("S-A#p000")
        keys = {(s["kind"], s["source_id"], s.get("version")) for s in sources}
        self.assertIn(("object", "OBJ-LEAF", None), keys)
        self.assertIn(("object", "OBJ-BUNDLE", None), keys)  # 传递闭包
        self.assertIn(("policy", "POL-1", "v3"), keys)
        self.assertNotIn(("policy", "POL-OFF", "v1"), keys)  # 禁用规则不保护
        self.assertTrue(protection.is_protected("S-A#p001"))
        self.assertFalse(protection.is_protected("S-B#p000"))
        # 组合路径被记录
        self.assertEqual(protection.object_paths[("OBJ-BUNDLE", "S-A#p000")],
                         ["OBJ-BUNDLE", "OBJ-LEAF"])


class ExpiryAndReclaimTests(unittest.TestCase):
    def _build(self, cap=1000, as_of="2026-12-08T00:00:00Z", hours=720):
        reports = [
            row("OLD", 0, 100, "2026-10-01T00:00:00Z"),
            row("OLD", 1, 100, "2026-10-01T01:00:00Z"),
            row("KEEP", 0, 100, "2026-10-02T00:00:00Z"),
            row("FRESH", 0, 100, "2026-12-07T00:00:00Z"),
        ]
        catalog = normalize_catalog(reports)
        objects = [{"object_id": "OBJ-K", "references": ["KEEP#p000"]}]
        policies = {"rules": [
            {"policy_id": "POL-K", "version": "v1",
             "selector": {"session_ids": ["KEEP"]}},
        ]}
        capacity = {"as_of": as_of, "capacity_bytes": cap,
                    "default_retention_hours": hours}
        protection = build_protection(catalog, objects, policies)
        expiry = evaluate_expiry(catalog, policies, capacity, protection)
        plan = build_reclaim_plan(catalog, protection, expiry, capacity)
        return catalog, protection, expiry, plan

    def test_boundary_convention_and_blocked_session(self):
        # 默认评估时刻 2026-12-08：OLD 与 KEEP 都已超过 30 天窗口。
        catalog, protection, expiry, plan = self._build()
        self.assertIn("OLD", expiry.expired_session_ids)
        old = expiry.sessions["OLD"]
        self.assertEqual(old.disposition, "eligible_for_reclaim")
        # KEEP 过期但分片受对象+策略保护 -> 受阻标注。
        self.assertIn("KEEP", expiry.blocked_session_ids)
        keep = expiry.sessions["KEEP"]
        self.assertEqual(keep.disposition, "blocked_by_protection")
        self.assertEqual([b["shard_id"] for b in keep.blocked_shards], ["KEEP#p000"])
        self.assertEqual(plan.reclaim_ids, ["OLD#p000", "OLD#p001"])
        self.assertEqual(plan.decisions["KEEP#p000"]["reason_code"],
                         "RETAIN_MULTI_SOURCE_PROTECTED")
        self.assertEqual(plan.decisions["FRESH#p000"]["reason_code"],
                         "RETAIN_WITHIN_RETENTION_WINDOW")
        # 边界约定：OLD 最后活动 2026-10-01T01:00 + 720h = 2026-10-31T01:00；
        # as_of 恰好等于截止时刻 -> 判定过期（窗口届满）。
        _c, _p, expiry_eq, _plan = self._build(as_of="2026-10-31T01:00:00Z")
        self.assertIn("OLD", expiry_eq.expired_session_ids)
        # 提前 1 小时 -> 仍在窗口内。
        _c, _p, expiry_before, _plan = self._build(as_of="2026-10-31T00:00:00Z")
        self.assertNotIn("OLD", expiry_before.expired_session_ids)

    def test_capacity_gap_branch_and_partition(self):
        # 总占用 400；可回收 OLD 两个 = 200；回收后 200；上限 150 -> 缺口 50。
        _c, _p, _e, plan = self._build(cap=150)
        acc = plan.accounting
        self.assertEqual(acc["current_used_bytes"], 400)
        self.assertEqual(acc["reclaimable_bytes"], 200)
        self.assertEqual(acc["after_reclaim_used_bytes"], 200)
        self.assertEqual(acc["after_reclaim_gap_bytes"], 50)
        self.assertTrue(acc["gap_branch"])
        self.assertFalse(acc["compliant_after_full_reclaim"])
        # 剩余 200 = 对象+策略双保护 KEEP#p000(100) + 窗口内 FRESH#p000(100)。
        partition = plan.partition
        self.assertEqual(partition["protected_by_object_reference"]["bytes"], 100)
        self.assertEqual(partition["retained_within_window"]["bytes"], 100)
        # 容量达标最小前缀：需释放 400-150=250，OLD 两分片累计 200 不够 -> 全取。
        self.assertEqual(plan.targeted_shard_ids, ["OLD#p000", "OLD#p001"])

    def test_exact_capacity_boundary_is_compliant(self):
        _c, _p, _e, plan = self._build(cap=200)
        self.assertEqual(plan.accounting["after_reclaim_gap_bytes"], 0)
        self.assertTrue(plan.accounting["compliant_after_full_reclaim"])
        # required = used-cap = 200；旧→新前缀累计需 >=200 -> 两个分片。
        self.assertEqual(plan.targeted_shard_ids, ["OLD#p000", "OLD#p001"])


class IntegrityTests(unittest.TestCase):
    def test_conflict_locates_object_and_policy(self):
        catalog = normalize_catalog([
            row("S", 0, 100, "2026-10-01T00:00:00Z"),
        ])
        objects = [{"object_id": "OBJ-1", "references": ["S#p000"]}]
        policies = {"rules": [
            {"policy_id": "POL-1", "version": "v9", "selector": {"all_sessions": True}},
        ]}
        protection = build_protection(catalog, objects, policies)
        good = check_integrity(catalog, objects, protection, [])
        self.assertTrue(good["ok"])
        bad = check_integrity(catalog, objects, protection, ["S#p000"])
        self.assertFalse(bad["ok"])
        conflict = bad["conflicts"][0]
        self.assertEqual(conflict["shard_id"], "S#p000")
        self.assertIn("OBJ-1", conflict["object_sources"])
        self.assertIn({"policy_id": "POL-1", "version": "v9"}, conflict["policy_sources"])


class LedgerVersionTests(unittest.TestCase):
    def test_two_submissions_keep_distinct_versions(self):
        tmp = Path(tempfile.mkdtemp(prefix="hr-ledger-"))
        try:
            ledger = DecisionLedger(tmp / "ledger")
            decisions_v1 = {
                "S#p000": {
                    "shard_id": "S#p000", "session_id": "S", "shard_index": 0,
                    "bytes": 100, "last_active_at": "2026-10-01T00:00:00Z",
                    "decision": "reclaim", "reason_code": "RECLAIM_EXPIRED_UNPROTECTED",
                    "reason": "v1", "expired": True, "session_disposition": "eligible_for_reclaim",
                    "retention_deadline": "2026-10-31T00:00:00Z", "expiry_basis": "b",
                    "protected": False, "protection_sources": [],
                    "overwrite_count": 0, "report_count": 1,
                }
            }
            ledger.append_run(run_id="r1", recorded_at="2026-12-08T00:00:00Z",
                               input_dir="in1", input_fingerprints={},
                               capacity_account={"capacity_bytes": 1}, decisions=decisions_v1)
            decisions_v2 = dict(decisions_v1)
            decisions_v2["S#p000"] = {**decisions_v1["S#p000"],
                                      "decision": "retain",
                                      "reason_code": "RETAIN_WITHIN_RETENTION_WINDOW",
                                      "last_active_at": "2026-12-07T20:00:00Z"}
            ledger.append_run(run_id="r2", recorded_at="2026-12-08T01:00:00Z",
                               input_dir="in2", input_fingerprints={},
                               capacity_account={"capacity_bytes": 1}, decisions=decisions_v2)
            versions = ledger.shard_versions("S#p000")
            self.assertEqual([v["record_version"] for v in versions], [1, 2])
            self.assertEqual([v["decision"] for v in versions], ["reclaim", "retain"])
            history = json.loads((tmp / "ledger" / "shard_history.json").read_text())
            self.assertEqual(len(history["shards"]["S#p000"]["versions"]), 2)
            latest = json.loads((tmp / "ledger" / "latest_decisions.json").read_text())
            self.assertEqual(latest["decisions"]["S#p000"]["decision"], "retain")
            session_events = ledger.session_events("S")
            self.assertEqual(len(session_events), 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class GeneratorAcceptanceTests(unittest.TestCase):
    def test_full_verify_on_generated_tmp_dataset(self):
        tmp = Path(tempfile.mkdtemp(prefix="hr-accept-"))
        try:
            data_dir = tmp / "data"
            manifest = generate_all(data_dir, seed=20261208)
            self.assertEqual(manifest["main_baseline_summary"]["shard_count"], 28)
            report = run_verify(
                data_dir, tmp / "work", tmp / "verify_report.json"
            )
            self.assertTrue(report["overall_pass"], msg=json.dumps(report["failures"], ensure_ascii=False, indent=2))
            self.assertEqual(report["checks_passed"], report["checks_total"])
            self.assertGreaterEqual(report["checks_total"], 32)
            self.assertTrue(report["policy_evolution"]["all_consistent"])
            self.assertTrue(report["resubmit"]["history_preserved"])
            self.assertTrue(report["fault_injection"]["mismatch_locator"]["capability_demonstrated"])
            self.assertTrue(report["fault_injection"]["conflict_locator"]["capability_demonstrated"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cli_run_on_generated_sample(self):
        tmp = Path(tempfile.mkdtemp(prefix="hr-cli-"))
        try:
            data_dir = tmp / "data"
            generate_all(data_dir)
            code = cli_main(["run", "--input", str(data_dir / "sample"),
                             "--output", str(tmp / "out"), "--run-id", "cli-test"])
            self.assertEqual(code, 0)
            self.assertTrue((tmp / "out" / "run_report.json").is_file())
            self.assertTrue((tmp / "out" / "ledger" / "shard_decision_events.jsonl").is_file())
            code_verify = cli_main(["verify", "--data-dir", str(data_dir),
                                   "--work-dir", str(tmp / "vw"),
                                   "--report", str(tmp / "v.json")])
            self.assertEqual(code_verify, 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cli_incremental_state_matches_full_recompute(self):
        tmp = Path(tempfile.mkdtemp(prefix="hr-inc-cli-"))
        try:
            data_dir = tmp / "data"
            generate_all(data_dir)
            self.assertEqual(
                cli_main(["run", "--input", str(data_dir / "policy_evolution" / "v1"),
                          "--output", str(tmp / "v1"), "--run-id", "t-v1"]),
                0,
            )
            self.assertEqual(
                cli_main(["run", "--input", str(data_dir / "policy_evolution" / "v2"),
                          "--output", str(tmp / "v2-inc"), "--run-id", "t-v2-inc",
                          "--incremental-state",
                          str(tmp / "v1" / "state" / "analysis_state.json")]),
                0,
            )
            self.assertEqual(
                cli_main(["run", "--input", str(data_dir / "policy_evolution" / "v2"),
                          "--output", str(tmp / "v2-full"), "--run-id", "t-v2-full"]),
                0,
            )
            inc_info = json.loads((tmp / "v2-inc" / "incremental_report.json").read_text())
            self.assertEqual(inc_info["mode"], "policy_delta")
            self.assertEqual((inc_info["recomputed_count"], inc_info["reused_count"]), (17, 11))
            inc_report = json.loads((tmp / "v2-inc" / "run_report.json").read_text())
            full_report = json.loads((tmp / "v2-full" / "run_report.json").read_text())
            equivalence = reports_equivalent(inc_report, full_report)
            self.assertTrue(equivalence["match"], msg=equivalence["mismatches"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

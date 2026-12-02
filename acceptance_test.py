#!/usr/bin/env python3
"""验收测试：手工推导逐段核对 + 增量字节稳定性 + 旧快照回读 + 错误码。

直接复用生成器在内存中构造场景，再通过子进程跑 CLI 验证退出码；
全部仅依赖标准库。运行: python3 acceptance_test.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from generate_samples import (
    boundary_scenario,
    handcrafted_base,
    mutation_one,
    mutation_two,
    replica_rules_scenario,
    rng_advanced,
    rng_scenario,
    build_payload,
    write_scenario,
)
from walrecycle.engine import decide
from walrecycle.loader import build_coverage, validate
from walrecycle.snapshots import scenario_file_fingerprints


def run_scenario(payload):
    scenario = validate(
        {
            "wal_segments": payload["wal_segments.json"],
            "checkpoints": payload["checkpoints.json"],
            "replicas": payload["replicas.json"],
            "recovery_window": payload["recovery_window.json"],
            "manifest": payload["manifest.json"],
        }
    )
    return scenario, decide(scenario, {name: "test" for name in payload})


class HandcraftedDerivationTest(unittest.TestCase):
    def setUp(self):
        self.scenario, self.decision = run_scenario(build_payload(*handcrafted_base(), "t"))
        self.by_segno = {e["segno"]: e for e in self.decision["entries"]}

    def test_safe_redo_minimum(self):
        # min(checkpoint 5500, west-lag 2500, north 6000, window 4500) = 2500
        self.assertEqual(self.decision["safe_redo_lsn"], 2500)
        self.assertEqual(self.decision["safe_redo_winner"]["name"], "west-lag")
        self.assertEqual(self.decision["earliest_truncatable_segno"], 1)
        self.assertEqual(self.decision["reclaim_segnos"], [1])

    def test_replica_participation_rules(self):
        status = {r["name"]: r for r in self.decision["resolved_replicas"]}
        self.assertEqual(status["north-ro"]["rule"], "RP-1")
        self.assertEqual(status["west-lag"]["rule"], "RP-1")
        self.assertEqual(status["south-silent"]["status"], "excluded")
        self.assertEqual(status["south-silent"]["rule"], "RP-4")
        self.assertIsNone(status["south-silent"]["hold_lsn"])

    def test_per_segment_reasons(self):
        entries = self.by_segno
        self.assertEqual(entries[1]["decision"], "reclaim")
        self.assertIsNone(entries[1]["primary_reason"])

        self.assertEqual(entries[2]["primary_reason"], "REPLICA_LAG")
        self.assertEqual(entries[2]["all_hit_reasons"][0]["reason"], "REPLICA_LAG")

        # ARCHIVE_MISSING 优先级高于 REPLICA_LAG
        self.assertEqual(entries[3]["primary_reason"], "ARCHIVE_MISSING")
        self.assertEqual(
            [h["reason"] for h in entries[3]["all_hit_reasons"]],
            ["ARCHIVE_MISSING", "REPLICA_LAG"],
        )

        self.assertEqual(entries[4]["primary_reason"], "REPLICA_LAG")
        self.assertEqual(
            [h["reason"] for h in entries[4]["all_hit_reasons"]],
            ["REPLICA_LAG", "WINDOW_NOT_COVERED"],
        )
        self.assertEqual(
            [h["reason"] for h in entries[5]["all_hit_reasons"]],
            ["REPLICA_LAG", "WINDOW_NOT_COVERED", "CHECKPOINT_REDO"],
        )

    def test_coverage_anomalies(self):
        coverage = build_coverage(self.scenario["segments"])
        self.assertEqual(coverage["chain_breaks"][0]["missing_segnos"], [8, 9])
        self.assertEqual(coverage["lsn_holes"][0]["missing_lsn_from"], 8000)
        self.assertEqual(coverage["lsn_holes"][0]["missing_lsn_to"], 8999)

    def test_cross_check_matches(self):
        self.assertTrue(self.decision["cross_check"]["matched"])
        self.assertEqual(self.decision["cross_check"]["reclaim_intervals"], [(1000, 2499)])


class BoundaryRulesTest(unittest.TestCase):
    def setUp(self):
        _, self.decision = run_scenario(build_payload(*boundary_scenario(), "t"))
        self.by_segno = {e["segno"]: e for e in self.decision["entries"]}

    def test_equality_boundaries(self):
        # M=200=window=seg2 起点；seg1 回收，其余保留
        self.assertEqual(self.decision["safe_redo_lsn"], 200)
        self.assertEqual(self.decision["reclaim_segnos"], [1])
        seg2 = self.by_segno[2]
        self.assertIn("BR-1a", seg2["boundary_rules"])
        self.assertIn("BR-4", seg2["applied_rules"])
        self.assertEqual(seg2["primary_reason"], "REPLICA_LAG")
        seg3 = self.by_segno[3]
        self.assertIn("BR-2", seg3["boundary_rules"])
        self.assertEqual(seg3["primary_reason"], "REPLICA_LAG")

    def test_deterministic_repeat(self):
        _, again = run_scenario(build_payload(*boundary_scenario(), "t"))
        self.assertEqual(
            json.dumps(self.decision["entries"], sort_keys=True),
            json.dumps(again["entries"], sort_keys=True),
        )


class RngScenarioTest(unittest.TestCase):
    def test_rng_base_and_advanced(self):
        import random
        base = rng_scenario(random.Random(20261203))
        _, decision = run_scenario(build_payload(*base, "t"))
        self.assertEqual(decision["safe_redo_lsn"], 45000)
        self.assertEqual(decision["reclaim_segnos"], [1, 2, 3])

        _, advanced = run_scenario(build_payload(*rng_advanced(*base), "t"))
        self.assertEqual(advanced["safe_redo_lsn"], 65000)
        self.assertEqual(advanced["reclaim_segnos"], [1, 2, 3, 4, 5])
        # RP-4 副本始终不参与
        self.assertTrue(
            all(
                r["rule"] != "RP-4" or r["status"] == "excluded"
                for r in advanced["resolved_replicas"]
            )
        )


class ReplicaAvailabilityTest(unittest.TestCase):
    def test_rp2_and_rp3_participation(self):
        _, decision = run_scenario(build_payload(*replica_rules_scenario(), "t"))
        status = {r["name"]: r for r in decision["resolved_replicas"]}
        self.assertEqual(status["slot-only"]["rule"], "RP-2")
        self.assertEqual(status["slot-only"]["hold_lsn"], 1800)
        self.assertEqual(status["slot-no-restart"]["rule"], "RP-3")
        self.assertEqual(status["slot-no-restart"]["hold_lsn"], 500)
        # RP-3 把 M 压到最早段起点，任何段都不可回收
        self.assertEqual(decision["safe_redo_lsn"], 500)
        self.assertEqual(decision["reclaim_segnos"], [])
        self.assertIsNone(decision["earliest_truncatable_segno"])


class IncrementalCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="walrecycle_acc_")
        self.data = os.path.join(self.tmp, "data")
        self.out = os.path.join(self.tmp, "out")
        base = handcrafted_base()
        write_scenario(self.data, "s0", build_payload(*base, "base"))
        write_scenario(self.data, "s1", build_payload(*mutation_one(*base), "m1"))
        write_scenario(self.data, "s2", build_payload(*mutation_two(*mutation_one(*base)), "m2"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "walrecycle.cli", *args],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True,
            text=True,
        )

    def test_incremental_byte_stability_and_readback(self):
        r0 = self._cli("judge", "--scenario", f"{self.data}/s0", "--output", self.out, "--mode", "full")
        self.assertEqual(r0.returncode, 0, r0.stderr)
        r1 = self._cli("judge", "--scenario", f"{self.data}/s1", "--output", self.out, "--mode", "incremental")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = self._cli("judge", "--scenario", f"{self.data}/s2", "--output", self.out, "--mode", "incremental")
        self.assertEqual(r2.returncode, 0, r2.stderr)

        def entries(version):
            path = os.path.join(self.out, version, "entries.jsonl")
            with open(path, "rb") as handle:
                return {json.loads(line)["segno"]: line for line in handle}

        v1, v2, v3 = entries("v001"), entries("v002"), entries("v003")
        # 未受影响段逐字节不变
        for segno in (1, 2, 4, 5, 6, 7, 10):
            self.assertEqual(v1[segno], v2[segno], f"v001/v002 seg{segno} 字节漂移")
        for segno in (1, 5, 6, 7, 10):
            self.assertEqual(v1[segno], v3[segno], f"v001/v003 seg{segno} 字节漂移")
        # 受影响段确实变化
        self.assertNotEqual(v2[3], v1[3])
        self.assertNotEqual(v3[2], v2[2])

        with open(os.path.join(self.out, "v002", "incremental_diff.json"), encoding="utf-8") as handle:
            diff2 = json.load(handle)
        self.assertEqual([a["segno"] for a in diff2["affected"]], [3])
        with open(os.path.join(self.out, "v003", "incremental_diff.json"), encoding="utf-8") as handle:
            diff3 = json.load(handle)
        self.assertEqual(
            [(a["segno"], a["new_decision"]) for a in diff3["affected"]],
            [(2, "reclaim"), (3, "reclaim"), (4, "retain")],
        )

        # 旧快照保留且可回读，依据旧位点的条目被标出
        self.assertTrue(os.path.isfile(os.path.join(self.out, "v001", "entries.jsonl")))
        rb = self._cli("readback", "--output", self.out, "--version", "v001",
                       "--scenario", f"{self.data}/s2")
        self.assertEqual(rb.returncode, 0, rb.stderr)
        with open(os.path.join(self.out, "v001", "readback.json"), encoding="utf-8") as handle:
            mark = json.load(handle)
        self.assertEqual(mark["header_basis_status"], "basis_stale")
        self.assertTrue(all(m["basis_status"] == "basis_stale" for m in mark["entry_marks"]))

    def test_validation_exit_codes(self):
        cases = {
            "e1001": 11,
            "e1002": 12,
            "e1003": 13,
            "e1004": 14,
        }
        source_root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
        for suffix, expected_code in cases.items():
            scenario = os.path.join(source_root, f"malformed_{suffix}_*")
            # 生成器目录名完整匹配
            import glob
            match = glob.glob(scenario)
            self.assertEqual(len(match), 1)
            out_dir = os.path.join(self.tmp, f"mal_{suffix}")
            proc = self._cli("judge", "--scenario", match[0], "--output", out_dir, "--mode", "full")
            self.assertEqual(proc.returncode, expected_code)
            with open(os.path.join(out_dir, "validation_error.json"), encoding="utf-8") as handle:
                report = json.load(handle)
            self.assertTrue(report["errors"][0]["code"].startswith("E"))
            self.assertIn("禁止", report["reclaim_conclusion"])
            self.assertFalse(os.path.isdir(os.path.join(out_dir, "v001")))

            # 多错误同时命中：全部上报，退出码按 ERROR_REPORT_ORDER 取最高优先级
            multi_glob = glob.glob(os.path.join(source_root, "malformed_multi_*"))
            self.assertEqual(len(multi_glob), 1)
            multi_out = os.path.join(self.tmp, "mal_multi")
            proc = self._cli("judge", "--scenario", multi_glob[0], "--output", multi_out, "--mode", "full")
            self.assertEqual(proc.returncode, 11)
            with open(os.path.join(multi_out, "validation_error.json"), encoding="utf-8") as handle:
                multi_report = json.load(handle)
            codes = {err["code"] for err in multi_report["errors"]}
            self.assertEqual(codes, {"E1001", "E1004"})
            self.assertFalse(os.path.isdir(os.path.join(multi_out, "v001")))


class FingerprintTest(unittest.TestCase):
    def test_input_fingerprints_change_only_for_mutated_file(self):
        tmp = tempfile.mkdtemp(prefix="walrecycle_fp_")
        try:
            base = handcrafted_base()
            write_scenario(tmp, "a", build_payload(*base, "t"))
            fp0 = scenario_file_fingerprints(tmp + "/a")
            write_scenario(tmp, "b", build_payload(*mutation_one(*base), "t"))
            fp1 = scenario_file_fingerprints(tmp + "/b")
            self.assertNotEqual(fp0["wal_segments.json"], fp1["wal_segments.json"])
            self.assertEqual(fp0["replicas.json"], fp1["replicas.json"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

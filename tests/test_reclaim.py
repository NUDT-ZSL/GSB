import json
import unittest

from reclaim import analyze, db, execute, ingest, ledger, plan, verify


def normal_payload():
    return {
        "config": {"reclaim_threshold_ratio": "0.20", "batch_limit": "2"},
        "volumes": [
            {"volume_id": "vol-a", "logical_blocks": 16, "block_size": 64,
             "metadata_reserved": 1, "declared_mapped_blocks": 5},
            {"volume_id": "vol-b", "logical_blocks": 8, "block_size": 64,
             "metadata_reserved": 1, "declared_mapped_blocks": 5},
        ],
        "physical_blocks": (
            [{"volume_id": "vol-a", "phys_addr": p,
              "content": "zero" if p == 102 else "auto"} for p in range(100, 110)]
            + [{"volume_id": "vol-b", "phys_addr": p} for p in range(200, 206)]
        ),
        "block_map": (
            [{"volume_id": "vol-a", "logical_addr": la, "phys_addr": pa}
             for la, pa in [(0, 100), (1, 101), (2, 102), (5, 105), (8, 108)]]
            + [{"volume_id": "vol-b", "logical_addr": la, "phys_addr": 200 + la}
               for la in range(5)]
        ),
        "snapshots": [
            {"snapshot_id": "snap-a1", "volume_id": "vol-a",
             "created_at": "2024-06-01"},
            {"snapshot_id": "snap-a2", "volume_id": "vol-a",
             "created_at": "2024-09-01"},
        ],
        "snapshot_refs": [
            {"snapshot_id": "snap-a1", "logical_addr": 1, "phys_addr": 101},
            {"snapshot_id": "snap-a1", "logical_addr": 3, "phys_addr": 103},
            {"snapshot_id": "snap-a1", "logical_addr": 5, "phys_addr": 105},
            {"snapshot_id": "snap-a2", "logical_addr": 1, "phys_addr": 101},
            {"snapshot_id": "snap-a2", "logical_addr": 4, "phys_addr": 104},
        ],
    }


def anomaly_payload():
    return {
        "config": {"reclaim_threshold_ratio": "0.20", "batch_limit": "2"},
        "volumes": [
            {"volume_id": "vol-c", "logical_blocks": 8, "block_size": 64,
             "metadata_reserved": 1, "declared_mapped_blocks": 5},
            {"volume_id": "vol-d", "logical_blocks": 8, "block_size": 64,
             "metadata_reserved": 1},
        ],
        "physical_blocks": (
            [{"volume_id": "vol-c", "phys_addr": p} for p in range(300, 305)]
            + [{"volume_id": "vol-d", "phys_addr": p} for p in range(400, 406)]
        ),
        "block_map": [
            {"volume_id": "vol-c", "logical_addr": 0, "phys_addr": 300},
            {"volume_id": "vol-c", "logical_addr": 1, "phys_addr": 301},
            {"volume_id": "vol-c", "logical_addr": 2, "phys_addr": 301},
            {"volume_id": "vol-c", "logical_addr": 9, "phys_addr": 302},
            {"volume_id": "vol-d", "logical_addr": 0, "phys_addr": 400},
            {"volume_id": "vol-d", "logical_addr": 1, "phys_addr": 401},
            {"volume_id": "vol-d", "logical_addr": 2, "phys_addr": 402},
        ],
        "snapshots": [
            {"snapshot_id": "snap-c1", "volume_id": "vol-c",
             "created_at": "2024-06-01"},
        ],
        "snapshot_refs": [
            {"snapshot_id": "snap-c1", "logical_addr": 1, "phys_addr": 301},
            {"snapshot_id": "snap-c1", "logical_addr": 2, "phys_addr": 399},
        ],
    }


def quiet(_msg):
    pass


class ReclaimTestBase(unittest.TestCase):
    payload_factory = staticmethod(normal_payload)

    def setUp(self):
        self.conn = db.connect(":memory:")
        db.init_schema(self.conn)
        self.diagnostics = ingest.load_payload(self.conn, self.payload_factory())

    def tearDown(self):
        self.conn.close()


class TestClassification(ReclaimTestBase):
    def test_logical_three_states(self):
        m = analyze.volume_metrics(self.conn, "vol-a")
        self.assertEqual(m["reserved_logical"], [0])
        self.assertEqual(m["mapped_logical"], [0, 1, 2, 5, 8])
        self.assertEqual(m["hole_logical"],
                         [3, 4, 6, 7, 9, 10, 11, 12, 13, 14, 15])

    def test_declared_count_mismatch_is_diagnosed(self):
        payload = normal_payload()
        payload["volumes"][0]["declared_mapped_blocks"] = 99
        conn = db.connect(":memory:")
        db.init_schema(conn)
        diags = ingest.load_payload(conn, payload)
        conn.close()
        codes = [d["code"] for d in diags if d["volume_id"] == "vol-a"]
        self.assertIn("MAPPED_COUNT_MISMATCH", codes)

    def test_refcount_reasons_and_sources(self):
        refs = analyze.physical_refs(self.conn, "vol-a")
        self.assertEqual(refs[101], ["volume:L1", "snap-a1:L1", "snap-a2:L1"])
        self.assertEqual(refs[103], ["snap-a1:L3"])
        m = analyze.volume_metrics(self.conn, "vol-a")
        self.assertEqual(sorted(b["phys_addr"] for b in m["reclaimable"]),
                         [106, 107, 109])
        self.assertEqual(len(m["protected"]), 7)
        for block in m["protected"]:
            self.assertTrue(block["sources"])

    def test_zero_mapped_vs_unmapped_holes(self):
        m = analyze.volume_metrics(self.conn, "vol-a")
        self.assertEqual(m["mapped_zero_logical"], [2])
        self.assertEqual(m["effective_blocks"], [101, 105, 108])
        self.assertEqual(m["allocated_blocks"], 10)
        self.assertAlmostEqual(m["hole_ratio"], 0.3)


class TestPlan(ReclaimTestBase):
    def test_batches_sorted_chunked_no_duplicates(self):
        summary = plan.make_plan(self.conn, out=quiet)
        vol_a = [s for s in summary if s["volume_id"] == "vol-a"][0]
        chunks = [b["phys_addrs"] for b in vol_a["batches"]]
        self.assertEqual(chunks, [[106, 107], [109]])
        flat = [p for chunk in chunks for p in chunk]
        self.assertEqual(len(flat), len(set(flat)))
        for chunk in chunks:
            self.assertEqual(chunk, sorted(chunk))
        self.assertEqual(vol_a["batches"][0]["bytes"], 128)

    def test_below_threshold_volume_not_planned(self):
        summary = plan.make_plan(self.conn, out=quiet)
        self.assertNotIn("vol-b", [s["volume_id"] for s in summary])

    def test_replan_is_idempotent(self):
        plan.make_plan(self.conn, out=quiet)
        plan.make_plan(self.conn, out=quiet)
        chunks = [[r["phys_addr"] for r in self.conn.execute(
            "SELECT phys_addr FROM batch_blocks WHERE batch_id = ?"
            " ORDER BY phys_addr", (row["batch_id"],))]
            for row in self.conn.execute(
                "SELECT batch_id FROM batches ORDER BY batch_id")]
        self.assertEqual(chunks, [[106, 107], [109]])


class TestExecuteReplay(ReclaimTestBase):
    def test_execute_all_then_consistent(self):
        plan.make_plan(self.conn, out=quiet)
        execute.execute(self.conn, out=quiet)
        self.assertEqual(execute.check_consistency(self.conn), [])
        rows = self.conn.execute(
            "SELECT DISTINCT phys_addr FROM reclaim_log"
            " WHERE volume_id = 'vol-a'").fetchall()
        self.assertEqual(sorted(r["phys_addr"] for r in rows), [106, 107, 109])
        vol = self.conn.execute(
            "SELECT reclaimed_total FROM volumes WHERE volume_id = 'vol-a'"
        ).fetchone()
        self.assertEqual(vol["reclaimed_total"], 3)

    def test_crash_then_replay_converges(self):
        plan.make_plan(self.conn, out=quiet)
        with self.assertRaises(execute.SimulatedCrash):
            execute.execute(self.conn, crash_after=1, out=quiet)
        stuck = self.conn.execute(
            "SELECT status FROM batches ORDER BY batch_id").fetchall()
        self.assertEqual([s["status"] for s in stuck], ["done", "executing"])
        problems = execute.replay(self.conn, out=quiet)
        self.assertEqual(problems, [])
        statuses = [r["status"] for r in self.conn.execute(
            "SELECT status FROM batches ORDER BY batch_id")]
        self.assertEqual(statuses, ["done", "done"])
        self.assertEqual(execute.check_consistency(self.conn), [])
        count = self.conn.execute("SELECT COUNT(*) AS n FROM reclaim_log").fetchone()
        self.assertEqual(count["n"], 3)
        execute.replay(self.conn, out=quiet)
        count = self.conn.execute("SELECT COUNT(*) AS n FROM reclaim_log").fetchone()
        self.assertEqual(count["n"], 3)

    def test_reclaim_only_unrefereced_blocks(self):
        plan.make_plan(self.conn, out=quiet)
        execute.execute(self.conn, out=quiet)
        for row in self.conn.execute(
                "SELECT phys_addr FROM physical_blocks"
                " WHERE volume_id = 'vol-a' AND state = 'reclaimed'"):
            refs = analyze.physical_refs(self.conn, "vol-a").get(row["phys_addr"])
            self.assertIsNone(refs)


class TestVerify(ReclaimTestBase):
    def test_verify_passes_after_full_reclaim(self):
        plan.make_plan(self.conn, out=quiet)
        execute.execute(self.conn, out=quiet)
        self.assertTrue(verify.verify(self.conn, out=quiet))
        fails = self.conn.execute(
            "SELECT COUNT(*) AS n FROM verify_report WHERE status = 'FAIL'"
        ).fetchone()
        self.assertEqual(fails["n"], 0)

    def test_verify_passes_after_crash_and_replay(self):
        plan.make_plan(self.conn, out=quiet)
        with self.assertRaises(execute.SimulatedCrash):
            execute.execute(self.conn, crash_after=0, out=quiet)
        execute.replay(self.conn, out=quiet)
        self.assertTrue(verify.verify(self.conn, out=quiet))


class TestLedger(ReclaimTestBase):
    def test_ledger_matches_independent_recompute(self):
        plan.make_plan(self.conn, out=quiet)
        execute.execute(self.conn, out=quiet)
        result = ledger.build_ledger(self.conn)
        self.assertEqual(result["independent_recompute"]["status"], "PASS")
        section = result["volumes"]["vol-a"]
        self.assertEqual(section["allocated_before_blocks"], 10)
        self.assertEqual(section["allocated_after_blocks"], 7)
        self.assertEqual(section["reclaimed_blocks"], [106, 107, 109])
        self.assertEqual([b["blocks"] for b in section["batches"]], [2, 1])
        self.assertEqual(section["effective_used_blocks"], 3)
        stats = {s["snapshot_id"]: s for s in section["snapshot_stats"]}
        self.assertEqual(stats["snap-a1"]["refs"], 3)
        self.assertEqual(stats["snap-a2"]["distinct_blocks"], 2)
        protected = {b["phys_addr"] for b in section["protected_blocks"]}
        self.assertEqual(protected, {100, 101, 102, 103, 104, 105, 108})


class TestAnomalies(ReclaimTestBase):
    payload_factory = staticmethod(anomaly_payload)

    def test_per_item_diagnostics(self):
        codes = {d["code"] for d in self.diagnostics}
        self.assertIn("DUPLICATE_MAPPING", codes)
        self.assertIn("LOGICAL_OUT_OF_RANGE", codes)
        self.assertIn("MAPPED_COUNT_MISMATCH", codes)
        self.assertIn("UNKNOWN_PHYSICAL_SNAPSHOT", codes)
        for diag in self.diagnostics:
            self.assertTrue(diag["detail"])

    def test_anomalous_volume_excluded_from_plan(self):
        summary = plan.make_plan(self.conn, out=quiet)
        planned = {s["volume_id"] for s in summary}
        self.assertNotIn("vol-c", planned)
        self.assertIn("vol-d", planned)
        execute.execute(self.conn, out=quiet)
        reclaimed_c = self.conn.execute(
            "SELECT COUNT(*) AS n FROM physical_blocks"
            " WHERE volume_id = 'vol-c' AND state = 'reclaimed'").fetchone()
        self.assertEqual(reclaimed_c["n"], 0)
        reclaimed_d = self.conn.execute(
            "SELECT COUNT(*) AS n FROM physical_blocks"
            " WHERE volume_id = 'vol-d' AND state = 'reclaimed'").fetchone()
        self.assertEqual(reclaimed_d["n"], 3)

    def test_verify_flags_broken_snapshot_ref(self):
        self.assertFalse(verify.verify(self.conn, out=quiet))
        fails = [tuple(r) for r in self.conn.execute(
            "SELECT category, item FROM verify_report WHERE status = 'FAIL'")]
        self.assertIn(("snapshot_readable", "snap-c1:L2"), fails)


if __name__ == "__main__":
    unittest.main()

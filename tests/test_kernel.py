import os
import tempfile
import unittest

from dns_kernel.compare import compare_reports
from dns_kernel.engine import (
    SnapshotError,
    _open,
    compute_state_digest,
    run_sample,
    sample_digest,
    verify_database,
)
from dns_kernel.generator import generate_sample
from dns_kernel.reference import reference_report


class KernelAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.sample = generate_sample(1011)

    def tearDown(self):
        self.tempdir.cleanup()

    def db_path(self, name):
        return os.path.join(self.tempdir.name, name)

    def find_query(self, report, query_id):
        return next(item for item in report["queries"] if item["query_id"] == query_id)

    def find_entry(self, report, origin_query_id):
        return next(
            item
            for item in report["cache_entries"]
            if item["origin_query_id"] == origin_query_id
        )

    def test_generator_is_deterministic(self):
        first = generate_sample(1011)
        second = generate_sample(1011)
        self.assertEqual(first, second)
        self.assertEqual(first["meta"]["sample_digest"], sample_digest(first))
        other = generate_sample(1012)
        published = [
            (item["qname"], item["qtype"], item["t"])
            for item in first["queries"]
        ]
        other_published = [
            (item["qname"], item["qtype"], item["t"])
            for item in other["queries"]
        ]
        self.assertEqual(published, other_published)
        self.assertNotEqual(
            [item["t"] for item in first["health_samples"]],
            [item["t"] for item in other["health_samples"]],
        )

    def test_reference_matches_every_query_and_entry(self):
        report = run_sample(
            self.sample, self.db_path("full.sqlite3"), fresh=True
        )
        reference = reference_report(self.sample)
        comparison = compare_reports(report, reference)
        self.assertTrue(comparison["ok"], comparison["differences"])
        self.assertEqual(comparison["checked"]["queries"], 25)
        self.assertEqual(comparison["checked"]["entries"], 13)

    def test_nxdomain_fallback_and_nodata_type_isolation(self):
        report = run_sample(
            self.sample, self.db_path("hits.sqlite3"), fresh=True
        )
        q2 = self.find_query(report, "Q0002")
        self.assertEqual(q2["status"], "negative_hit")
        self.assertEqual(q2["hit_kind"], "nxdomain")
        self.assertEqual(q2["hit_basis"], "nxdomain_fallback")
        q4 = self.find_query(report, "Q0004")
        self.assertEqual(q4["status"], "negative_hit")
        self.assertEqual(q4["hit_kind"], "nodata")
        self.assertEqual(q4["hit_basis"], "exact")
        q5 = self.find_query(report, "Q0005")
        self.assertEqual(q5["status"], "rechecked")
        self.assertEqual(q5["recheck_reason"], "no_entry")

    def test_negative_ttl_minimum_and_soa_reappraisal(self):
        report = run_sample(
            self.sample, self.db_path("ttl.sqlite3"), fresh=True
        )
        q1 = self.find_query(report, "Q0001")
        self.assertEqual(q1["rationale"]["archive"]["ttl_ms"], 30000)
        self.assertEqual(q1["rationale"]["archive"]["expires_at"], 31000)
        self.assertEqual(
            q1["rationale"]["archive"]["ttl_rule"],
            "min(soa.minimum, soa.authority_ttl)",
        )
        decisions = {
            item["origin_query_id"]: item["decision"]
            for item in [
                dict(
                    item,
                    origin_query_id=next(
                        entry["origin_query_id"]
                        for entry in report["cache_entries"]
                        if entry["id"] == item["entry_id"]
                    ),
                )
                for item in report["soa_reappraisals"]
            ]
        }
        self.assertEqual(decisions["Q0001"], "invalidated")
        self.assertEqual(decisions["Q0003"], "invalidated")
        self.assertEqual(decisions["Q0005"], "invalidated")
        reappraisals = report["soa_reappraisals"]
        decisions_all = [item["decision"] for item in reappraisals]
        self.assertIn("shortened", decisions_all)
        self.assertIn("invalidated", decisions_all)
        q14 = self.find_query(report, "Q0014")
        self.assertEqual(q14["recheck_reason"], "soa_changed_invalidated")
        self.assertEqual(q14["expires_at"], 26000)
        q16 = self.find_query(report, "Q0016")
        self.assertEqual(q16["hit_basis"], "nxdomain_fallback")
        q19 = self.find_query(report, "Q0019")
        self.assertEqual(q19["recheck_reason"], "expired")

    def test_upstream_removal_recovery_and_switch(self):
        report = run_sample(
            self.sample, self.db_path("upstream.sqlite3"), fresh=True
        )
        q8 = self.find_query(report, "Q0008")
        self.assertEqual(q8["selected_upstream"], "upstream-west")
        q19 = self.find_query(report, "Q0019")
        self.assertEqual(q19["selected_upstream"], "upstream-east")
        self.assertTrue(q19["upstream_switched"])
        events = [
            item["event_type"] for item in report["health_events"]
        ]
        self.assertEqual(events, ["removed", "recovered"])
        self.assertEqual(report["totals"]["upstream_removals"], 1)
        self.assertEqual(report["totals"]["upstream_recoveries"], 1)
        states = {
            item["upstream_id"]: item for item in report["upstream_states"]
        }
        self.assertTrue(states["upstream-east"]["healthy"])
        self.assertEqual(states["upstream-east"]["consecutive_failures"], 0)
        self.assertEqual(states["upstream-east"]["consecutive_successes"], 2)

    def test_restart_continues_persisted_state(self):
        resumed_db = self.db_path("resume.sqlite3")
        first = run_sample(
            self.sample, resumed_db, query_limit=10, fresh=True
        )
        self.assertEqual(len(first["queries"]), 10)
        self.assertIsNotNone(first["state_digest"])
        second = run_sample(self.sample, resumed_db, query_limit=100)
        self.assertEqual(len(second["queries"]), 25)
        one_shot = run_sample(
            self.sample, self.db_path("oneshot.sqlite3"), fresh=True
        )
        comparison = compare_reports(second, reference_report(self.sample))
        self.assertTrue(comparison["ok"], comparison["differences"])
        self.assertEqual(second["state_digest"], one_shot["state_digest"])

    def test_snapshot_digest_detects_replacement_or_tampering(self):
        db = self.db_path("sealed.sqlite3")
        run_sample(self.sample, db, fresh=True)
        conn = _open(db)
        try:
            verify_database(conn)
            good = compute_state_digest(conn)
            stored = conn.execute(
                "SELECT value FROM meta WHERE key='state_digest'"
            ).fetchone()[0]
            self.assertEqual(good, stored)
            report = run_sample(
                self.sample,
                db,
                expected_digest=stored,
            )
            self.assertEqual(report["state_digest"], stored)
            with self.assertRaises(SnapshotError):
                run_sample(
                    self.sample,
                    db,
                    expected_digest="0" * 64,
                )
            conn.execute(
                "UPDATE upstream_state SET consecutive_failures=99 "
                "WHERE upstream_id='upstream-west'"
            )
            conn.commit()
        finally:
            conn.close()
        conn = _open(db)
        try:
            with self.assertRaises(SnapshotError):
                verify_database(conn)
        finally:
            conn.close()
        other = generate_sample(1012)
        with self.assertRaises(SnapshotError):
            run_sample(other, db)

    def test_split_same_time_arrivals_are_ordered_and_reproducible(self):
        report = run_sample(
            self.sample, self.db_path("concurrent.sqlite3"), fresh=True
        )
        burst = [
            item
            for item in report["queries"]
            if item["arrival_group"] == "concurrent-30000"
        ]
        self.assertEqual(len(burst), 6)
        self.assertEqual([item["query_id"] for item in burst], [f"Q{number:04d}" for number in range(20, 26)])
        self.assertEqual(burst[0]["selected_upstream"], "upstream-east")
        self.assertEqual(burst[1]["selected_upstream"], "upstream-east")

    def test_qname_normalization_and_type_independence(self):
        sample = {
            "schema": "dns-kernel-sample-v1",
            "config": {},
            "upstreams": [
                {"id": "u1", "priority": 0, "base_rtt_ms": 10}
            ],
            "soa_records": [
                {
                    "id": "S1",
                    "t": 0,
                    "seq": 1,
                    "zone": "Example.ORG.",
                    "serial": 1,
                    "minimum": 20,
                    "authority_ttl": 30,
                }
            ],
            "health_samples": [],
            "queries": [
                {
                    "id": "Q1",
                    "t": 100,
                    "seq": 2,
                    "qname": "MiSs.Example.ORG.",
                    "qtype": "a",
                    "source": "s1",
                },
                {
                    "id": "Q2",
                    "t": 200,
                    "seq": 3,
                    "qname": "miss.example.org",
                    "qtype": "AAAA",
                    "source": "s1",
                },
                {
                    "id": "Q3",
                    "t": 300,
                    "seq": 4,
                    "qname": "HOST.EXAMPLE.ORG.",
                    "qtype": "TXT",
                    "source": "s1",
                },
            ],
            "resolutions": [
                {
                    "id": "R1",
                    "query_id": "Q1",
                    "zone": "example.org",
                    "rcode": "NXDOMAIN",
                    "answers": [],
                },
                {
                    "id": "R2",
                    "query_id": "Q2",
                    "zone": "example.org",
                    "rcode": "NXDOMAIN",
                    "answers": [],
                },
                {
                    "id": "R3",
                    "query_id": "Q3",
                    "zone": "example.org",
                    "rcode": 0,
                    "answers": [{"type": "txt", "ttl_s": 5, "value": "ok"}],
                },
            ],
        }
        report = run_sample(
            sample, self.db_path("normalized.sqlite3"), fresh=True
        )
        q1, q2, q3 = report["queries"]
        self.assertEqual(q1["qname"], "miss.example.org")
        self.assertEqual(q2["qname"], "miss.example.org")
        self.assertEqual(q2["status"], "negative_hit")
        self.assertEqual(q2["hit_basis"], "nxdomain_fallback")
        self.assertEqual(q3["qname"], "host.example.org")
        self.assertEqual(q3["status"], "rechecked")
        self.assertEqual(q3["cache_result"], "miss")
        self.assertEqual(
            q3["rationale"]["resolution"]["classification"], "POSITIVE"
        )

    def test_soa_change_cannot_revive_logically_expired_entry(self):
        sample = {
            "schema": "dns-kernel-sample-v1",
            "config": {},
            "upstreams": [{"id": "u1", "priority": 0, "base_rtt_ms": 10}],
            "soa_records": [
                {
                    "id": "S1",
                    "t": 0,
                    "seq": 1,
                    "zone": "z.example",
                    "serial": 1,
                    "minimum": 5,
                    "authority_ttl": 10,
                },
                {
                    "id": "S2",
                    "t": 6000,
                    "seq": 4,
                    "zone": "z.example",
                    "serial": 2,
                    "minimum": 30,
                    "authority_ttl": 60,
                },
            ],
            "health_samples": [],
            "queries": [
                {
                    "id": "Q1",
                    "t": 100,
                    "seq": 2,
                    "qname": "gone.z.example",
                    "qtype": "A",
                    "zone": "z.example",
                },
                {
                    "id": "Q2",
                    "t": 6100,
                    "seq": 5,
                    "qname": "gone.z.example",
                    "qtype": "A",
                    "zone": "z.example",
                },
            ],
            "resolutions": [
                {
                    "id": "R1",
                    "query_id": "Q1",
                    "zone": "z.example",
                    "rcode": "NXDOMAIN",
                    "answers": [],
                },
                {
                    "id": "R2",
                    "query_id": "Q2",
                    "zone": "z.example",
                    "rcode": "NXDOMAIN",
                    "answers": [],
                },
            ],
        }
        report = run_sample(
            sample, self.db_path("expired-before-soa.sqlite3"), fresh=True
        )
        old_entry = report["cache_entries"][0]
        self.assertEqual(old_entry["expires_at"], 5100)
        self.assertFalse(old_entry["active"])
        self.assertEqual(old_entry["invalidation_reason"], "expired")
        self.assertEqual(old_entry["invalidated_at"], 5100)
        self.assertEqual(report["soa_reappraisals"], [])
        q2 = report["queries"][1]
        self.assertEqual(q2["recheck_reason"], "expired")
        comparison = compare_reports(report, reference_report(sample))
        self.assertTrue(comparison["ok"], comparison["differences"])


if __name__ == "__main__":
    unittest.main()


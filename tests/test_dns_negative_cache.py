import json
import tempfile
import unittest
from pathlib import Path

from dns_negative_cache import (
    DEFAULT_MAX_NEGATIVE_TTL,
    NegativeCache,
    SnapshotState,
    calculate_ttl,
    generate_events,
    load_snapshot,
    process_events,
    write_json,
    write_jsonl,
)


def make_soa(ttl, minimum):
    return {
        "owner": "race.local",
        "ttl": ttl,
        "serial": 1,
        "refresh": 3600,
        "retry": 600,
        "expire": 86400,
        "minimum": minimum,
    }


def make_event(seq, domain, qtype, query_time, response_type, ttl=None, minimum=None):
    negative_type = response_type if response_type in {"NXDOMAIN", "NODATA"} else None
    return {
        "seq": seq,
        "domain": domain,
        "qtype": qtype,
        "query_time": query_time,
        "response_type": response_type,
        "negative_type": negative_type,
        "soa": make_soa(ttl, minimum) if ttl is not None and minimum is not None else None,
    }


class TtlRuleTests(unittest.TestCase):
    def test_rfc2308_minimum_ttl_and_sources(self):
        event = make_event(1, "a.race.local", "A", 10, "NXDOMAIN", 100, 40)
        decision = calculate_ttl(event, 300)
        self.assertTrue(decision.cacheable)
        self.assertEqual(decision.rfc2308_ttl, 40)
        self.assertEqual(decision.rfc2308_ttl_source, "SOA.MINIMUM")
        self.assertEqual(decision.ttl_source, "SOA.MINIMUM")
        self.assertEqual(decision.effective_ttl, 40)

    def test_soa_ttl_is_used_when_smaller(self):
        event = make_event(1, "a.race.local", "A", 10, "NODATA", 30, 80)
        decision = calculate_ttl(event, 300)
        self.assertEqual(decision.rfc2308_ttl, 30)
        self.assertEqual(decision.rfc2308_ttl_source, "SOA.TTL")
        self.assertEqual(decision.ttl_source, "SOA.TTL")

    def test_maximum_cap_is_applied(self):
        event = make_event(1, "a.race.local", "A", 10, "NXDOMAIN", 300, 200)
        decision = calculate_ttl(event, 25)
        self.assertEqual(decision.rfc2308_ttl, 200)
        self.assertEqual(decision.effective_ttl, 25)
        self.assertEqual(decision.ttl_source, "MAX_NEGATIVE_TTL")
        self.assertEqual(
            decision.source_fields, ("SOA.MINIMUM", "MAX_NEGATIVE_TTL")
        )

    def test_missing_soa_and_zero_minimum_are_not_cacheable(self):
        missing = make_event(1, "a.race.local", "A", 10, "NXDOMAIN")
        missing_decision = calculate_ttl(missing, 300)
        self.assertFalse(missing_decision.cacheable)
        self.assertEqual(missing_decision.reason, "missing_soa")

        zero = make_event(1, "a.race.local", "A", 10, "NODATA", 100, 0)
        zero_decision = calculate_ttl(zero, 300)
        self.assertFalse(zero_decision.cacheable)
        self.assertEqual(zero_decision.reason, "soa_minimum_zero")
        self.assertEqual(zero_decision.ttl_source, "SOA.MINIMUM")

    def test_positive_answer_never_enters_negative_cache(self):
        event = make_event(1, "timing.race.local", "A", 10, "NOERROR")
        decision = calculate_ttl(event, 300)
        self.assertFalse(decision.cacheable)
        self.assertEqual(decision.reason, "positive_response")


class ReplayTests(unittest.TestCase):
    def events(self):
        return [
            make_event(1, "timing.race.local", "A", 0, "NOERROR"),
            make_event(2, "backup-01.race.local", "A", 0, "NXDOMAIN", 100, 40),
            make_event(3, "backup-01.race.local", "AAAA", 20, "NXDOMAIN", 100, 40),
            make_event(4, "backup-01.race.local", "A", 39, "NXDOMAIN", 100, 40),
            make_event(5, "backup-01.race.local", "A", 40, "NXDOMAIN", 100, 50),
            make_event(6, "backup-02.race.local", "A", 40, "NODATA", 100, 20),
            make_event(7, "backup-02.race.local", "AAAA", 41, "NODATA", 100, 20),
            make_event(8, "backup-02.race.local", "A", 50, "NODATA", 100, 20),
            make_event(9, "backup-02.race.local", "AAAA", 61, "NODATA", 100, 20),
            make_event(10, "backup-03.race.local", "A", 65, "NXDOMAIN"),
            make_event(11, "backup-03.race.local", "A", 66, "NXDOMAIN", 60, 0),
            make_event(12, "backup-03.race.local", "AAAA", 67, "NXDOMAIN", 60, 30),
            make_event(13, "backup-04.race.local", "A", 70, "NODATA", 100, 100),
            make_event(14, "backup-04.race.local", "AAAA", 71, "NXDOMAIN", 100, 10),
            make_event(15, "backup-04.race.local", "A", 72, "NXDOMAIN", 100, 10),
            make_event(16, "backup-04.race.local", "A", 81, "NXDOMAIN", 100, 20),
            make_event(17, "backup-04.race.local", "TXT", 90, "NXDOMAIN", 100, 20),
            make_event(18, "backup-05.race.local", "A", 95, "NODATA", 30, 60),
            make_event(19, "backup-05.race.local", "A", 125, "NODATA", 60, 20),
            make_event(20, "timing.race.local", "A", 130, "NOERROR"),
        ]

    def test_hits_expiry_boundary_cross_type_and_replacement(self):
        result = process_events(self.events(), 300)
        details = {item["seq"]: item for item in result.details}

        self.assertEqual(details[2]["decision"], "forward")
        self.assertEqual(details[2]["expires_at"], 40)
        self.assertEqual(details[3]["decision"], "hit")
        self.assertEqual(details[3]["returned_negative_type"], "NXDOMAIN")
        self.assertEqual(details[3]["cache_key"], "backup-01.race.local|*|NXDOMAIN")
        self.assertEqual(details[4]["decision"], "hit")
        self.assertEqual(details[5]["decision"], "forward")
        self.assertTrue(details[5]["expired_reforward"])
        self.assertEqual(details[5]["expires_at"], 90)

        self.assertEqual(details[7]["decision"], "forward")
        self.assertEqual(details[7]["cache_key"], "backup-02.race.local|AAAA|NODATA")
        self.assertEqual(
            details[7]["cross_type_nodata_keys"],
            ["backup-02.race.local|A|NODATA"],
        )
        self.assertEqual(details[8]["decision"], "hit")
        self.assertEqual(details[9]["decision"], "forward")
        self.assertTrue(details[9]["expired_reforward"])

        self.assertEqual(details[10]["cache_action"], "not_cached")
        self.assertFalse(details[10]["ttl_decision"]["cacheable"])
        self.assertEqual(details[11]["cache_action"], "not_cached")
        self.assertEqual(details[12]["cache_action"], "insert")

        replacement = details[14]["replaced_entries"]
        self.assertEqual(len(replacement), 1)
        self.assertEqual(replacement[0]["cache_key"], "backup-04.race.local|A|NODATA")
        self.assertEqual(replacement[0]["old_expires_at"], 170)
        self.assertEqual(replacement[0]["new_expires_at"], 81)
        self.assertEqual(details[15]["decision"], "hit")
        self.assertEqual(details[15]["returned_response_type"], "NXDOMAIN")
        self.assertTrue(details[16]["expired_reforward"])
        self.assertEqual(details[17]["decision"], "hit")

        self.assertEqual(
            details[18]["ttl_decision"]["rfc2308_ttl_source"], "SOA.TTL"
        )
        self.assertTrue(details[19]["expired_reforward"])
        self.assertEqual(details[20]["decision"], "forward")
        self.assertEqual(details[20]["cache_action"], "positive_no_negative_cache")

        self.assertEqual(result.summary["total_queries"], 20)
        self.assertEqual(result.summary["hits"], 5)
        self.assertEqual(result.summary["forwards"], 15)
        self.assertEqual(
            result.summary["hits"] + result.summary["forwards"],
            result.summary["total_queries"],
        )
        self.assertEqual(result.summary["ttl_expired_reforwards"], 4)
        self.assertEqual(
            sum(domain["queries"] for domain in result.summary["domains"].values()),
            result.summary["total_queries"],
        )
        self.assertEqual(
            sum(domain["hits"] for domain in result.summary["domains"].values()),
            result.summary["hits"],
        )
        self.assertEqual(
            sum(domain["forwards"] for domain in result.summary["domains"].values()),
            result.summary["forwards"],
        )
        self.assertEqual(
            result.summary["domain_ttl_decisions"]["backup-03.race.local"][
                "effective_ttl"
            ],
            30,
        )

    def test_snapshot_resume_matches_continuous_run(self):
        events = generate_events(20261202, 60)
        saved = []

        def capture(snapshot):
            saved.append(snapshot)

        continuous = process_events(
            events,
            DEFAULT_MAX_NEGATIVE_TTL,
            snapshot_every=13,
            snapshot_callback=capture,
        )
        middle = next(
            snapshot
            for snapshot in saved
            if snapshot["created_after_seq"] == 26
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            write_json(path, middle)
            state = load_snapshot(path)
            resumed = process_events(
                events,
                DEFAULT_MAX_NEGATIVE_TTL,
                snapshot_state=state,
            )

        self.assertEqual(resumed.details, continuous.details)
        self.assertEqual(resumed.summary, continuous.summary)
        self.assertEqual(
            resumed.snapshot["processed_details"],
            continuous.snapshot["processed_details"],
        )
        self.assertEqual(resumed.snapshot["entries"], continuous.snapshot["entries"])
        self.assertEqual(
            resumed.snapshot["next_query_seq"],
            continuous.snapshot["next_query_seq"],
        )

    def test_expired_snapshot_entries_are_cleaned_on_load(self):
        snapshot = {
            "format_version": 1,
            "logical_time": 10,
            "next_query_seq": 2,
            "max_negative_ttl": 300,
            "entries": [
                {
                    "domain": "old.race.local",
                    "qtype": "A",
                    "source_qtype": "A",
                    "negative_type": "NODATA",
                    "cache_key": "old.race.local|A|NODATA",
                    "expires_at": 5,
                    "logical_time": 10,
                    "created_at": 0,
                    "effective_ttl": 5,
                    "rfc2308_ttl": 5,
                    "rfc2308_ttl_source": "SOA.MINIMUM",
                    "ttl_source": "SOA.MINIMUM",
                }
            ],
            "processed_details": [],
        }
        state = SnapshotState(
            cache=NegativeCache.from_snapshot(snapshot["entries"], 300),
            logical_time=10,
            next_query_seq=2,
            processed_details=[],
        )
        events = [
            make_event(1, "old.race.local", "A", 0, "NODATA", 100, 50),
            make_event(2, "old.race.local", "A", 11, "NODATA", 100, 50),
        ]
        result = process_events(events, 300, snapshot_state=state)
        self.assertEqual(result.details[0]["seq"], 2)
        self.assertEqual(result.details[0]["decision"], "forward")
        self.assertTrue(
            any(record["trigger"] == "snapshot_load" for record in result.cleanups)
        )

    def test_generator_is_byte_deterministic(self):
        first = generate_events(9876, 30)
        second = generate_events(9876, 30)
        self.assertEqual(first, second)
        with tempfile.TemporaryDirectory() as directory:
            first_path = Path(directory) / "first.jsonl"
            second_path = Path(directory) / "second.jsonl"
            write_jsonl(first_path, first)
            write_jsonl(second_path, second)
            self.assertEqual(
                first_path.read_bytes(),
                second_path.read_bytes(),
            )
            parsed = [
                json.loads(line) for line in first_path.read_text().splitlines()
            ]
            self.assertEqual(parsed, first)


if __name__ == "__main__":
    unittest.main()

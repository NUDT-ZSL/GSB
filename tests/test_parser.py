from __future__ import annotations

import unittest

from adjudicator.parser import parse_documents
from tests.helpers import registration, renewal, ts


class ParserTests(unittest.TestCase):
    def test_valid_record_and_aliases(self) -> None:
        parsed = parse_documents(
            {
                "default_grace_seconds": 50,
                "registrations": [
                    {
                        "instance_id": "i-1",
                        "institution_id": "org-1",
                        "index_version": "7",
                        "coverage_start": "1990-01-01",
                        "coverage_end": "2000-12-31",
                        "lease_seconds": 300,
                        "registered_at": ts(0),
                    }
                ],
            },
            {
                "renewals": [
                    {
                        "service_instance_id": "i-1",
                        "sequence": 4,
                        "timestamp": ts(200),
                        "outcome": "accepted",
                    }
                ]
            },
        )
        self.assertFalse(parsed.errors)
        self.assertEqual(parsed.instances["i-1"].org_id, "org-1")
        self.assertEqual(parsed.instances["i-1"].version, 7)
        self.assertEqual(parsed.instances["i-1"].grace_seconds, 50)
        self.assertEqual(parsed.events[0].event_seq, 4)
        self.assertEqual(parsed.events[0].result, "success")

    def test_invalid_records_are_skipped_with_org_and_instance(self) -> None:
        parsed = parse_documents(
            {
                "registrations": [
                    {**registration("bad-version", "org-a", version=1), "version": -1},
                    {**registration("bad-range", "org-a", version=1), "coverage_start": "2001-01-01"},
                    {**registration("bad-lease", "org-b", version=1), "lease_seconds": 0},
                    {**registration("missing-field", "org-b", version=1), "org_id": None},
                    registration("good", "org-c", version=3),
                ]
            },
            {"renewals": []},
        )
        self.assertEqual(sorted(parsed.instances), ["good"])
        self.assertEqual(len(parsed.errors), 4)
        for error in parsed.errors:
            if error["instance_id"] != "missing-field":
                self.assertIn("org_id", error)
            self.assertIn("instance_id", error)
            self.assertIn("field", error)
        by_instance = {error["instance_id"]: error for error in parsed.errors}
        self.assertEqual(by_instance["bad-range"]["field"], "coverage_interval")
        self.assertEqual(by_instance["bad-lease"]["field"], "lease_seconds")
        self.assertEqual(by_instance["missing-field"]["code"], "missing_field")
        self.assertIn("org-b", parsed.org_ids)
        self.assertIn("org-c", parsed.org_ids)

    def test_duplicate_instance_and_unknown_renewal_are_errors(self) -> None:
        parsed = parse_documents(
            {
                "registrations": [
                    registration("i-1", "org-a", version=1),
                    registration("i-1", "org-a", version=2),
                ]
            },
            {
                "renewals": [
                    renewal("i-1", 1, ts(100)),
                    renewal("not-registered", 2, ts(100)),
                    renewal("i-1", 1, ts(100), result="failure"),
                    renewal("i-1", 3, ts(-10)),
                ]
            },
        )
        self.assertEqual(len(parsed.instances), 1)
        codes = [error["code"] for error in parsed.errors]
        self.assertIn("duplicate_instance_id", codes)
        self.assertIn("unknown_instance", codes)
        self.assertIn("renewal_before_registration", codes)
        self.assertIn("duplicate_event_key", codes)
        self.assertEqual(len(parsed.events), 1)

    def test_same_time_events_sort_by_event_sequence_stably(self) -> None:
        parsed = parse_documents(
            {"registrations": [registration("i-1", "org-a", version=1)]},
            {
                "renewals": [
                    renewal("i-1", 9, ts(100), "failure"),
                    renewal("i-1", 2, ts(100), "failure"),
                    renewal("i-1", 5, ts(100), "success"),
                ]
            },
        )
        self.assertEqual([event.event_seq for event in parsed.events], [2, 5, 9])
        self.assertEqual([event.result for event in parsed.events], ["failure", "success", "failure"])


if __name__ == "__main__":
    unittest.main()

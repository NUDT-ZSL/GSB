from __future__ import annotations

import unittest

from endpoint_kernel.canonical import canonicalize_events
from endpoint_kernel.input import EndpointEvent


class CanonicalTests(unittest.TestCase):
    def test_out_of_order_sort_and_duplicate_first_effective(self) -> None:
        events = [
            {"version": 3, "endpoint": "ep-a", "ready": False, "arrival_seq": 5},
            {"version": 1, "endpoint": "ep-b", "ready": True, "arrival_seq": 2},
            {"version": 2, "endpoint": "ep-a", "ready": True, "arrival_seq": 4},
            {"version": 2, "endpoint": "ep-a", "ready": True, "arrival_seq": 7},
            {"version": 4, "endpoint": "ep-b", "ready": False, "arrival_seq": 6},
        ]
        result = canonicalize_events(events)

        self.assertEqual([e.version for e in result.ordered_events], [1, 2, 3, 4])
        self.assertEqual(
            [e.endpoint for e in result.ordered_events], ["ep-b", "ep-a", "ep-a", "ep-b"]
        )
        self.assertEqual(len(result.duplicates), 1)
        self.assertEqual(result.duplicates[0].version, 2)
        self.assertEqual(result.duplicates[0].retained_arrival_seq, 4)
        self.assertEqual(result.duplicates[0].ignored_arrivals, (7,))
        self.assertFalse(result.has_gap)

    def test_payload_conflict_keeps_earliest_arrival(self) -> None:
        result = canonicalize_events(
            [
                {"version": 1, "endpoint": "ep-a", "ready": False, "arrival_seq": 8},
                {"version": 1, "endpoint": "ep-b", "ready": True, "arrival_seq": 3},
            ]
        )
        self.assertEqual(result.ordered_events[0].endpoint, "ep-b")
        self.assertEqual(result.ordered_events[0].ready, True)
        self.assertTrue(result.duplicates[0].payload_conflict)

    def test_gap_is_explicit_hole(self) -> None:
        result = canonicalize_events(
            [
                {"version": 1, "endpoint": "ep-a", "ready": True, "arrival_seq": 1},
                {"version": 3, "endpoint": "ep-a", "ready": False, "arrival_seq": 3},
            ]
        )
        self.assertTrue(result.has_gap)
        self.assertEqual(len(result.holes), 1)
        self.assertEqual(result.holes[0].after_version, 1)
        self.assertEqual(result.holes[0].before_version, 3)
        self.assertEqual(result.holes[0].missing_versions, (2,))
        self.assertEqual(result.as_dict()["holes"][0]["marker"], "HOLE")

    def test_previously_seen_versions_do_not_create_holes(self) -> None:
        result = canonicalize_events(
            [{"version": 5, "endpoint": "ep-a", "ready": True, "arrival_seq": 5}],
            seen_versions={1, 2, 3, 4},
        )
        self.assertFalse(result.has_gap)
        result = canonicalize_events(
            [{"version": 6, "endpoint": "ep-a", "ready": True, "arrival_seq": 6}],
            seen_versions={1, 2, 4, 5},
        )
        self.assertTrue(result.has_gap)
        self.assertEqual(result.holes[0].missing_versions, (3,))

    def test_accepts_endpoint_event_objects(self) -> None:
        result = canonicalize_events(
            [
                EndpointEvent(2, "ep-b", False, 20, 0),
                EndpointEvent(1, "ep-a", True, 10, 1),
            ]
        )
        self.assertEqual([e.version for e in result.ordered_events], [1, 2])


if __name__ == "__main__":
    unittest.main()

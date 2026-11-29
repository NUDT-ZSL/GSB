from __future__ import annotations

import json
import unittest

from residency_sim.generator import (
    generate_raw_catalog,
    generate_requests,
    make_peak_event,
    make_switch_event,
    validate_events,
)
from residency_sim.pipeline import execute_scenario


class DeterminismTests(unittest.TestCase):
    def test_generated_samples_are_stable(self) -> None:
        catalog_a = generate_raw_catalog(2026)
        catalog_b = generate_raw_catalog(2026)
        self.assertEqual(catalog_a, catalog_b)

        requests_a = [request.as_dict() for request in generate_requests(2026)]
        requests_b = [request.as_dict() for request in generate_requests(2026)]
        self.assertEqual(requests_a, requests_b)
        self.assertNotEqual(requests_a, [
            request.as_dict() for request in generate_requests(2027)
        ])

    def test_full_run_repeats_byte_for_byte(self) -> None:
        events = [
            make_switch_event("SW-1", 3, "population", "v3"),
            make_peak_event("PEAK-1", 3, "transport", 3),
        ]
        first = execute_scenario(seed=9127, events=events)
        second = execute_scenario(seed=9127, events=events)
        first_json = json.dumps(
            first["report"], ensure_ascii=False, sort_keys=True
        )
        second_json = json.dumps(
            second["report"], ensure_ascii=False, sort_keys=True
        )
        self.assertEqual(first_json, second_json)

    def test_event_order_is_stable(self) -> None:
        raw_events = [
            make_peak_event("PEAK-B", 2, "enterprise", 1),
            make_switch_event("SW-B", 2, "transport", "v2"),
            make_peak_event("PEAK-A", 1, "population", 1),
            make_switch_event("SW-A", 2, "population", "v3"),
        ]
        normalized = validate_events(raw_events)
        self.assertEqual(
            [event["event_id"] for event in normalized],
            ["PEAK-A", "SW-A", "SW-B", "PEAK-B"],
        )


if __name__ == "__main__":
    unittest.main()

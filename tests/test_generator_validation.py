from __future__ import annotations

import json
import unittest

from speech_batch.config import ConfigError, build_config
from speech_batch.generator import generate_events, inject_bad_samples
from speech_batch.scheduler import Scheduler

from tests.helpers import config, event


class GeneratorTests(unittest.TestCase):
    def test_generator_is_repeatable_and_has_five_fields(self) -> None:
        first = generate_events(seed=2026, count=48, window_length=10)
        second = generate_events(seed=2026, count=48, window_length=10)
        third = generate_events(seed=2027, count=48, window_length=10)
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)
        self.assertEqual(len(first), 48)
        for item in first:
            self.assertEqual(
                set(item),
                {
                    "job_id",
                    "arrival_time",
                    "audio_duration",
                    "target_text_length",
                    "priority",
                },
            )

    def test_bad_sample_injection_is_repeatable(self) -> None:
        events = generate_events(seed=7, count=5, window_length=10)
        cfg = config(cost_limit=40)
        once = inject_bad_samples(events, cfg)
        twice = inject_bad_samples(events, cfg)
        self.assertEqual(once, twice)
        self.assertEqual(len(once), len(events) + 3)
        self.assertLess(once[-3]["audio_duration"], 0)
        self.assertLess(once[-2]["arrival_time"], 0)


class ValidationTests(unittest.TestCase):
    def test_bad_events_do_not_stop_later_windows(self) -> None:
        events = [
            event("BAD-NEG-DURATION", 0, -3),
            event("BAD-NEG-ARRIVAL", -2, 3),
            event("GOOD-1", 1, 2),
            event("GOOD-2", 31, 1),
        ]
        result = Scheduler(config(cost_limit=20, drain_windows=0)).run(events, seed=11)
        codes = {issue.error_code for issue in result.validation_errors}
        self.assertIn("E_NEGATIVE_DURATION", codes)
        self.assertIn("E_NEGATIVE_ARRIVAL_TIME", codes)
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual(len(result.batches), 2)
        self.assertEqual({batch.window_no for batch in result.batches}, {1, 4})
        issue_ids = {issue.job_id for issue in result.validation_errors}
        self.assertEqual(issue_ids, {"BAD-NEG-DURATION", "BAD-NEG-ARRIVAL"})

    def test_cost_limit_below_single_longest_audio_is_per_job_error(self) -> None:
        events = [
            event("TOO-LONG", 2, 21, priority=9),
            event("STILL-VALID", 4, 3, priority=5),
            event("LATER", 13, 2, priority=4),
        ]
        result = Scheduler(config(cost_limit=20, drain_windows=0)).run(events, seed=1)
        self.assertEqual(len(result.validation_errors), 1)
        issue = result.validation_errors[0]
        self.assertEqual(issue.error_code, "E_COST_LIMIT_BELOW_THEORETICAL_COST")
        self.assertEqual(issue.job_id, "TOO-LONG")
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual({batch.window_no for batch in result.batches}, {1, 2})

    def test_zero_window_length_is_a_clean_config_error(self) -> None:
        with self.assertRaises(ConfigError) as raised:
            build_config(
                {
                    "window_length": 0,
                    "capacity": 4,
                    "cost_unit_price": 1,
                    "cost_limit": 20,
                }
            )
        self.assertEqual(raised.exception.error_code, "E_WINDOW_LENGTH_ZERO")
        self.assertEqual(raised.exception.field, "window_length")

    def test_event_stream_is_serializable_after_validation(self) -> None:
        events = [event("J1", 2, 3), {"job_id": "BAD", "arrival_time": 1}]
        result = Scheduler(config()).run(events, seed=1)
        json.dumps(result.to_dict(), ensure_ascii=False)
        self.assertGreaterEqual(len(result.validation_errors), 1)
        self.assertEqual({issue.job_id for issue in result.validation_errors}, {"BAD"})


if __name__ == "__main__":
    unittest.main()


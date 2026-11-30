from __future__ import annotations

import unittest
from datetime import date

from wheel_review.time_normalizer import normalize_time


class TimeNormalizerTests(unittest.TestCase):
    def test_absolute_and_relative_day(self) -> None:
        base = date(2024, 3, 12)
        absolute = normalize_time("2024年3月15日发现缺陷。", 12, base)
        self.assertEqual(absolute.iso_date, "2024-03-15")
        next_day = normalize_time("次日镟修。", 0, base)
        self.assertEqual(next_day.iso_date, "2024-03-13")

    def test_phase_inherits_reference_date(self) -> None:
        result = normalize_time(
            "镟修后复测正常。",
            5,
            date(2024, 3, 12),
            reference_date=date(2024, 3, 14),
        )
        self.assertEqual(result.iso_date, "2024-03-14")
        self.assertEqual(result.source, "phase_relative")

    def test_relative_day_inherits_previous_event_date(self) -> None:
        result = normalize_time(
            "次日镟修。",
            0,
            date(2024, 3, 12),
            reference_date=date(2024, 3, 15),
        )
        self.assertEqual(result.iso_date, "2024-03-16")

    def test_missing_base_is_unknown_not_dropped(self) -> None:
        result = normalize_time("当日镟修。", 0, None)
        self.assertFalse(result.known)
        self.assertIn("基准", result.reason)

    def test_date_before_inspection_date_is_marked_unknown(self) -> None:
        result = normalize_time(
            "2024年3月10日发现缺陷。",
            12,
            date(2024, 3, 12),
        )
        self.assertFalse(result.known)
        self.assertIn("早于工单检修日期", result.reason)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

from fractions import Fraction
import unittest

from sync_kernel.timecode import (
    TimecodeError,
    parse_timecode,
    parse_timecode_value,
    resolve_rate,
    resolve_rate_with_encoding,
    timecode_from_seconds,
)


class TimecodeTests(unittest.TestCase):
    def test_25_to_internal_30_conversion_is_time_based(self) -> None:
        rate_25, _ = resolve_rate("25")
        rate_30, _ = resolve_rate("30")
        source = parse_timecode("00:00:05:12", rate_25)
        converted = timecode_from_seconds(source.elapsed_seconds, rate_30)
        self.assertEqual(converted.text, "00:00:05:14")
        self.assertLessEqual(
            abs(converted.elapsed_ms - source.elapsed_ms),
            Fraction(1000, 30),
        )

    def test_drop_frame_skips_and_inverse_conversion(self) -> None:
        rate, _ = resolve_rate("29.97df")
        before = parse_timecode("00:00:59:29", rate)
        after = parse_timecode("00:01:00:02", rate)
        self.assertEqual(after.frame_number - before.frame_number, 1)
        for label in (
            "00:00:00;00",
            "00:00:59;29",
            "00:01:00;02",
            "00:10:00;00",
            "01:00:00;00",
        ):
            parsed = parse_timecode(label, rate)
            self.assertEqual(
                timecode_from_seconds(parsed.elapsed_seconds, rate).text,
                label,
            )

    def test_dropped_frame_label_is_rejected(self) -> None:
        rate, _ = resolve_rate("29.97df")
        with self.assertRaises(TimecodeError):
            parse_timecode("00:01:00:00", rate)

    def test_non_drop_2997_is_not_drop_frame(self) -> None:
        ndf, _ = resolve_rate("29.97ndf")
        df, _ = resolve_rate("29.97df")
        ndf_hour = parse_timecode("01:00:00:00", ndf)
        df_hour = parse_timecode("01:00:00:00", df)
        self.assertGreater(ndf_hour.elapsed_seconds, df_hour.elapsed_seconds)
        self.assertAlmostEqual(
            float(ndf_hour.elapsed_seconds),
            3603.6,
            places=3,
        )

    def test_aliases(self) -> None:
        rate, notes = resolve_rate(" SMPTE 29.97 DF ")
        self.assertEqual(rate.marker, "29.97df")
        self.assertTrue(rate.drop_frame)
        self.assertTrue(notes)

    def test_explicit_encoding_overrides_bare_rate_marker(self) -> None:
        rate, notes = resolve_rate_with_encoding("29.97", "drop_frame")
        self.assertEqual(rate.marker, "29.97df")
        self.assertTrue(notes)
        parsed = parse_timecode(
            "00:01:00:02",
            rate,
            encoding="drop_frame",
        )
        self.assertEqual(parsed.frame_number, 1800)
        with self.assertRaises(TimecodeError):
            parse_timecode("00:01:00:00", rate, encoding="drop_frame")

    def test_integer_frame_number_encoding(self) -> None:
        rate, _ = resolve_rate("25")
        parsed = parse_timecode_value(150, rate)
        self.assertEqual(parsed.text, "00:00:06:00")
        self.assertEqual(parsed.frame_number, 150)


if __name__ == "__main__":
    unittest.main()

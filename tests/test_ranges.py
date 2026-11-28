from __future__ import annotations

import unittest

from wwtp_http.range_utils import (
    RangeError,
    if_range_matches,
    parse_range_header,
)


class ByteRangeTests(unittest.TestCase):
    def test_start_end(self) -> None:
        parsed = parse_range_header("bytes=2-5", 10)
        self.assertEqual((parsed.start, parsed.end, parsed.length), (2, 5, 4))

    def test_start_open_ended(self) -> None:
        parsed = parse_range_header("bytes=7-", 10)
        self.assertEqual((parsed.start, parsed.end), (7, 9))

    def test_suffix(self) -> None:
        parsed = parse_range_header("bytes=-3", 10)
        self.assertEqual((parsed.start, parsed.end), (7, 9))

    def test_long_suffix_clamps_to_start(self) -> None:
        parsed = parse_range_header("bytes=-99", 10)
        self.assertEqual((parsed.start, parsed.end), (0, 9))

    def test_end_clamps_to_length(self) -> None:
        parsed = parse_range_header("bytes=4-100", 10)
        self.assertEqual((parsed.start, parsed.end), (4, 9))

    def test_start_beyond_length_is_unsatisfiable(self) -> None:
        with self.assertRaises(RangeError) as raised:
            parse_range_header("bytes=10-", 10)
        self.assertEqual(raised.exception.code, "range_not_satisfiable")

    def test_zero_suffix_is_unsatisfiable(self) -> None:
        with self.assertRaises(RangeError) as raised:
            parse_range_header("bytes=-0", 10)
        self.assertEqual(raised.exception.code, "range_not_satisfiable")

    def test_multiple_ranges_are_unsupported(self) -> None:
        with self.assertRaises(RangeError) as raised:
            parse_range_header("bytes=0-1,4-5", 10)
        self.assertEqual(raised.exception.code, "multiple_ranges_unsupported")

    def test_non_bytes_unit_is_unsupported(self) -> None:
        with self.assertRaises(RangeError) as raised:
            parse_range_header("items=0-1", 10)
        self.assertEqual(raised.exception.code, "unsupported_range_unit")

    def test_malformed_syntax(self) -> None:
        with self.assertRaises(RangeError) as raised:
            parse_range_header("bytes=abc", 10)
        self.assertEqual(raised.exception.code, "invalid_range_syntax")


class IfRangeTests(unittest.TestCase):
    ETAG = '"abc"'
    LAST_MODIFIED = "Sun, 15 Nov 2026 00:00:00 GMT"

    def test_strong_etag_match(self) -> None:
        matched, reason = if_range_matches(
            self.ETAG,
            current_etag=self.ETAG,
            current_last_modified=self.LAST_MODIFIED,
        )
        self.assertTrue(matched)
        self.assertIn("matches", reason)

    def test_strong_etag_mismatch(self) -> None:
        matched, _reason = if_range_matches(
            '"other"',
            current_etag=self.ETAG,
            current_last_modified=self.LAST_MODIFIED,
        )
        self.assertFalse(matched)

    def test_weak_etag_is_ignored(self) -> None:
        matched, _reason = if_range_matches(
            f"W/{self.ETAG}",
            current_etag=self.ETAG,
            current_last_modified=self.LAST_MODIFIED,
        )
        self.assertFalse(matched)

    def test_http_date_match(self) -> None:
        matched, reason = if_range_matches(
            self.LAST_MODIFIED,
            current_etag=self.ETAG,
            current_last_modified=self.LAST_MODIFIED,
        )
        self.assertTrue(matched)
        self.assertIn("HTTP-date", reason)

    def test_http_date_mismatch(self) -> None:
        matched, _reason = if_range_matches(
            "Sun, 15 Nov 2026 00:00:01 GMT",
            current_etag=self.ETAG,
            current_last_modified=self.LAST_MODIFIED,
        )
        self.assertFalse(matched)

    def test_invalid_format_is_ignored(self) -> None:
        matched, _reason = if_range_matches(
            "not-a-validator",
            current_etag=self.ETAG,
            current_last_modified=self.LAST_MODIFIED,
        )
        self.assertFalse(matched)


if __name__ == "__main__":
    unittest.main()

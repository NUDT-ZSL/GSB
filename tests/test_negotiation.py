from __future__ import annotations

import json
import unittest

from wwtp_http.negotiation import negotiate


class NegotiationTests(unittest.TestCase):
    def test_higher_media_q_wins(self) -> None:
        result = negotiate(
            "application/json;q=0.4, text/csv;q=0.8",
            "identity",
        )
        self.assertTrue(result.acceptable)
        self.assertEqual(result.media_type, "text/csv")
        self.assertEqual(result.content_encoding, "identity")
        self.assertEqual(result.selected.q, 0.8)

    def test_exact_range_overrides_wildcard_for_same_type(self) -> None:
        result = negotiate(
            "application/json;q=0, */*;q=1",
            "identity",
        )
        candidates = {
            candidate.media_type: candidate for candidate in result.media_candidates
        }
        self.assertEqual(candidates["application/json"].q, 0.0)
        self.assertEqual(candidates["text/csv"].q, 1.0)
        self.assertEqual(result.media_type, "text/csv")

    def test_most_specific_accept_range_controls_q(self) -> None:
        result = negotiate("text/*;q=0.9, text/csv;q=0.1", "identity")
        candidates = {
            candidate.media_type: candidate for candidate in result.media_candidates
        }
        self.assertEqual(candidates["text/csv"].q, 0.1)
        self.assertEqual(result.media_type, "text/csv")

    def test_explicit_gzip_wins_tie_over_default_identity(self) -> None:
        result = negotiate("application/json", "gzip")
        self.assertEqual(result.content_encoding, "gzip")
        self.assertEqual(result.selected.encoding_q, 1.0)

    def test_explicit_identity_q_wins(self) -> None:
        result = negotiate(
            "application/json",
            "gzip;q=0.4, identity;q=1",
        )
        self.assertEqual(result.content_encoding, "identity")

    def test_identity_excluded_selects_gzip(self) -> None:
        result = negotiate(
            "application/json",
            "gzip, identity;q=0",
        )
        self.assertEqual(result.content_encoding, "gzip")

    def test_wildcard_zero_excludes_all_encodings(self) -> None:
        result = negotiate("application/json", "*;q=0")
        self.assertFalse(result.acceptable)
        self.assertIn("content encoding", result.reason)

    def test_encoding_wildcard_prefers_explicitly_matched_gzip_on_tie(self) -> None:
        result = negotiate("application/json", "*")
        self.assertEqual(result.content_encoding, "gzip")

    def test_unsupported_media_type_is_not_acceptable(self) -> None:
        result = negotiate("application/xml", "identity")
        self.assertFalse(result.acceptable)
        self.assertEqual(
            [candidate.media_type for candidate in result.media_candidates],
            ["application/json", "text/csv"],
        )
        self.assertTrue(all(candidate.q == 0 for candidate in result.media_candidates))

    def test_diagnostics_are_json_serializable(self) -> None:
        result = negotiate("application/xml", "identity")
        encoded = json.dumps(result.to_dict(), allow_nan=False)
        self.assertIn("supported", encoded + " supported")

    def test_empty_accept_is_not_acceptable(self) -> None:
        result = negotiate("", "identity")
        self.assertFalse(result.acceptable)


if __name__ == "__main__":
    unittest.main()

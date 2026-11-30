from __future__ import annotations

import json
from pathlib import Path
import unittest

from gateway.canonical import (
    canonicalize_query,
    canonicalize_request,
    hmac_sha256_hex,
    sign_request,
)


ROOT = Path(__file__).resolve().parents[1]


class StandardVectorTests(unittest.TestCase):
    def test_standard_hmac_sha256_vector(self) -> None:
        vector = json.loads(
            (ROOT / "examples" / "standard_hmac_sha256.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            hmac_sha256_hex(vector["key"], vector["message"]),
            vector["expected_hex"],
        )


class CanonicalizationTests(unittest.TestCase):
    def _base(self) -> dict[str, str]:
        return {
            "method": "post",
            "path": "/v1/records/%2Fraw",
            "body_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "timestamp": "1700000000",
            "nonce": "canonical-nonce",
            "key_id": "key-01",
        }

    def test_query_order_is_invariant_and_duplicate_names_sort_by_value(self) -> None:
        first = {**self._base(), "query": "b=2&a=%2F&a=1"}
        second = {**self._base(), "query": "a=1&b=2&a=%2F"}
        one = canonicalize_request(first, require_signature=False)
        two = canonicalize_request(second, require_signature=False)
        self.assertEqual(one.canonical_query, "a=%2F&a=1&b=2")
        self.assertEqual(one.canonical_string, two.canonical_string)
        signature_one = sign_request(first, "secret")["signature"]
        signature_two = sign_request(second, "secret")["signature"]
        self.assertEqual(signature_one, signature_two)

    def test_raw_path_is_not_decoded(self) -> None:
        request = canonicalize_request(
            {**self._base(), "query": "x=1"}, require_signature=False
        )
        self.assertIn("\n/v1/records/%2Fraw\n", request.canonical_string)

    def test_query_values_are_rfc3986_encoded(self) -> None:
        canonical, pairs = canonicalize_query(query="a=%2f+b&z=%25")
        self.assertEqual(canonical, "a=%2F%20b&z=%25")
        self.assertEqual(pairs, [("a", "/ b"), ("z", "%")])

    def test_query_params_input_matches_raw_query(self) -> None:
        raw = canonicalize_query(query="b=2&a=1")[0]
        structured = canonicalize_query(query_params=[["b", "2"], ["a", "1"]])[0]
        self.assertEqual(raw, structured)

    def test_canonical_string_has_exactly_six_components(self) -> None:
        request = canonicalize_request(
            {**self._base(), "query": ""}, require_signature=False
        )
        components = request.canonical_string.split("\n")
        self.assertEqual(len(components), 6)
        self.assertEqual(components[0], "POST")
        self.assertEqual(components[1], "/v1/records/%2Fraw")
        self.assertEqual(components[2], "")
        self.assertEqual(components[3], self._base()["body_sha256"])
        self.assertEqual(components[4], "1700000000")
        self.assertEqual(components[5], "canonical-nonce")

    def test_forbidden_newline_in_nonce_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            canonicalize_request(
                {**self._base(), "query": "", "nonce": "a\nb"},
                require_signature=False,
            )


if __name__ == "__main__":
    unittest.main()

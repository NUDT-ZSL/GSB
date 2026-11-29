from __future__ import annotations

import unittest

from donation_preflight.codecs import (
    CodecError,
    compress_payload,
    decompress_payload,
)


class CodecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = ("公益捐赠编码协商|" * 200).encode("utf-8")

    def test_all_non_identity_codecs_round_trip(self) -> None:
        for encoding, level in (("gzip", 6), ("deflate", 7), ("br", 5)):
            with self.subTest(encoding=encoding):
                compressed = compress_payload(encoding, self.payload, level)
                self.assertNotEqual(compressed, self.payload)
                self.assertEqual(
                    decompress_payload(encoding, compressed), self.payload
                )

    def test_compression_is_deterministic(self) -> None:
        first = compress_payload("br", self.payload, 5)
        second = compress_payload("br", self.payload, 5)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith(b"BR01"))

    def test_invalid_br_stream_is_rejected(self) -> None:
        with self.assertRaises(CodecError):
            decompress_payload("br", b"not-a-br-stream")


if __name__ == "__main__":
    unittest.main()

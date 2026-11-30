from __future__ import annotations

import unittest

from rtfilter.bloom import BloomFilter, BloomSpec
from rtfilter.errors import FilterDeserializationError


class BloomFilterTest(unittest.TestCase):
    def test_memory_bound_and_no_false_negatives(self) -> None:
        spec = BloomSpec(
            capacity=512,
            target_false_positive_rate=0.01,
            memory_limit_bytes=2048,
            seed="unit-test",
        )
        keys = [f"key-{index:04d}" for index in range(512)]
        bloom = BloomFilter.create(spec, keys)
        self.assertLessEqual(bloom.bit_memory_bytes, spec.memory_limit_bytes)
        self.assertGreaterEqual(bloom.hash_count, 1)
        for key in keys:
            self.assertIn(key, bloom)

    def test_roundtrip_is_stable(self) -> None:
        spec = BloomSpec(128, 0.01, 4096, "roundtrip")
        keys = [str(index) for index in range(100)]
        bloom = BloomFilter.create(spec, keys)
        blob = bloom.to_bytes()
        restored = BloomFilter.from_bytes(blob)
        self.assertEqual(restored.bit_count, bloom.bit_count)
        self.assertEqual(restored.hash_count, bloom.hash_count)
        for key in keys:
            self.assertIn(key, restored)
        self.assertEqual(restored.to_bytes(), blob)
        self.assertEqual(restored.version_id(), bloom.version_id())

    def test_corrupted_stream_is_rejected(self) -> None:
        bloom = BloomFilter.create(BloomSpec(64, 0.01, 4096, "bad"), ["a", "b"])
        blob = bloom.to_bytes()
        with self.assertRaises(FilterDeserializationError):
            BloomFilter.from_bytes(blob[:-1] + bytes([(blob[-1] ^ 0xFF)]))
        with self.assertRaises(FilterDeserializationError):
            BloomFilter.from_bytes(b"not-a-filter")

    def test_false_positive_audit(self) -> None:
        members = {str(index) for index in range(0, 100, 2)}
        bloom = BloomFilter.create(BloomSpec(64, 0.05, 2048, "audit"), members)
        fact_keys = [str(index) for index in range(0, 300)]
        audit = bloom.audit(fact_keys, members)
        self.assertEqual(audit.fact_key_samples, 300)
        self.assertEqual(
            audit.non_member_samples,
            sum(1 for key in fact_keys if key not in members),
        )
        self.assertGreaterEqual(audit.false_positive_samples, 0)
        self.assertLessEqual(audit.false_positive_samples, audit.non_member_samples)
        self.assertAlmostEqual(
            audit.false_positive_rate,
            audit.false_positive_samples / audit.non_member_samples,
        )


if __name__ == "__main__":
    unittest.main()

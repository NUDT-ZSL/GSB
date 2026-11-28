import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payclear_inspect.rng import DeterministicRNG


class DeterministicRNGTest(unittest.TestCase):
    def test_same_seed_same_sequence(self):
        left = DeterministicRNG(42)
        right = DeterministicRNG(42)
        self.assertEqual(
            [left.next_u64() for _ in range(16)],
            [right.next_u64() for _ in range(16)],
        )

    def test_bytes_length_and_stability(self):
        first = DeterministicRNG(7).bytes(100)
        second = DeterministicRNG(7).bytes(100)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 100)

    def test_randrange_bounds(self):
        rng = DeterministicRNG(99)
        for _ in range(500):
            value = rng.randrange(3, 7)
            self.assertGreaterEqual(value, 3)
            self.assertLess(value, 7)

    def test_child_streams_differ_and_repeat(self):
        parent_a = DeterministicRNG(123)
        parent_b = DeterministicRNG(123)
        stream_a = parent_a.child("alpha").bytes(32)
        stream_b = parent_b.child("beta").bytes(32)
        self.assertNotEqual(stream_a, stream_b)
        self.assertEqual(
            stream_a, DeterministicRNG(123).child("alpha").bytes(32)
        )


if __name__ == "__main__":
    unittest.main()

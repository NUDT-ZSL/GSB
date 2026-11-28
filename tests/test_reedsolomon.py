import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payclear_inspect import galois, reedsolomon


class GaloisFieldTest(unittest.TestCase):
    def test_log_exp_tables(self):
        self.assertEqual(galois.EXP[0], 1)
        self.assertEqual(galois.LOG[1], 0)
        # 本原元 2 的 255 次幂回到 1
        self.assertEqual(galois.EXP[255], 1)

    def test_mul_inverse_identity(self):
        for value in range(1, 256):
            self.assertEqual(galois.mul(value, galois.inverse(value)), 1)
        self.assertEqual(galois.mul(0, 200), 0)

    def test_matrix_invert(self):
        matrix = reedsolomon.cauchy_matrix(4, 4)
        inverse = galois.invert(matrix)
        product = [
            [
                _dot(row, [inverse[row_index][col_index]
                           for row_index in range(4)])
                for col_index in range(4)
            ]
            for row in matrix
        ]
        for index in range(4):
            for other in range(4):
                self.assertEqual(product[index][other],
                                 1 if index == other else 0)


def _dot(row, column):
    total = 0
    for a, b in zip(row, column):
        total ^= galois.mul(a, b)
    return total


class ReedSolomonTest(unittest.TestCase):
    def setUp(self):
        self.k = 4
        self.m = 2
        self.block_size = 16
        self.data = [
            bytes((index * 7 + shift) % 256 for shift in range(self.block_size))
            for index in range(self.k)
        ]
        self.shards = reedsolomon.encode(self.data, self.m)

    def test_encode_systematic(self):
        for index in range(self.k):
            self.assertEqual(self.shards[index], self.data[index])
        self.assertEqual(len(self.shards), self.k + self.m)

    def test_recover_single_data_block(self):
        shards = list(self.shards)
        shards[2] = None
        recovered = reedsolomon.reconstruct(
            shards, [2], self.k, self.m, stripe_index=0
        )
        self.assertEqual(recovered[2], self.data[2])

    def test_recover_multiple_data_blocks_same_stripe(self):
        shards = list(self.shards)
        shards[0] = None
        shards[3] = None
        recovered = reedsolomon.reconstruct(
            shards, [0, 3], self.k, self.m, stripe_index=0
        )
        self.assertEqual(recovered[0], self.data[0])
        self.assertEqual(recovered[3], self.data[3])

    def test_recover_when_parity_shard_also_bad(self):
        shards = list(self.shards)
        shards[1] = None
        shards[4] = None  # 一个校验分片同时损坏，仍在容忍上限内
        recovered = reedsolomon.reconstruct(
            shards, [1], self.k, self.m, stripe_index=0
        )
        self.assertEqual(recovered[1], self.data[1])

    def test_over_limit_raises_and_reports_requirement(self):
        shards = list(self.shards)
        for index in (0, 1, 2):
            shards[index] = None
        with self.assertRaises(reedsolomon.UnrecoverableError) as context:
            reedsolomon.reconstruct(
                shards, [0, 1, 2], self.k, self.m, stripe_index=7
            )
        error = context.exception
        self.assertEqual(error.stripe_index, 7)
        self.assertEqual(error.available, 3)
        self.assertEqual(error.required, self.k)


if __name__ == "__main__":
    unittest.main()

"""匈牙利指派算法的小型单元测试（``python -m unittest discover -s tests``）。"""

import unittest

import numpy as np

from pipe_tracker.hungarian import BIG_COST, hungarian_assignment


class TestHungarian(unittest.TestCase):
    def test_square_minimum(self) -> None:
        cost = np.array([[1.0, 2.0], [3.0, 4.0]])
        assign = hungarian_assignment(cost)
        self.assertEqual(assign, [0, 1])
        total = sum(cost[i, assign[i]] for i in range(2))
        self.assertAlmostEqual(total, 5.0)

    def test_swap_is_optimal(self) -> None:
        cost = np.array([[10.0, 1.0], [1.0, 10.0]])
        assign = hungarian_assignment(cost)
        self.assertEqual(assign, [1, 0])

    def test_rectangular_rows_less_than_cols(self) -> None:
        cost = np.array([[1.0, 100.0, 2.0], [100.0, 1.0, 100.0]])
        assign = hungarian_assignment(cost)
        self.assertEqual(assign, [0, 1])

    def test_rectangular_rows_more_than_cols(self) -> None:
        cost = np.array([[1.0, 100.0], [100.0, 1.0], [50.0, 60.0]])
        assign = hungarian_assignment(cost)
        # 三行两列：每行都得到一个列映射（含转置还原），两列各被占用一次
        self.assertEqual(assign, [0, 1, -1])
        # 最优真实匹配应为 行0->列0(1) 与 行1->列1(1)，行2 无真实列
        self.assertEqual(assign[0], 0)
        self.assertEqual(assign[1], 1)

    def test_big_invalid_edges_not_considered_real(self) -> None:
        cost = np.array([[BIG_COST, 0.5], [0.2, BIG_COST]])
        assign = hungarian_assignment(cost)
        self.assertEqual(assign, [1, 0])


if __name__ == "__main__":
    unittest.main()

import unittest

from skill_rank.ranking import increment_partition, rank_partition


class RankingTests(unittest.TestCase):
    def test_row_number_rank_and_tail_windows(self) -> None:
        rows = rank_partition(
            "test",
            [("a", 10), ("b", 8), ("c", 8), ("d", 5)],
            window_width=3,
            quantile=0.5,
        )
        self.assertEqual([row.skill_name for row in rows], ["a", "b", "c", "d"])
        self.assertEqual([row.row_number for row in rows], [1, 2, 3, 4])
        self.assertEqual([row.rank for row in rows], [1, 2, 2, 4])
        self.assertEqual(rows[1].tie_start, 2)
        self.assertEqual(rows[1].tie_size, 2)
        self.assertEqual(rows[2].tie_ordinal, 2)

        self.assertEqual(
            [row.window_quantile for row in rows],
            [8.0, 8.0, 6.5, 5.0],
        )
        self.assertEqual([row.window_start for row in rows], [1, 2, 3, 4])
        self.assertEqual([row.window_end for row in rows], [3, 4, 4, 4])
        self.assertEqual(
            [row.is_tail_window for row in rows], [False, False, True, True]
        )
        self.assertEqual([row.window_size for row in rows], [3, 3, 2, 1])

    def test_incremental_update_relabels_tie_group(self) -> None:
        old_rows = rank_partition(
            "test",
            [("a", 10), ("b", 8), ("c", 8), ("d", 5)],
            window_width=4,
            quantile=0.5,
        )
        new_rows, summary = increment_partition(
            "test",
            old_rows,
            {"d": 4},
            window_width=4,
            quantile=0.5,
            merge_policy="sum",
        )
        self.assertEqual(
            [row.skill_name for row in new_rows], ["a", "d", "b", "c"]
        )
        self.assertEqual([row.row_number for row in new_rows], [1, 2, 3, 4])
        self.assertEqual([row.rank for row in new_rows], [1, 2, 3, 3])
        self.assertEqual(new_rows[2].tie_start, 3)
        self.assertEqual(new_rows[2].tie_size, 2)
        self.assertEqual(summary.sequence_offset, 0)
        self.assertEqual(summary.resorted_element_count, 3)
        self.assertEqual(summary.reorder_old_start, 2)
        self.assertEqual(summary.reorder_old_end, 4)
        self.assertEqual(summary.reorder_new_start, 2)
        self.assertEqual(summary.reorder_new_end, 4)
        moved_names = {move.skill_name for move in summary.moves}
        self.assertEqual(moved_names, {"b", "c", "d"})

    def test_inserted_tie_keeps_competition_rank(self) -> None:
        old_rows = rank_partition(
            "test",
            [("a", 10), ("b", 8), ("c", 8), ("d", 5)],
            window_width=2,
            quantile=0.5,
        )
        new_rows, summary = increment_partition(
            "test",
            old_rows,
            {"e": 8},
            window_width=2,
            quantile=0.5,
            merge_policy="sum",
        )
        self.assertEqual([row.skill_name for row in new_rows], ["a", "b", "c", "e", "d"])
        self.assertEqual([row.rank for row in new_rows], [1, 2, 2, 2, 5])
        self.assertEqual(summary.sequence_offset, 1)
        self.assertEqual(summary.resorted_element_count, 4)


if __name__ == "__main__":
    unittest.main()

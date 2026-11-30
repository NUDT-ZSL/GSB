import unittest

from smt.corpus import Alignment, ParallelPair
from smt.errors import E_EMPTY_SENTENCE, E_SEG_OVERFLOW, ErrorCollector
from smt.phrasetable import ExtractionConfig, PhraseTable
from smt.segment import (
    FALLBACK_CHAR,
    FALLBACK_TOKEN,
    build_position_options,
    enumerate_segmentations,
    greedy_fallback_segmentation,
)


def build_table():
    table = PhraseTable(ExtractionConfig())
    pairs = [
        ParallelPair(1, ("我", "爱"), ("i", "love"), 1),
        ParallelPair(2, ("猫",), ("cat",), 2),
    ]
    table.build(
        pairs,
        {
            1: Alignment(1, ((0, 0), (1, 1)), 1),
            2: Alignment(2, ((0, 0),), 2),
        },
        ErrorCollector(),
    )
    return table


class SegmentTests(unittest.TestCase):
    def setUp(self):
        self.table = build_table()
        self.errors = ErrorCollector()

    def test_full_segmentation_enumeration(self):
        segs = enumerate_segmentations(
            ("我", "爱", "猫"), self.table, self.errors
        )
        # 至少包含整短语切分与词级切分两条路径
        spans = [
            [option.src_span for option in seg.options] for seg in segs
        ]
        self.assertIn([(0, 1), (2, 2)], spans)
        self.assertIn([(0, 0), (1, 1), (2, 2)], spans)
        self.assertTrue(all(seg.options for seg in segs))

    def test_oov_token_and_char_fallback(self):
        options = build_position_options(("企鹅",), self.table)
        fallbacks = {option.fallback for option in options[0]}
        self.assertIn(FALLBACK_TOKEN, fallbacks)
        self.assertIn(FALLBACK_CHAR, fallbacks)
        char_sources = {
            option.source
            for option in options[0]
            if option.fallback == FALLBACK_CHAR
        }
        self.assertEqual(char_sources, {("企",), ("鹅",)})

    def test_oov_recorded_in_segmentation(self):
        segs = enumerate_segmentations(
            ("我", "爱", "企鹅"), self.table, self.errors
        )
        self.assertTrue(segs)
        token_fallback = [
            seg
            for seg in segs
            if any(kind == FALLBACK_TOKEN for _, kind in seg.oov_fragments)
        ]
        self.assertTrue(token_fallback)

    def test_empty_sentence_reports_error(self):
        result = enumerate_segmentations((), self.table, self.errors, sid=7)
        self.assertEqual(result, [])
        self.assertIn(E_EMPTY_SENTENCE, self.errors.codes())

    def test_overflow_truncation_keeps_complete_path(self):
        table = PhraseTable(ExtractionConfig(max_phrase_len=5))
        # 每个词都有两条译文，切分路径随句长指数增长，触发上限截断
        pairs = [
            ParallelPair(
                i, (f"w{i}",), (f"t{i}",), i
            )
            for i in range(1, 9)
        ]
        pairs += [
            ParallelPair(i + 8, (f"w{i}",), (f"u{i}",), i + 8)
            for i in range(1, 9)
        ]
        table.build(
            pairs,
            {
                i: Alignment(i, ((0, 0),), i)
                for i in range(1, 17)
            },
            ErrorCollector(),
        )
        tokens = tuple(f"w{i}" for i in range(1, 9))
        segs = enumerate_segmentations(
            tokens, table, self.errors, max_segmentations=20
        )
        self.assertIn(E_SEG_OVERFLOW, self.errors.codes())
        self.assertTrue(segs)

    def test_greedy_always_covers_full_sentence(self):
        seg = greedy_fallback_segmentation(
            ("我", "爱", "未知词"), self.table
        )
        covered = sum(len(option.source) for option in seg.options)
        self.assertEqual(covered, 3)


if __name__ == "__main__":
    unittest.main()

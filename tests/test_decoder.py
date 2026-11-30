import unittest

from smt.corpus import Alignment, ParallelPair
from smt.decoder import (
    DecoderConfig,
    beam_search,
    decode_sentence,
    reference_decode,
)
from smt.errors import E_DECODE_FAILED, ErrorCollector
from smt.langmodel import LanguageModel
from smt.phrasetable import ExtractionConfig, PhraseTable


def build_components():
    table = PhraseTable(ExtractionConfig())
    pairs = [
        ParallelPair(1, ("我", "爱", "猫"), ("i", "love", "cats"), 1),
        ParallelPair(2, ("我", "爱", "狗"), ("i", "love", "dogs"), 2),
        ParallelPair(3, ("大", "猫"), ("big", "cat"), 3),
        ParallelPair(4, ("大", "猫"), ("large", "cat"), 4),
    ]
    table.build(
        pairs,
        {
            1: Alignment(1, ((0, 0), (1, 1), (2, 2)), 1),
            2: Alignment(2, ((0, 0), (1, 1), (2, 2)), 2),
            3: Alignment(3, ((0, 0), (1, 1)), 3),
            4: Alignment(4, ((0, 0), (1, 1)), 4),
        },
        ErrorCollector(),
    )
    model = LanguageModel(order=3)
    model.train(
        [
            ("i", "love", "cats"),
            ("i", "love", "dogs"),
            ("big", "cat"),
            ("large", "cat"),
        ]
    )
    return table, model


class DecoderTests(unittest.TestCase):
    def setUp(self):
        self.table, self.model = build_components()
        self.config = DecoderConfig(beam_size=10, nbest=4)

    def test_nbest_sorted_monotonically(self):
        candidates = beam_search(
            ("我", "爱", "猫"), self.table, self.model, self.config
        )
        scores = [c.total_score for c in candidates]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(len(candidates), len({c.translation for c in candidates}))

    def test_score_components_reconstruct_total(self):
        candidates = beam_search(
            ("我", "爱", "猫"), self.table, self.model, self.config
        )
        top = candidates[0]
        rebuilt = (
            self.config.weight_tm * top.tm_score
            + self.config.weight_lm * top.lm_score
            + top.oov_score
            - top.phrase_penalty_total
            - top.word_penalty_total
        )
        self.assertAlmostEqual(rebuilt, top.total_score)

    def test_beam_matches_reference_exhaustive(self):
        for tokens in [
            ("我", "爱", "猫"),
            ("我", "爱", "狗"),
            ("大", "猫"),
            ("我", "大", "猫"),
        ]:
            beam = [
                (c.translation, round(c.total_score, 12))
                for c in beam_search(tokens, self.table, self.model, self.config)
            ]
            ref = [
                (c.translation, round(c.total_score, 12))
                for c in reference_decode(tokens, self.table, self.model, self.config)
            ]
            self.assertEqual(beam, ref, tokens)

    def test_oov_fallback_produces_partial_result(self):
        errors = ErrorCollector()
        result = decode_sentence(
            ("我", "爱", "企鹅"),
            self.table,
            self.model,
            self.config,
            errors,
            sid=1,
        )
        self.assertEqual(result["status"], "partial")
        self.assertLess(result["phrase_coverage"], 1.0)
        self.assertTrue(result["oov_fragments"])
        self.assertTrue(result["candidates"])

    def test_empty_sentence_fails_gracefully(self):
        errors = ErrorCollector()
        result = decode_sentence(
            (), self.table, self.model, self.config, errors, sid=2
        )
        self.assertEqual(result["status"], "failed")
        self.assertIn(E_DECODE_FAILED, errors.codes())

    def test_legality_check_full_coverage(self):
        result = decode_sentence(
            ("我", "爱", "猫"),
            self.table,
            self.model,
            self.config,
            ErrorCollector(),
            sid=3,
        )
        legality = result["legality"]
        self.assertTrue(all(legality.values()))
        self.assertEqual(result["phrase_coverage"], 1.0)

    def test_alignment_evidence_attached(self):
        candidates = beam_search(
            ("我", "爱", "猫"), self.table, self.model, self.config
        )
        for row in candidates[0].alignment:
            self.assertIn("src_span", row)
            self.assertIn("tgt_tokens", row)
            if not row["is_oov"]:
                self.assertTrue(row["evidence_sids"])
                self.assertTrue(row["evidence_edges"])


if __name__ == "__main__":
    unittest.main()

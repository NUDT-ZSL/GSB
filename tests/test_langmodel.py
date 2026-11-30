import math
import unittest

from smt.langmodel import BOS, EOS, UNK, LanguageModel


class LanguageModelTests(unittest.TestCase):
    def test_add_one_smoothing_unigram(self):
        model = LanguageModel(order=1)
        model.train([("a", "b"), ("a", "c")])
        vocab_size = len(model.vocab)
        # 每个 unigram（含未见词映射的 <unk>）都有严格有限的加一概率
        seen = model.log_prob("a", ())
        unseen = model.log_prob("never-seen", ())
        self.assertTrue(math.isfinite(seen))
        self.assertTrue(math.isfinite(unseen))
        self.assertEqual(unseen, model.log_prob(UNK, ()))
        expected_unseen = math.log(1 / (model.train_tokens + vocab_size))
        self.assertAlmostEqual(unseen, expected_unseen)

    def test_higher_order_and_backoff(self):
        model = LanguageModel(order=3)
        model.train([("a", "b", "c"), ("a", "b", "d")])
        # 未见历史必须回退到更短 n-gram，仍然返回有限分数
        score = model.log_prob("c", ("x", "y"))
        self.assertTrue(math.isfinite(score))

    def test_oov_does_not_drop_candidate(self):
        model = LanguageModel(order=2)
        model.train([("a", "b")])
        score_known = model.sentence_log_prob(("a", "b"))
        score_oov = model.sentence_log_prob(("a", "zzz"))
        self.assertTrue(math.isfinite(score_oov))
        self.assertLess(score_oov, score_known)

    def test_perplexity_finite_and_deterministic(self):
        model = LanguageModel(order=3)
        model.train([("a", "b", "c"), ("a", "b", "d"), ("c", "d", "e")])
        first = model.perplexity()
        second = model.perplexity()
        self.assertTrue(math.isfinite(first))
        self.assertEqual(first, second)

    def test_incremental_append_changes_counts(self):
        model = LanguageModel(order=2)
        model.train([("a", "b"), ("c", "d"), ("e", "f")])
        self.assertEqual(model.ngram_counts.get(("a", "z"), 0), 0)
        # 语料增补：追加一条新句（新句位于末尾，按增量约定整体重算计数）
        affected = model.append_sentences([("a", "z")])
        self.assertTrue(affected)
        self.assertEqual(model.ngram_counts.get(("a", "z"), 0), 1)
        self.assertEqual(model.ngram_counts.get(("a", "b"), 0), 1)
        self.assertIn("z", model.vocab)
        self.assertEqual(model.train_sentences, 4)

    def test_round_trip_snapshot(self):
        from smt.errors import ErrorCollector

        model = LanguageModel(order=2)
        model.train([("a", "b"), ("a", "c")])
        restored = LanguageModel.from_dict(model.to_dict(), ErrorCollector())
        self.assertEqual(restored.order, 2)
        self.assertEqual(restored.ngram_counts, model.ngram_counts)
        self.assertEqual(
            restored.sentence_log_prob(("a", "b")),
            model.sentence_log_prob(("a", "b")),
        )


if __name__ == "__main__":
    unittest.main()

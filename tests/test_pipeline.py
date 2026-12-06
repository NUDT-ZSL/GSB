"""验收测试：多构件混写、否定句、跨句指代样本的计数一致性。"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recycle_tool.lexicon import Lexicon
from recycle_tool.extract import extract_feedback
from recycle_tool.aggregate import aggregate
from recycle_tool.evaluate import load_gold, evaluate
from recycle_tool import segment

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _extract(fb_id):
    lex = Lexicon(DATA)
    with open(os.path.join(DATA, "feedbacks.json"), encoding="utf-8") as f:
        fbs = {x["id"]: x for x in json.load(f)["feedbacks"]}
    return extract_feedback(fbs[fb_id], lex)


class TestSegmentation(unittest.TestCase):
    def test_offsets_align_with_source(self):
        text = "梁体未见明显挠曲，整体外观完好。"
        sents = segment.split_sentences(text)
        self.assertEqual(len(sents), 1)
        sent = sents[0]
        self.assertEqual(text[sent["start"]:sent["end"]], sent["text"])
        tokens = segment.tokenize(sent["text"], sent["start"])
        for t in tokens:
            self.assertEqual(text[t["start"]:t["end"]], t["word"])

    def test_semicolon_splits(self):
        sents = segment.split_sentences("钢筋锈蚀严重，木模板完好；门窗框变形轻微。")
        self.assertEqual(len(sents), 2)


class TestExtraction(unittest.TestCase):
    def test_multi_component_shared_opinion(self):
        # 多构件混写：过梁2条负评 + 楼板2条正评
        res = _extract("F01")
        pairs = {(t["category"], t["opinion"]) for t in res["targets"]}
        self.assertEqual(pairs, {("过梁", "纵向裂缝"), ("过梁", "剥落"),
                                 ("楼板", "良好"), ("楼板", "保留")})

    def test_coordinated_components(self):
        # 并列构件共用同一评价词
        res = _extract("F06")
        pairs = {(t["category"], t["opinion"]) for t in res["targets"]}
        self.assertEqual(pairs, {("砌块", "受潮"), ("过梁", "受潮")})

    def test_negation_flips_polarity(self):
        # 否定句：“未见明显挠曲” 极性翻转，程度副词加权
        res = _extract("F02")
        nao = [t for t in res["targets"] if t["opinion"] == "挠曲"][0]
        self.assertEqual(nao["polarity0"], -1)
        self.assertEqual(nao["polarity"], 1)
        self.assertTrue(nao["negated"])
        self.assertAlmostEqual(nao["intensity"], round(0.6 * 1.2, 4))

    def test_coreference_across_sentences(self):
        # 跨句指代：“它们不宜再用” 回溯到砌块
        res = _extract("F03")
        coref = [t for t in res["targets"] if t["opinion"] == "不宜再用"]
        self.assertEqual(len(coref), 1)
        self.assertEqual(coref[0]["category"], "砌块")
        self.assertEqual(coref[0]["source"], "coreference")

    def test_dangling_opinion(self):
        # 无先行构件 -> 悬空评价
        res = _extract("F08")
        self.assertEqual(len(res["targets"]), 0)
        self.assertEqual(len(res["dangling"]), 1)
        self.assertEqual(res["dangling"][0]["reason_code"], "NO_ANTECEDENT")

    def test_unmapped_candidate_kept(self):
        # 未入词表的候选构件保留，评价标记悬空
        res = _extract("F07")
        words = [c["word"] for c in res["unmapped_candidates"]]
        self.assertIn("挂板", words)
        self.assertTrue(all(d["reason_code"] == "UNMAPPED_COMPONENT" for d in res["dangling"]))

    def test_holder_attribution(self):
        # 同句两种提交方标记逐评价归属
        res = _extract("F05")
        by_op = {t["opinion"]: t["holder"] for t in res["targets"]}
        self.assertEqual(by_op["强度不足"], "监理方")
        self.assertEqual(by_op["完好"], "施工方")

    def test_unknown_holder(self):
        res = _extract("F10")
        self.assertTrue(all(t["holder"] == "来源不明" for t in res["targets"]))


class TestAggregation(unittest.TestCase):
    def _run_all(self):
        lex = Lexicon(DATA)
        with open(os.path.join(DATA, "feedbacks.json"), encoding="utf-8") as f:
            fbs = json.load(f)["feedbacks"]
        results = [extract_feedback(fb, lex) for fb in fbs]
        targets = [t for r in results for t in r["targets"]]
        dangling = [d for r in results for d in r["dangling"]]
        return lex, results, targets, dangling

    def test_summary_counts_consistent(self):
        lex, results, targets, dangling = self._run_all()
        summary, review = aggregate(targets, dangling, lex)
        # 汇总计数与逐条意见一致
        for s in summary:
            items = [t for t in targets if t["category"] == s["category"]]
            self.assertEqual(s["pos_count"], sum(1 for t in items if t["polarity"] > 0))
            self.assertEqual(s["neg_count"], sum(1 for t in items if t["polarity"] < 0))
        # 三档结论均出现
        decisions = {s["decision"] for s in summary}
        self.assertEqual(decisions, {"可再利用", "需复检", "退运"})
        # 悬空评价进入复核清单
        self.assertEqual(sum(1 for r in review if r["type"] == "DANGLING"), len(dangling))

    def test_gold_benchmark(self):
        lex, results, targets, dangling = self._run_all()
        metrics = evaluate(results, load_gold(DATA))
        self.assertGreaterEqual(metrics["pairing"]["f1"], 0.9)
        self.assertGreaterEqual(metrics["polarity_accuracy"], 0.9)


if __name__ == "__main__":
    unittest.main()

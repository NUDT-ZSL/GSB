import unittest

from germplasm_review.config import load_catalog
from germplasm_review.normalization import TermMatcher, normalize_text, normalized_text


class NormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog("data/seed_catalog.json")
        cls.matcher = TermMatcher(cls.catalog)

    def test_aliases_quantities_pos_and_exact_offsets(self):
        text = "现收到黄豆发芽率72%，含水偏高，另附苞谷与红粮各一份。"
        tokens = normalize_text(text, self.matcher)
        for token in tokens:
            self.assertEqual(text[token.start : token.end], token.source)
        normalized = {token.source: token.normalized for token in tokens}
        self.assertEqual(normalized["黄豆"], "大豆")
        self.assertEqual(normalized["苞谷"], "玉米")
        self.assertEqual(normalized["红粮"], "高粱")
        self.assertEqual(normalized["72%"], "72%")
        self.assertEqual(normalized["一份"], "一份")
        self.assertEqual(normalized["含水偏高"], "含水率偏高")
        self.assertTrue(any(token.pos for token in tokens))
        self.assertIn("大豆 发芽率 72%", normalized_text(tokens))

    def test_alias_variants_map_to_same_canonical(self):
        tokens = normalize_text("芸豆和菜豆各一份", self.matcher)
        self.assertEqual([token.normalized for token in tokens if token.kind == "seed"], ["菜豆", "菜豆"])

    def test_whitespace_still_has_aligned_offsets(self):
        text = " 大豆 \n 发芽正常 "
        tokens = normalize_text(text, self.matcher)
        self.assertEqual("".join(token.source for token in tokens), text)
        for token in tokens:
            self.assertEqual(text[token.start : token.end], token.source)


if __name__ == "__main__":
    unittest.main()

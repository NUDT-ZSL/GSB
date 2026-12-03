"""规范化与缓存键构造的单元测试。"""

from __future__ import annotations

import unittest

from tests._helpers import ROOT  # noqa: F401  确保 sys.path 引导
from cache_freshness.normalize import normalize_query, query_terms
from cache_freshness.retrieval import cache_key_for, pair_of


class NormalizeTests(unittest.TestCase):
    def test_casefold_and_fullwidth(self):
        self.assertEqual(normalize_query("CLIMATE"), "climate")
        self.assertEqual(normalize_query("Climate"), "climate")
        self.assertEqual(normalize_query("ＱＵＡＮＴＵＭ"), "quantum")
        self.assertEqual(normalize_query("Ｃｌｉｍａｔｅ"), "climate")

    def test_whitespace_compression(self):
        self.assertEqual(normalize_query("  solar\t energy\n"), "solar energy")
        self.assertEqual(normalize_query("a\u3000\u3000b"), "a b")

    def test_cjk_substring_term(self):
        self.assertEqual(normalize_query("  气候 "), "气候")
        self.assertEqual(query_terms("气候"), ["气候"])
        # 词内空格不会被删除，属于不同规范化文本
        self.assertEqual(normalize_query("气 候"), "气 候")

    def test_idempotent(self):
        value = normalize_query("  ＱＵＡＮＴＵＭ  \t")
        self.assertEqual(normalize_query(value), value)


class CacheKeyTests(unittest.TestCase):
    def test_pair_and_reversal_isolation(self):
        k_zh_en = cache_key_for("zh", "en", "气候", "idx-v1")
        k_en_zh = cache_key_for("en", "zh", "climate", "idx-v1")
        k_reversed_text = cache_key_for("en", "zh", "气候", "idx-v1")
        self.assertNotEqual(k_zh_en, k_en_zh)
        self.assertNotEqual(k_zh_en, k_reversed_text)
        # 同一规范化词、顺序颠倒的语种对也互不共用
        self.assertNotEqual(
            cache_key_for("zh", "en", "quantum", "idx-v1"),
            cache_key_for("en", "zh", "quantum", "idx-v1"),
        )

    def test_index_version_participates(self):
        self.assertNotEqual(
            cache_key_for("zh", "en", "气候", "idx-v1"),
            cache_key_for("zh", "en", "气候", "idx-v2"),
        )

    def test_deterministic_and_readable(self):
        key = cache_key_for("zh", "en", "气候", "idx-v1-20260101")
        self.assertEqual(key, "ck:idx-v1-20260101:zh->en:气候")
        self.assertEqual(pair_of("zh", "en"), "zh->en")


if __name__ == "__main__":
    unittest.main()

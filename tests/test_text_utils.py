from __future__ import annotations

import unittest

from paper_extract.text_utils import caption_kind, caption_label, text_similarity


class TextUtilsTest(unittest.TestCase):
    def test_english_and_chinese_caption_labels(self) -> None:
        self.assertEqual(caption_kind("Figure 2. Architecture"), "figure")
        self.assertEqual(caption_kind("表 3 数据集统计"), "table")
        self.assertEqual(caption_label("Table 1 (continued)", "table"), "1")
        self.assertEqual(caption_label("图 4 收敛曲线", "figure"), "4")

    def test_header_similarity_handles_ocr_noise(self) -> None:
        self.assertGreater(text_similarity("Accuracy (%)", "Accuracy %"), 0.8)
        self.assertLess(text_similarity("Dataset", "Latency (ms)"), 0.5)


if __name__ == "__main__":
    unittest.main()

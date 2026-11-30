from __future__ import annotations

import unittest

from wheel_review.normalization import (
    canonicalize_axle,
    find_axle_mentions,
    normalize_wheel_id,
    parse_iso_or_chinese_date,
    parse_wheel_ids,
)


class NormalizationTests(unittest.TestCase):
    def test_wheel_id_variants(self) -> None:
        self.assertEqual(normalize_wheel_id("LW-023"), "LW-023")
        self.assertEqual(normalize_wheel_id("LW023"), "LW-023")
        self.assertEqual(normalize_wheel_id("轮对023"), "LW-023")
        self.assertEqual(normalize_wheel_id("轮对 23"), "LW-023")
        self.assertEqual(parse_wheel_ids("LW-023、轮对024"), ("LW-023", "LW-024"))

    def test_axle_variants(self) -> None:
        self.assertEqual(canonicalize_axle("第三轴左侧"), "3轴-左")
        self.assertEqual(canonicalize_axle("左侧第3轴"), "3轴-左")
        self.assertEqual(canonicalize_axle("第十二轴右侧"), "12轴-右")
        mentions = find_axle_mentions("左侧第三轴和第四轴右轮")
        self.assertEqual([item.canonical for item in mentions], ["3轴-左", "4轴-右"])

    def test_date_formats(self) -> None:
        self.assertEqual(
            parse_iso_or_chinese_date("检修日期：2024年3月12日").isoformat(),
            "2024-03-12",
        )
        self.assertEqual(
            parse_iso_or_chinese_date("2024/3/12").isoformat(),
            "2024-03-12",
        )
        self.assertIsNone(parse_iso_or_chinese_date("2024年2月30日"))


if __name__ == "__main__":
    unittest.main()

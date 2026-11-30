from __future__ import annotations

import unittest

from wheel_review.extractor import extract_work_order, iter_sentences
from wheel_review.parser import load_work_order, parse_work_order


class ExtractorTests(unittest.TestCase):
    def test_defect_fields_and_offsets(self) -> None:
        work_order = load_work_order("samples/work_orders/WO-2024-001.txt")
        result = extract_work_order(work_order)
        self.assertEqual(len(result.defects), 1)
        defect = result.defects[0]
        self.assertEqual(defect.defect_type, "剥离")
        self.assertEqual(defect.axle_normalized, "3轴-左")
        self.assertEqual(
            defect.dimensions_mm,
            {"length_mm": 25.0, "width_mm": 8.0, "depth_mm": 1.5},
        )
        self.assertEqual(defect.level, 2)
        self.assertEqual(
            work_order.raw_text[defect.evidence_start : defect.evidence_end],
            defect.evidence,
        )
        self.assertEqual(
            [action.state for action in result.actions],
            ["维修中", "复检待定", "已恢复"],
        )

    def test_multiple_defects_are_not_merged(self) -> None:
        work_order = load_work_order("samples/work_orders/WO-2024-003.txt")
        result = extract_work_order(work_order)
        self.assertEqual([event.defect_type for event in result.defects], ["擦伤", "剥离"])
        self.assertEqual([event.level for event in result.defects], [1, 2])
        self.assertEqual(
            [event.time.iso_date for event in result.defects],
            ["2024-03-12", "2024-03-13"],
        )

    def test_unrecognized_items_are_retained(self) -> None:
        work_order = load_work_order("samples/work_orders/WO-2024-004.txt")
        result = extract_work_order(work_order)
        self.assertEqual(len(result.defects), 0)
        self.assertEqual(len(result.unrecognized), 2)
        self.assertIn("凹坑", result.unrecognized[0].reason)
        self.assertIn("未找到轴位", result.unrecognized[1].reason)
        for item in result.unrecognized:
            self.assertEqual(
                work_order.raw_text[item.evidence_start : item.evidence_end],
                item.evidence,
            )

    def test_sentence_offsets(self) -> None:
        sentences = iter_sentences("第一句。第二句；\n第三句")
        self.assertEqual([sentence.text for sentence in sentences], ["第一句。", "第二句；", "第三句"])
        self.assertEqual(sentences[1].start, 4)

    def test_negated_defect_and_failed_recheck_are_not_false_positive(self) -> None:
        work_order = parse_work_order(
            "工单编号：X\n检修日期：2024-03-12\n轮对编号：LW-001\n"
            "叙述：第三轴左侧踏面未发现剥离，复测不合格。\n",
            "X.txt",
        )
        result = extract_work_order(work_order)
        self.assertEqual(result.defects, [])
        self.assertEqual(result.unrecognized, [])
        self.assertEqual([action.state for action in result.actions], ["复检待定"])

    def test_shared_sentence_level_is_filled_for_each_defect(self) -> None:
        work_order = parse_work_order(
            "工单编号：X\n检修日期：2024-03-12\n轮对编号：LW-001\n"
            "叙述：第三轴左侧踏面发现擦伤，第四轴右侧踏面发现剥离，"
            "均判定为二级缺陷。\n",
            "X.txt",
        )
        result = extract_work_order(work_order)
        self.assertEqual([event.level for event in result.defects], [2, 2])

    def test_separate_sentence_dimensions_are_not_cross_assigned(self) -> None:
        work_order = parse_work_order(
            "工单编号：X\n检修日期：2024-03-12\n轮对编号：LW-001\n"
            "叙述：第三轴左侧踏面发现擦伤长10mm宽3mm，"
            "第四轴右侧踏面发现剥离长20mm宽5mm，均判定为二级缺陷。\n",
            "X.txt",
        )
        result = extract_work_order(work_order)
        self.assertEqual(
            [event.dimensions_mm for event in result.defects],
            [
                {"length_mm": 10.0, "width_mm": 3.0},
                {"length_mm": 20.0, "width_mm": 5.0},
            ],
        )


if __name__ == "__main__":
    unittest.main()

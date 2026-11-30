from __future__ import annotations

import unittest

from wheel_review.audit import AuditEngine
from wheel_review.parser import load_work_orders, parse_work_order
from wheel_review.rules import load_rule_table


class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = load_rule_table("samples/rules/state_transitions.csv")
        cls.result = AuditEngine(cls.rules).audit(load_work_orders("samples/work_orders"))
        cls.wheels = {
            wheel["wheel_id"]: wheel for wheel in cls.result["wheels"]
        }

    def test_compliant_closed_loop_and_aggregation(self) -> None:
        wheel = self.wheels["LW-023"]
        self.assertEqual(wheel["summary"]["conclusion"], "合规")
        self.assertEqual(wheel["summary"]["defect_event_count"], 1)
        self.assertEqual(wheel["summary"]["timeline_length"], 5)
        self.assertEqual(
            [event["work_order_id"] for event in wheel["timeline"]],
            [
                "WO-2024-001",
                "WO-2024-001",
                "WO-2024-001",
                "WO-2024-001",
                "WO-2024-007",
            ],
        )

    def test_illegal_transition_warning_has_evidence(self) -> None:
        wheel = self.wheels["LW-024"]
        self.assertEqual(wheel["summary"]["conclusion"], "不合规")
        self.assertEqual(len(wheel["warnings"]), 1)
        warning = wheel["warnings"][0]
        self.assertEqual(warning["type"], "illegal_transition")
        self.assertEqual(warning["missing_states"], ["维修中"])
        self.assertEqual(warning["evidence"], "未做镟修，恢复为正常。")
        self.assertIn("R007", warning["message"])

    def test_unrecognized_wheel_is_reported(self) -> None:
        wheel = self.wheels["LW-026"]
        self.assertEqual(wheel["summary"]["conclusion"], "存在风险")
        self.assertEqual(len(wheel["unrecognized"]), 2)
        self.assertEqual(wheel["timeline"], [])

    def test_time_conflicts_are_reported_in_summary(self) -> None:
        reversal = self.wheels["LW-027"]
        overlap = self.wheels["LW-029"]
        self.assertIn("time_reversal", [item["type"] for item in reversal["conflicts"]])
        self.assertIn("time_overlap", [item["type"] for item in overlap["conflicts"]])
        self.assertEqual(reversal["summary"]["conclusion"], "存在风险")
        self.assertEqual(overlap["summary"]["conclusion"], "存在风险")

    def test_same_rule_warning_is_deduplicated_per_wheel(self) -> None:
        first = parse_work_order(
            "工单编号：W1\n检修日期：2024-03-01\n轮对编号：LW-100\n"
            "叙述：第三轴左侧踏面发现裂纹，长10mm，宽1mm，深1mm，三级缺陷。恢复为正常。\n",
            "W1.txt",
        )
        second = parse_work_order(
            "工单编号：W2\n检修日期：2024-03-02\n轮对编号：轮对100\n"
            "叙述：第三轴左侧踏面发现裂纹，长11mm，宽1mm，深1mm，三级缺陷。恢复为正常。\n",
            "W2.txt",
        )
        result = AuditEngine(self.rules).audit([first, second])
        wheel = result["wheels"][0]
        matching = [
            warning
            for warning in wheel["warnings"]
            if warning["rule_id"] == "R007"
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0]["work_order_id"], "W1")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wheel_review.rules import RuleTableError, load_rule_table


class RuleTests(unittest.TestCase):
    def test_load_valid_rules_and_condition(self) -> None:
        table = load_rule_table("samples/rules/state_transitions.csv")
        self.assertGreaterEqual(len(table.rules), 10)
        rule = table.matching("缺陷待处理", "已恢复")[0]
        self.assertFalse(rule.allowed)
        self.assertEqual(rule.required_states, ("维修中",))
        self.assertFalse(rule.condition_met([]))
        self.assertTrue(rule.condition_met(["维修中"]))

    def test_missing_required_column_reports_header_line(self) -> None:
        with self.assertRaises(RuleTableError) as context:
            load_rule_table("samples/rules/invalid_missing_column.csv")
        message = str(context.exception)
        self.assertIn("第 1 行", message)
        self.assertIn("是否允许", message)

    def test_invalid_row_reports_physical_line(self) -> None:
        content = (
            "源状态,目标状态,是否允许,条件说明\n"
            "正常,缺陷待处理,是,\n"
            "缺陷待处理,维修中,也许,\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "rules.csv"
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(RuleTableError) as context:
                load_rule_table(path)
        self.assertIn("第 3 行", str(context.exception))


if __name__ == "__main__":
    unittest.main()

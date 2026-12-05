import unittest

from aqcolumn.expression import (
    parse_expression,
    parse_json,
    parse_string,
    top_level_conjuncts,
)


class ExpressionParserTest(unittest.TestCase):
    def test_string_and_json_are_equivalent(self):
        json_text = (
            '{"op": "and", "nodes": ['
            '{"col": "site_id", "op": "ge", "value": 100},'
            '{"col": "concentration", "op": "le", "value": 0.25},'
            '{"op": "not", "node":'
            ' {"col": "source", "op": "eq", "value": 0}}]}'
        )
        string_text = (
            "site_id >= 100 and concentration <= 0.25 "
            "and not (source == 0)"
        )
        self.assertEqual(
            parse_json(json_text).to_dict(),
            parse_string(string_text).to_dict(),
        )

    def test_auto_detection_and_or_precedence(self):
        node = parse_expression("site_id eq 100 or source eq 1 and concentration gt 0.1")
        self.assertEqual(node.op, "or")
        self.assertEqual(node.nodes[1].op, "and")

    def test_top_level_conjunct_flattening(self):
        node = parse_expression(
            '{"op": "and", "nodes": ['
            '{"op": "and", "nodes": ['
            '{"col": "site_id", "op": "eq", "value": 1},'
            '{"col": "source", "op": "eq", "value": 0}]},'
            '{"col": "concentration", "op": "lt", "value": 0.2}]}'
        )
        conjuncts = top_level_conjuncts(node)
        self.assertEqual(len(conjuncts), 3)

    def test_unknown_column_rejected(self):
        with self.assertRaises(ValueError):
            parse_string("nonexistent eq 1")


if __name__ == "__main__":
    unittest.main()

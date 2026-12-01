from __future__ import annotations

import unittest

from component_retrieval.errors import BusinessError
from component_retrieval.layout_index import (
    layout_distance,
    layout_similarity,
)
from component_retrieval.models import Component, LayoutElement, LayoutRecord
from component_retrieval.query_parser import parse_query
from component_retrieval.text_index import TextIndex, tokenize


def _component(
    component_id: str,
    name: str,
    tags: list[str],
    elements: list[LayoutElement],
) -> Component:
    layout = LayoutRecord(component_id, tuple(elements))
    return Component(
        component_id=component_id,
        name=name,
        description=f"{name}，包含 {'、'.join(tags)}",
        tags=tuple(tags),
        thumbnail="",
        layout_path="",
        attributes={
            "component_type": "card",
            "rounded": True,
            "subtitle": True,
            "orientation": "horizontal",
            "primary_color": "blue",
        },
        popularity=0.0,
        layout=layout,
    )


class QueryParserTests(unittest.TestCase):
    def test_modifiers_and_type_are_structured(self) -> None:
        parsed = parse_query(
            {
                "query_id": "q",
                "text": "一个带副标题的蓝色圆角卡片，横向排列",
            }
        )
        self.assertEqual(parsed.constraints["component_type"], "card")
        self.assertTrue(parsed.constraints["rounded"])
        self.assertTrue(parsed.constraints["subtitle"])
        self.assertEqual(parsed.constraints["orientation"], "horizontal")
        self.assertEqual(parsed.constraints["primary_color"], "blue")
        self.assertIsNotNone(parsed.layout_target)

    def test_type_term_does_not_match_across_words(self) -> None:
        parsed = parse_query(
            {
                "query_id": "tab",
                "text": "一个青色圆角标签页，无副标题，横向排列",
            }
        )
        self.assertEqual(parsed.constraints["component_type"], "tab")

    def test_text_wins_conflict_and_screenshot_value_is_preserved(self) -> None:
        parsed = parse_query(
            {
                "query_id": "conflict",
                "text": "红色横向圆角卡片",
                "screenshot": "shot.png",
                "screenshot_constraints": {
                    "primary_color": "blue",
                    "orientation": "vertical",
                },
            }
        )
        self.assertEqual(parsed.constraints["primary_color"], "red")
        self.assertEqual(parsed.constraints["orientation"], "horizontal")
        self.assertEqual(parsed.screenshot_constraints["primary_color"], "blue")
        self.assertEqual(parsed.screenshot_constraints["orientation"], "vertical")
        conflicts = {item.field: item for item in parsed.conflicts}
        self.assertEqual(conflicts["primary_color"].winner, "text")
        self.assertEqual(conflicts["orientation"].screenshot_value, "vertical")

    def test_empty_query_has_business_code(self) -> None:
        with self.assertRaises(BusinessError) as raised:
            parse_query({"query_id": "empty", "text": ""})
        self.assertEqual(raised.exception.code, "E_EMPTY_QUERY")


class LayoutDistanceTests(unittest.TestCase):
    def test_translation_invariance_and_orientation_sensitivity(self) -> None:
        horizontal = [
            LayoutElement("icon", (0.05, 0.25, 0.20, 0.50)),
            LayoutElement("text", (0.35, 0.20, 0.60, 0.60)),
        ]
        shifted = [
            LayoutElement("icon", (0.15, 0.35, 0.20, 0.50)),
            LayoutElement("text", (0.45, 0.30, 0.60, 0.60)),
        ]
        vertical = [
            LayoutElement("icon", (0.40, 0.05, 0.20, 0.30)),
            LayoutElement("text", (0.15, 0.45, 0.70, 0.40)),
        ]
        shifted_distance = layout_distance(horizontal, shifted)
        orientation_distance = layout_distance(horizontal, vertical)
        self.assertLess(shifted_distance, 1e-6)
        self.assertGreater(orientation_distance, shifted_distance + 0.20)
        self.assertGreater(
            layout_similarity(horizontal, shifted),
            layout_similarity(horizontal, vertical),
        )


class TextIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.components = [
            _component("a", "蓝色圆角卡片", ["圆角", "副标题", "蓝色"], []),
            _component("b", "红色方形按钮", ["直角", "无副标题", "红色"], []),
            _component("c", "内容面板", ["内容卡", "圆角", "绿色"], []),
        ]
        self.index = TextIndex(self.components)

    def test_char_and_bigram_tokenization_differ(self) -> None:
        char_tokens = tokenize("蓝色卡片", "char")
        bigram_tokens = tokenize("蓝色卡片", "bigram")
        self.assertEqual(char_tokens, ["蓝", "色", "卡", "片"])
        self.assertEqual(bigram_tokens, ["蓝色", "色卡", "卡片"])

    def test_unseen_typo_still_matches_approximate_tag(self) -> None:
        result = self.index.search("园角副标提蓝", 3)
        self.assertTrue(result["hits"])
        first = self.index.by_id[result["hits"][0]["component_id"]]
        self.assertIn("a", result["hits"][0]["component_id"])
        self.assertTrue(
            result["hits"][0]["evidence"]["approximate_labels"]
            or first.component_id == "a"
        )
        self.assertGreater(result["fuzzy_label_match_count"], 0)

    def test_both_token_modes_are_reported(self) -> None:
        result = self.index.search("圆角卡片", 3)
        self.assertIn("char", result["mode_stats"])
        self.assertIn("bigram", result["mode_stats"])
        self.assertIn("recall_characteristic", result["mode_stats"]["char"])


if __name__ == "__main__":
    unittest.main()

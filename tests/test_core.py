from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from broadcast_subtitle.bidi import resolve_bidi
from broadcast_subtitle.diagnostics import detect_anomalies
from broadcast_subtitle.font import FontBook
from broadcast_subtitle.layout import layout_subtitle
from broadcast_subtitle.model import Style, Subtitle
from broadcast_subtitle.render import render_layout
from broadcast_subtitle.shaping import shape_text


def _style(**overrides: object) -> Style:
    values = {
        "id": "test",
        "font_family": "DejaVu Sans",
        "font_size": 32,
        "line_height": 44,
        "safe_area": (100, 300, 500, 160),
        "alignment": "start",
        "direction": "auto",
    }
    values.update(overrides)
    return Style(**values)  # type: ignore[arg-type]


class BidiTests(unittest.TestCase):
    def test_number_range_keeps_ltr_order_inside_rtl(self) -> None:
        result = resolve_bidi("قال 24/7 في 08:30")
        self.assertEqual(result.paragraph_direction, "rtl")
        self.assertEqual(result.visual_text, "08:30 يف 24/7 لاق")
        self.assertEqual(result.levels[4:8], [2, 2, 2, 2])

    def test_nested_brackets_and_isolates_are_resolved(self) -> None:
        result = resolve_bidi("a \u2067אבג [123]\u2069 b")
        self.assertNotIn("\u2067", result.visual_text)
        self.assertNotIn("\u2069", result.visual_text)
        self.assertIn("123", result.visual_text)
        self.assertTrue(any(character.level > 0 for character in result.chars))
        pairs = resolve_bidi("a (אבג [123] def) g").bracket_pairs
        self.assertEqual(len(pairs), 2)
        self.assertEqual(pairs[0].opening, "(")
        self.assertEqual(pairs[1].opening, "[")

    def test_numbers_adjacent_to_rtl_run_follow_uba_neutral_rules(self) -> None:
        result = resolve_bidi("abc שלום 123")
        self.assertEqual(result.paragraph_direction, "ltr")
        self.assertEqual(result.visual_text, "abc 123 םולש")

    def test_unmatched_bracket_is_diagnosable(self) -> None:
        result = resolve_bidi("[القدس)")
        categories = [item.category for item in result.anomalies]
        self.assertEqual(categories.count("bidi_bracket_unmatched"), 2)

    def test_cross_level_bracket_pair_is_attributed(self) -> None:
        result = resolve_bidi("(abc\u202b)\u202c")
        self.assertIn(
            "bidi_bracket_level_mismatch",
            {item.category for item in result.anomalies},
        )


class ShapingTests(unittest.TestCase):
    def test_arabic_context_forms_and_widths(self) -> None:
        result = shape_text("ببب", _style(direction="rtl", alignment="right"))
        self.assertEqual(
            [glyph.form for glyph in result.glyphs],
            ["initial", "medial", "final"],
        )
        self.assertTrue(all(glyph.shaped_char != glyph.char for glyph in result.glyphs))
        self.assertTrue(all(glyph.advance > 0 for glyph in result.glyphs))

    def test_zwnj_breaks_joining_but_zwj_does_not(self) -> None:
        broken = shape_text("ب\u200cب", _style(direction="rtl"))
        joined = shape_text("ب\u200dب", _style(direction="rtl"))
        self.assertEqual([glyph.form for glyph in broken.glyphs], ["isolated", "isolated"])
        self.assertEqual([glyph.form for glyph in joined.glyphs], ["initial", "final"])

    def test_hebrew_is_reordered_but_not_substituted(self) -> None:
        result = shape_text("אבג", _style(direction="rtl", alignment="right"))
        self.assertEqual(result.bidi.visual_text, "גבא")
        self.assertEqual([glyph.shaped_char for glyph in result.glyphs], ["א", "ב", "ג"])
        self.assertEqual({glyph.form for glyph in result.glyphs}, {"isolated"})

    def test_missing_glyph_uses_marker(self) -> None:
        result = shape_text("A\U0010ffffB", _style())
        missing = [glyph for glyph in result.glyphs if glyph.missing]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].render_char, "\u25a1")
        self.assertEqual(result.missing_count, 1)


class LayoutAndRenderTests(unittest.TestCase):
    def test_wrap_uses_advances_and_avoids_joining_breaks(self) -> None:
        style = _style(
            font_size=34,
            line_height=48,
            safe_area=(100, 250, 300, 240),
            alignment="right",
            direction="rtl",
        )
        cue = Subtitle(
            "cue",
            0,
            4_000,
            "مرحبًا بكم في نشرة الإذاعة الدولية مع تقارير ميدانية مباشرة.",
            "test",
            "ar",
        )
        layout = layout_subtitle(cue, style)
        self.assertGreater(len(layout.lines), 1)
        self.assertTrue(all(line.width <= 300.0001 for line in layout.lines))
        for previous, current in zip(layout.lines, layout.lines[1:]):
            self.assertLessEqual(previous.logical_end, current.logical_start)
            before = cue.text[current.logical_start - 1]
            self.assertTrue(before.isspace() or current.forced_join_break)
        face = FontBook().face(style)
        for index, line in enumerate(layout.lines):
            self.assertEqual(
                line.baseline_y,
                round(250 + face.ascent + index * style.line_height),
            )
            self.assertAlmostEqual(
                line.x_end,
                style.safe_area[0] + style.safe_area[2],
                places=4,
            )

    def test_mark_bitmap_and_pixel_determinism(self) -> None:
        style = _style(
            font_size=42,
            line_height=58,
            safe_area=(100, 250, 700, 160),
            alignment="right",
            direction="rtl",
        )
        cue = Subtitle("cue", 0, 3_000, "مرحبًا بكم", "test", "ar")
        layout = layout_subtitle(cue, style)
        marks = [glyph for glyph in layout.glyphs if glyph.form == "transparent"]
        self.assertEqual(len(marks), 1)
        self.assertIsNotNone(marks[0].ink_bbox)
        self.assertLessEqual(
            marks[0].ink_bbox[2] - marks[0].ink_bbox[0],
            style.font_size,
        )
        with tempfile.TemporaryDirectory() as directory:
            first = render_layout(layout, Path(directory) / "first.png")
            second = render_layout(layout, Path(directory) / "second.png")
            self.assertEqual(first.image_sha256, second.image_sha256)
            self.assertEqual(
                first.image_sha256,
                render_layout(layout).image_sha256,
            )
            self.assertEqual(
                (Path(directory) / "first.png").read_bytes(),
                (Path(directory) / "second.png").read_bytes(),
            )
            self.assertEqual(
                [glyph.to_dict() for glyph in first.glyphs],
                [glyph.to_dict() for glyph in second.glyphs],
            )
            self.assertTrue(all(glyph.layout_glyph.cell_bbox for glyph in first.glyphs))

    def test_anomalies_include_bracket_missing_and_orphan(self) -> None:
        style = _style(
            font_size=32,
            line_height=44,
            safe_area=(0, 0, 150, 140),
            alignment="right",
            direction="rtl",
        )
        cue = Subtitle(
            "cue",
            0,
            2_000,
            "تغطية [القدس) \U0010ffff .",
            "test",
            "ar",
        )
        layout = layout_subtitle(cue, style)
        categories = {item.category for item in detect_anomalies(cue, layout)}
        self.assertIn("bidi_bracket_unmatched", categories)
        self.assertIn("missing_glyph", categories)
        self.assertTrue(
            {"orphan_line_start", "orphan_line_end"} & categories
        )


if __name__ == "__main__":
    unittest.main()

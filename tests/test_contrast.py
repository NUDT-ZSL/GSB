import numpy as np

from studio_render import contrast as cm
from studio_render.model import TextSpec


def test_wcag_contrast_known_values():
    black = np.array([0, 0, 0], dtype=np.float64)
    white = np.array([255, 255, 255], dtype=np.float64)
    ratio = float(cm.contrast_ratio(white, black))
    assert abs(ratio - 21.0) < 1e-6
    same = float(cm.contrast_ratio(black, black))
    assert abs(same - 1.0) < 1e-9


def test_contrast_grade_bands():
    assert cm.contrast_grade(7.5) == "AAA"
    assert cm.contrast_grade(5.0) == "AA"
    assert cm.contrast_grade(3.5) == "AA_large"
    assert cm.contrast_grade(2.0) == "fail"


def test_readable_threshold_depends_on_font_size():
    assert cm.readable_threshold(20) == 3.0
    assert cm.readable_threshold(14) == 4.5


def test_project_report_flags_small_language_failure(project, engine):
    result = engine.render_frame(project, 0)
    by_lang = {entry["lang"]: entry for entry in result["readability"]}
    zh = by_lang["zh"]
    assert zh["readable"] is False
    assert zh["grade"] == "fail"
    assert zh["failures"], "expected explicit sub-threshold positions"
    failure = zh["failures"][0]
    assert {"glyph_index", "character", "position",
            "contrast_ratio", "required_ratio"} <= failure.keys()
    assert failure["contrast_ratio"] < failure["required_ratio"]


def test_long_text_tail_outside_safe_area_is_evaluated(project, engine):
    result = engine.render_frame(project, 0)
    by_lang = {entry["lang"]: entry for entry in result["readability"]}
    # Arabic and Chinese samples intentionally run past a safe-area edge.
    assert by_lang["ar"]["glyphs_outside_safe_area"] >= 1
    outside = [f for e in result["readability"]
               for f in e["failures"]
               if f["position"]["outside_safe_area"]]
    assert outside, "tail glyphs outside the safe area must be judged too"


def test_report_contains_required_identity_fields(project, engine):
    result = engine.render_frame(project, 0)
    entry = result["readability"][0]
    assert entry["lang"] == "en"
    assert entry["text"] == project.texts[0].text
    assert entry["font_size"] == project.texts[0].font_size


def test_foreground_color_drives_ratio():
    bg = np.zeros((40, 200, 3), dtype=np.float64)
    spec = TextSpec(
        id="t", lang="en", text="AB", font_size=20, origin=(4, 4),
        color=(255, 255, 255, 255), bar_id="bar",
    )
    entry = cm.analyze_text(spec, bg, (0, 0, 200, 40))
    assert entry["min_contrast_ratio"] > 15

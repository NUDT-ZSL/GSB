import numpy as np

from studio_render.raster import rasterize_element, flatten_contour
from studio_render import text as text_mod


def test_rectangle_coverage_is_opaque_inside_and_zero_outside(project):
    bar = project.element("bar_en")
    coverage, notes = rasterize_element(
        bar, project.frame.width, project.frame.height,
        project.frame.safe_area,
    )
    assert coverage.dtype == np.float32
    assert coverage[300, 100] == 1.0
    assert coverage[0, 0] == 0.0
    assert "fully_outside_safe_area" not in notes


def test_offscreen_path_flagged_and_produces_no_ink(project):
    offscreen = project.element("card_offscreen")
    coverage, notes = rasterize_element(
        offscreen, project.frame.width, project.frame.height,
        project.frame.safe_area,
    )
    assert "fully_outside_safe_area" in notes
    assert float(coverage.sum()) == 0.0


def test_self_intersecting_path_is_annotated(project):
    bowtie = project.element("card_bowtie")
    _, notes = rasterize_element(
        bowtie, project.frame.width, project.frame.height,
        project.frame.safe_area,
    )
    assert "self_intersecting_path" in notes


def test_hole_orientation_annotation(project):
    card = project.element("card_main")
    _, notes = rasterize_element(
        card, project.frame.width, project.frame.height,
        project.frame.safe_area,
    )
    assert "hole_orientation_inconsistent" in notes


def test_bezier_contours_flatten_to_closed_polygons(project):
    card = project.element("card_main")
    for contour in card.contours:
        poly = flatten_contour(contour)
        assert poly.shape[0] >= 3
        assert poly.shape[1] == 2


def test_evenodd_and_nonzero_rules_both_supported(project):
    assert project.element("card_bezel").fill_rule == "evenodd"
    assert project.element("card_main").fill_rule == "nonzero"
    for element in project.paths:
        coverage, _ = rasterize_element(
            element, project.frame.width, project.frame.height,
            project.frame.safe_area,
        )
        assert float(coverage.max()) <= 1.0


def test_text_rasterizes_to_ink_and_is_deterministic(project):
    spec = project.texts[0]
    element = text_mod.text_to_element(spec)
    c1, _ = rasterize_element(
        element, project.frame.width, project.frame.height,
        project.frame.safe_area,
    )
    c2, _ = rasterize_element(
        element, project.frame.width, project.frame.height,
        project.frame.safe_area,
    )
    assert np.array_equal(c1, c2)
    assert c1.sum() > 0


def test_safe_area_clips_composited_ink(project, engine):
    result = engine.render_frame(project, 0)
    composed = result["composed"]
    sx0, sy0, sx1, sy1 = project.frame.safe_area
    # Pixels strictly outside the safe area retain the raw background.
    background = result["background"]
    assert np.array_equal(composed[0:sy0, :], background[0:sy0, :])
    assert np.array_equal(composed[:, 0:sx0], background[:, 0:sx0])

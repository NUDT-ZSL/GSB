"""Req 6: independent reference locator cross-check."""

import ast
import inspect

from acoustic_inspector import reference_locator
from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis


def test_reference_locator_is_implementation_independent():
    source = inspect.getsource(reference_locator)
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    forbidden = {"acoustic_inspector.detection", "acoustic_inspector.matching"}
    assert not (imported & forbidden)
    assert "detection" not in " ".join(imported)
    assert "matching" not in " ".join(imported)


def test_cross_check_scores_agree_on_mixed_scenario():
    result = run_analysis(generate_survey(scenario="mixed"))
    cross = result["reference_cross_check"]
    assert cross["compared"] > 0
    assert cross["matched_pairs"] == cross["compared"]
    diffs = [p["score_diff"] for p in cross["pairs"] if p["score_diff"] is not None]
    assert diffs and max(diffs) < 0.2


def test_boundary_sample_scores_are_comparable():
    result = run_analysis(generate_survey(scenario="boundary"))
    cross = result["reference_cross_check"]
    boundary_pairs = [
        p
        for p in cross["pairs"]
        if p["component_id"] in {"wood_panel_a", "gypsum_panel_b"}
    ]
    assert len(boundary_pairs) == 2
    for pair in boundary_pairs:
        assert pair["reference_score"] is not None
        assert pair["score_diff"] < 0.2
    # both implementations rank wood_panel_a above gypsum_panel_b
    by_component = {p["component_id"]: p for p in boundary_pairs}
    assert (
        by_component["wood_panel_a"]["main_score"]
        > by_component["gypsum_panel_b"]["main_score"]
    )
    assert (
        by_component["wood_panel_a"]["reference_score"]
        > by_component["gypsum_panel_b"]["reference_score"]
    )

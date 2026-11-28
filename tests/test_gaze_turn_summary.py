from __future__ import annotations

import numpy as np
import pytest

from pet_interaction.analysis import analyze_loaded
from pet_interaction.diagnostics import render_diagnostics
from pet_interaction.gaze import RayHit, rank_hits, ray_aabb_intersection
from pet_interaction.generator import generate_project
from pet_interaction.loader import BoundingBox, load_data


@pytest.fixture(scope="module")
def analysis_result():
    return analyze_loaded(load_data(generate_project()))


def test_ray_aabb_intersection_uses_entry_distance() -> None:
    box = BoundingBox(
        prop_id="box",
        minimum=np.asarray([-1.0, -1.0, 4.0]),
        maximum=np.asarray([1.0, 1.0, 6.0]),
    )
    distance = ray_aabb_intersection(
        np.asarray([0.0, 0.0, 0.0]),
        np.asarray([0.0, 0.0, 1.0]),
        box,
    )
    assert distance == pytest.approx(4.0)
    assert (
        ray_aabb_intersection(
            np.asarray([3.0, 0.0, 0.0]),
            np.asarray([0.0, 0.0, 1.0]),
            box,
        )
        is None
    )


def test_gaze_hit_ranking_tie_breaks_by_angle_then_id() -> None:
    hits = [
        RayHit(prop_id="z_prop", distance_m=2.0, angle_rad=0.2, score=0.9),
        RayHit(prop_id="b_prop", distance_m=2.0, angle_rad=0.1, score=0.9),
        RayHit(prop_id="a_prop", distance_m=2.0, angle_rad=0.1, score=0.9),
        RayHit(prop_id="closer_angle", distance_m=3.0, angle_rad=0.05, score=0.8),
    ]
    ranked = rank_hits(hits)
    assert [hit.prop_id for hit in ranked[:3]] == ["a_prop", "b_prop", "z_prop"]
    assert ranked[-1].prop_id == "closer_angle"


def test_generated_turns_follow_expected_state_machine(analysis_result) -> None:
    turns = analysis_result["turns"]
    assert len(turns) == 3
    assert [turn["initiation_frame"] for turn in turns] == [15, 65, 110]
    assert [turn["response_frame"] for turn in turns] == [17, 67, 112]
    assert [turn["end_frame"] for turn in turns] == [42, 92, None]
    assert [turn["gaze_hold_frames"] for turn in turns] == [27, 27, 40]

    merged_candidates = [
        candidate for candidate in analysis_result["candidates"] if candidate["decision"] == "merged"
    ]
    assert len(merged_candidates) == 1
    assert merged_candidates[0]["candidate_id"] == "cand_0002"
    assert merged_candidates[0]["merged_into_turn_id"] == "turn_0001"

    first = turns[0]
    first_states = {item["frame"]: item["state"] for item in first["status_trajectory"]}
    assert first_states[15] == "initiated"
    assert first_states[17] == "engaged"
    assert first_states[42] == "ended"
    assert first["key_frames"]["initiation"] == 15
    assert first["key_frames"]["response"] == 17
    assert first["key_frames"]["end"] == 42
    assert any(item["frame"] == 30 for item in first["key_frames"]["gesture_target_changes"])
    assert any(item["frame"] == 35 for item in first["key_frames"]["gesture_target_changes"])


def test_generated_summary_matches_hand_truth(analysis_result) -> None:
    summary = analysis_result["summary"]
    assert summary["turn_count"] == 3
    assert summary["complete_turn_count"] == 2
    assert summary["completeness_ratio"] == pytest.approx(0.666667)
    assert summary["average_gaze_hold_ms"] == pytest.approx(1044.444)
    assert summary["average_response_delay_ms"] == pytest.approx(66.667)
    assert summary["complete_turn_ids"] == ["turn_0001", "turn_0002"]
    assert summary["incomplete_turn_ids"] == ["turn_0003"]
    assert summary["per_turn"][0]["gaze_hold_ms"] == pytest.approx(900.0)
    assert summary["per_turn"][0]["response_delay_ms"] == pytest.approx(66.667)
    assert summary["per_turn"][2]["missing_stages"] == ["end"]
    assert summary["per_turn"][2]["alerts"] == ["缺少结束阶段"]


def test_diagnostic_view_contains_tracks_vectors_and_evidence(analysis_result) -> None:
    text = render_diagnostics(analysis_result, turn_id="turn_0001")
    assert "turn_0001" in text
    assert "逐帧视线/手势轨迹" in text
    assert "gaze=ball_blue" in text
    assert "gesture=ball_blue(gesture_ball_r1)" in text
    assert "dir=(" in text
    assert "判定依据关键帧" in text
    assert "F015 initiation" in text
    assert "F017 response" in text
    assert "F042 end" in text


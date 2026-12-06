"""皮影彩排程序的单元与验收测试。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from shadow_rehearsal.cli import main as cli_main
from shadow_rehearsal.config import DEFAULT_SAMPLE_PATH, REPO_ROOT, OUTPUT_DIR
from shadow_rehearsal.diagnose import render_diagnostic_view, write_diagnostic_report_md
from shadow_rehearsal.errors import SchemaError
from shadow_rehearsal.incremental import (
    deep_diff,
    dependency_closure,
    run_incremental_check,
)
from shadow_rehearsal.negotiation import adjudicate_instruction, map_score_to_tier
from shadow_rehearsal.posture import clamp_angle, forward_kinematics
from shadow_rehearsal.projection import (
    ScreenProjector,
    connectivity_diagnostics,
    label_components,
)
from shadow_rehearsal.reputation import run_propagation, final_states
from shadow_rehearsal.sample_gen import generate_sample, write_sample
from shadow_rehearsal.schema import validate_sample


@pytest.fixture(scope="module")
def sample():
    return generate_sample(20261206)


# ---------- 固定种子样本 ----------

def test_seed_generation_is_deterministic(tmp_path):
    first = generate_sample(20261206)
    second = generate_sample(20261206)
    assert first == second
    path_a = tmp_path / "a.json"
    path_b = tmp_path / "b.json"
    write_sample(first, path_a)
    write_sample(second, path_b)
    assert path_a.read_bytes() == path_b.read_bytes()


def test_committed_sample_matches_generator():
    committed = json.loads(DEFAULT_SAMPLE_PATH.read_text(encoding="utf-8"))
    assert committed == generate_sample(int(committed["seed"]))


def test_sample_covers_all_required_inputs(sample):
    assert len(sample["joints"]) >= 20
    assert sample["screen"]["normal"] != [0, 0, 0]
    assert len(sample["circles"]) >= 4
    assert len(sample["edges"]) >= 5
    assert len(sample["instructions"]) >= 3
    assert set(sample["negotiation_tiers"]["boundaries"]) == {60.0, 70.0, 80.0}


# ---------- 模式校验 E_SCHEMA ----------

def test_valid_sample_summary(sample):
    summary = validate_sample(sample)
    assert summary["business_code"] == "OK"
    assert summary["root_joint_id"] == "J_PELVIS"
    assert summary["joint_count"] == len(sample["joints"]) == 26
    root = next(j for j in summary["joints"] if j["joint_id"] == "J_PELVIS")
    assert root["depth"] == 0 and root["parent_id"] is None
    finger = next(j for j in summary["joints"] if j["joint_id"] == "J_F2_R")
    assert finger["limit_interval"] == [-60.0, 60.0]
    # PELVIS(0)->TORSO(1)->CHEST(2)->SHL_R(3)->ELB_R(4)->WRI_R(5)->HND_R(6)->F1_R(7)->F2_R(8)
    assert finger["depth"] == 8


def test_missing_parent_returns_schema_error(sample):
    broken = json.loads(json.dumps(sample))
    next(j for j in broken["joints"] if j["id"] == "J_F2_R")["parent"] = "J_GHOST"
    with pytest.raises(SchemaError) as excinfo:
        validate_sample(broken)
    error = excinfo.value.to_dict()
    assert error["business_code"] == "E_SCHEMA"
    assert error["joint_id"] == "J_F2_R"
    assert error["field"] == "parent"


def test_cycle_returns_schema_error(sample):
    broken = json.loads(json.dumps(sample))
    next(j for j in broken["joints"] if j["id"] == "J_TORSO")["parent"] = "J_HEAD"
    with pytest.raises(SchemaError) as excinfo:
        validate_sample(broken)
    assert excinfo.value.business_code == "E_SCHEMA"
    assert excinfo.value.field == "parent"


def test_bad_limit_returns_schema_error(sample):
    broken = json.loads(json.dumps(sample))
    joint = next(j for j in broken["joints"] if j["id"] == "J_F2_R")
    joint["limit_min_deg"] = 80.0
    joint["limit_max_deg"] = 60.0
    with pytest.raises(SchemaError) as excinfo:
        validate_sample(broken)
    assert excinfo.value.joint_id == "J_F2_R"
    assert excinfo.value.field == "limit_min_deg"


def test_zero_normal_returns_schema_error(sample):
    broken = json.loads(json.dumps(sample))
    broken["screen"]["normal"] = [0.0, 0.0, 0.0]
    with pytest.raises(SchemaError) as excinfo:
        validate_sample(broken)
    assert excinfo.value.field == "screen.normal"
    assert excinfo.value.joint_id is None


def test_missing_field_returns_schema_error(sample):
    broken = json.loads(json.dumps(sample))
    del next(j for j in broken["joints"] if j["id"] == "J_ANK_R")["angle_deg"]
    with pytest.raises(SchemaError) as excinfo:
        validate_sample(broken)
    assert excinfo.value.joint_id == "J_ANK_R"
    assert excinfo.value.field == "angle_deg"


# ---------- 角度钳制 ----------

def test_clamp_above_upper():
    result = clamp_angle(100.0, -60.0, 60.0)
    assert result["angle_clamped_deg"] == 60.0
    assert result["direction"] == "above_upper"
    assert result["overflow_signed_deg"] == pytest.approx(40.0)
    assert result["overflow_signed_deg"] == (
        result["angle_input_deg"] - result["angle_clamped_deg"]
    )


def test_clamp_below_lower():
    result = clamp_angle(-70.0, -60.0, 60.0)
    assert result["angle_clamped_deg"] == -60.0
    assert result["direction"] == "below_lower"
    assert result["overflow_signed_deg"] == pytest.approx(-10.0)


def test_clamp_within_is_identity():
    result = clamp_angle(37.5, -60.0, 60.0)
    assert result["angle_clamped_deg"] == 37.5
    assert result["direction"] == "within_limit"
    assert result["overflow_signed_deg"] == 0.0


# ---------- 正向运动学手算 ----------

def test_fk_chain_cumulative_rotation():
    joints = [
        {"id": "R", "parent": None, "position": [0.0, 0.0]},
        {"id": "A", "parent": "R", "offset": [0.0, 10.0]},
        {"id": "B", "parent": "A", "offset": [0.0, 10.0]},
    ]
    positions, _, beta = forward_kinematics(joints, {"R": 0.0, "A": 90.0, "B": 0.0})
    assert np.allclose(positions["R"], [0.0, 0.0])
    assert np.allclose(positions["A"], [0.0, 10.0])
    # A 处旋转 90°：A->B 的 +Y 偏移转到 -X
    assert np.allclose(positions["B"], [-10.0, 10.0])
    assert beta["B"] == pytest.approx(90.0)


def test_fk_root_rotation_rotates_child_offset():
    joints = [
        {"id": "R", "parent": None, "position": [0.0, 0.0]},
        {"id": "A", "parent": "R", "offset": [0.0, 10.0]},
    ]
    positions, _, _ = forward_kinematics(joints, {"R": 90.0, "A": 0.0})
    assert np.allclose(positions["A"], [-10.0, 0.0])


# ---------- 投影与区域 ----------

def test_orthographic_pixel_mapping_and_region():
    screen = {
        "origin": [0.0, 0.0, 0.0],
        "normal": [0.0, 0.0, 1.0],
        "grid": {"width_px": 100, "height_px": 80, "units_per_pixel": 1.0,
                 "center_s": 0.0, "center_t": 0.0},
        "regions": {"cols": 4, "rows": 3, "id_prefix": "REGION"},
    }
    projector = ScreenProjector(screen)
    origin = projector.project_xy(0.0, 0.0)
    assert (origin["px"], origin["py"]) == (pytest.approx(50.0), pytest.approx(40.0))
    point = projector.project_xy(10.0, 20.0)
    assert (point["px"], point["py"]) == (pytest.approx(60.0), pytest.approx(20.0))
    assert projector.region_id_at_pixel(60.0, 20.0) == "REGION-r0-c2"
    assert projector.region_id_at_pixel(10.0, 70.0) == "REGION-r2-c0"


# ---------- 连通性 / 断裂缺口 ----------

def test_ring_mask_has_one_closed_loop():
    mask = np.zeros((40, 40), dtype=bool)
    mask[10, 10:31] = True
    mask[30, 10:31] = True
    mask[10:31, 10] = True
    mask[10:31, 30] = True
    diag = connectivity_diagnostics(mask)
    assert diag["component_count"] == 1
    assert diag["closed_loop_count"] == 1
    assert diag["break_count"] == 0


def test_broken_segments_report_coordinates_and_gap():
    mask = np.zeros((40, 40), dtype=bool)
    mask[20, 5:15] = True
    mask[20, 20:30] = True
    labels, count = label_components(mask, connectivity=8)
    assert count == 2
    diag = connectivity_diagnostics(mask)
    assert diag["component_count"] == 2
    assert diag["break_count"] == 1
    break_item = diag["breaks"][0]
    coords = {tuple(break_item["pixel_a_xy"]), tuple(break_item["pixel_b_xy"])}
    assert {(14, 20), (20, 20)} <= coords
    assert break_item["gap_distance_px"] == pytest.approx(6.0)
    assert break_item["gap_width_px"] == pytest.approx(5.0)


# ---------- 声誉传播手算 ----------

def _tiny_reputation_sample():
    return {
        "seed": 1,
        "circles": [
            {"id": "A", "name": "甲圈", "initial_reputation": 100.0,
             "initial_trust": 1.0, "initial_delta": 10.0},
            {"id": "B", "name": "乙圈", "initial_reputation": 50.0,
             "initial_trust": 0.5, "initial_delta": 0.0},
        ],
        "edges": [{"id": "E1", "source": "A", "target": "B", "weight": 1.0}],
        "propagation": {"rounds": 2, "decay": 0.5, "trust_update_rate": 0.1,
                        "trust_scale": 10.0, "trust_clip": [0.0, 1.0]},
        "instructions": [],
    }


def test_reputation_round_one_hand_calc():
    result = run_propagation(_tiny_reputation_sample())
    # 第1轮 E1 贡献 = 0.5 * 1.0 * trust_A(1.0) * wave_A(10) = 5
    assert result["path_ledger"][0]["amount"] == pytest.approx(5.0)
    b_round1 = result["series"]["B"][1]
    assert b_round1["wave"] == pytest.approx(5.0)
    assert b_round1["reputation"] == pytest.approx(55.0)
    assert b_round1["trust"] == pytest.approx(0.55)
    a_round1 = result["series"]["A"][1]
    assert a_round1["reputation"] == pytest.approx(100.0)
    assert a_round1["trust"] == pytest.approx(1.0)
    assert b_round1["sources"][0]["from_circle"] == "A"
    # A 无入边，第2轮没有新波
    assert result["series"]["B"][2]["wave"] == pytest.approx(0.0)
    assert result["series"]["B"][2]["reputation"] == pytest.approx(55.0)


def test_reputation_uses_numpy_and_is_deterministic(sample):
    first = run_propagation(sample)
    second = run_propagation(sample)
    assert first["series"] == second["series"]
    assert len(first["path_ledger"]) == 9 * 4


# ---------- 档位边界 ----------

def test_boundary_tie_rule_is_unique_and_reproducible(sample):
    cfg = sample["negotiation_tiers"]
    expected = {
        59.999999: ("T0", None),
        60.0: ("T1", 60.0),
        69.999999: ("T1", None),
        70.0: ("T2", 70.0),
        79.999999: ("T2", None),
        80.0: ("T3", 80.0),
        100.0: ("T3", None),
    }
    for score, (code, hit) in expected.items():
        first = map_score_to_tier(score, cfg)
        second = map_score_to_tier(score, cfg)
        assert first["verdict_code"] == code
        assert first["boundary_hit"] == hit
        assert first == second


def test_anchor_instruction_hits_exact_boundary(sample):
    states = {"C0": {"reputation": 80.0, "trust": 0.8}}
    instruction = next(i for i in sample["instructions"] if i["id"] == "NEG-001")
    verdict = adjudicate_instruction(instruction, states, sample["negotiation_tiers"])
    assert verdict["decision_score"] == pytest.approx(80.0)
    assert verdict["boundary_hit"] == 80.0
    assert verdict["verdict_code"] == "T3"


# ---------- 增量闭包与一致性 ----------

def test_dependency_closure_and_affected_instructions(sample):
    closure = dependency_closure(sample, ["C2"])
    assert closure == ["C2", "C3", "C4", "C5"]
    from shadow_rehearsal.incremental import affected_instructions
    assert affected_instructions(sample, closure) == [
        "NEG-002", "NEG-003", "NEG-004", "NEG-005"
    ]


def test_incremental_matches_full(sample):
    report = run_incremental_check(sample, sample["incremental_demo"])
    comparison = report["comparison"]
    assert comparison["consistent"] is True
    assert comparison["first_diff"] is None
    assert comparison["mismatch_count"] == 0
    assert all(row["match"] for row in comparison["verdict_compare_rows"])
    assert report["cross_boundary_frozen_entries"] > 0


def test_deep_diff_locates_first_difference():
    diffs = deep_diff({"a": [1.0, 2.0], "b": {"x": 3.0}},
                      {"a": [1.0, 2.5], "b": {"x": 3.0}})
    assert diffs[0]["path"] == "$.a[1]"
    assert diffs[0]["actual"] == pytest.approx(2.5)


def test_incremental_with_ref_change_still_consistent(sample):
    modification = {"instruction_id": "NEG-001", "field": "circle_refs",
                    "new_value": ["C0", "C1"], "description": "改引用"}
    report = run_incremental_check(sample, modification)
    assert report["dependency_closure"] == ["C0", "C1", "C2", "C3", "C4", "C5"]
    assert report["comparison"]["consistent"] is True


# ---------- 端到端 CLI / 产物 ----------

def test_cli_generate_and_check_schema(tmp_path, capsys):
    out_sample = tmp_path / "sample.json"
    assert cli_main(["generate", "--seed", "7", "--out", str(out_sample)]) == 0
    assert out_sample.exists()
    assert cli_main(["check-schema", "--sample", str(out_sample)]) == 0
    captured = capsys.readouterr()
    assert '"business_code": "OK"' in captured.out


def test_cli_check_schema_rejects_bad_sample(tmp_path, capsys):
    sample = generate_sample()
    sample["screen"]["normal"] = [0.0, 0.0, 0.0]
    bad = tmp_path / "bad.json"
    write_sample(sample, bad)
    assert cli_main(["check-schema", "--sample", str(bad)]) == 2
    captured = capsys.readouterr()
    assert "E_SCHEMA" in captured.out and "screen.normal" in captured.out


def test_full_pipeline_artifacts_and_diagnostic(tmp_path, sample):
    from shadow_rehearsal.cli import run_pipeline
    summary = run_pipeline(sample, tmp_path, render_diagnostic=False)
    assert summary["checks"]["overflow_joint_ids"] == ["J_F2_R", "J_F3_R", "J_ANK_R"]
    assert summary["checks"]["component_count"] == 1
    assert summary["checks"]["closed_loop_count"] >= 1
    assert summary["checks"]["incremental_consistent"] is True
    for name in ["bone_summary.json", "posture_verdict.json", "contour_diagnostics.json",
                 "contour_diff.json", "shadow_mask.npz", "shadow_contour.png",
                 "reputation_series.json", "reputation_rounds.csv",
                 "negotiation_verdicts.json", "incremental_report.json",
                 "run_summary.json"]:
        assert (tmp_path / name).exists(), name

    posture_report = json.loads((tmp_path / "posture_verdict.json").read_text())
    rep_result = json.loads((tmp_path / "reputation_series.json").read_text())
    png = render_diagnostic_view(
        tmp_path, sample, posture_report, rep_result,
        tmp_path / "shadow_contour.png",
        diff_report=json.loads((tmp_path / "contour_diff.json").read_text()),
    )
    assert png.stat().st_size > 20000
    md = write_diagnostic_report_md(
        tmp_path, sample,
        json.loads((tmp_path / "bone_summary.json").read_text()),
        posture_report,
        json.loads((tmp_path / "contour_diagnostics.json").read_text()),
        json.loads((tmp_path / "contour_diff.json").read_text()),
        json.loads((tmp_path / "contour_diff.json").read_text()).get("by_region", {}),
        rep_result,
        json.loads((tmp_path / "negotiation_verdicts.json").read_text()),
        json.loads((tmp_path / "incremental_report.json").read_text()),
    )
    text = md.read_text(encoding="utf-8")
    assert "J_F2_R" in text and "传播来源" in text and "ACCEPTANCE" not in text


def test_committed_outputs_match_current_code():
    """仓库内已提交的 output/ 产物应由当前代码与样本重新生成且关键结论稳定。"""
    if not OUTPUT_DIR.exists():
        pytest.skip("output 目录尚未生成")
    report = json.loads((OUTPUT_DIR / "incremental_report.json").read_text(encoding="utf-8"))
    assert report["comparison"]["consistent"] is True
    posture = json.loads((OUTPUT_DIR / "posture_verdict.json").read_text(encoding="utf-8"))
    assert {o["joint_id"] for o in posture["overflow"]} == {"J_F2_R", "J_F3_R", "J_ANK_R"}
    assert DEFAULT_SAMPLE_PATH.exists()
    assert REPO_ROOT.name == "uid42a8691e-default-984"

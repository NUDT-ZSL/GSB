"""验收测试：固定种子一致性、翻转效果、异常/约束拒绝原因、评分单调性与 Flask 接口。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from spectra_lab import config as cfg
from spectra_lab.attribution import aggregate_attributions, build_attribution_record
from spectra_lab.constraints import evaluate_feasibility
from spectra_lab.rerun_check import compare_run_directories
from spectra_lab.scoring import score_counterfactual
from spectra_lab.seed_data import generate_dataset
from spectra_lab.validation import (
    CODE_HEIGHT_OUT_OF_RANGE,
    CODE_MISSING_POSITION,
    CODE_NEGATIVE_FWHM,
    load_raw_rows,
    validate_rows,
)


@pytest.fixture(scope="module")
def configs():
    return {
        "model": cfg.load_model_config(),
        "instrument": cfg.load_instrument_ranges(),
        "physical": cfg.load_physical_constraints(),
    }


def test_config_tables_present_and_readable(configs):
    instrument = configs["instrument"]["features"]
    assert instrument["peak_pos_hi"]["adjustable_min"] < instrument["peak_pos_hi"]["adjustable_max"]
    assert instrument["peak_height_hi"]["max"] > 0
    assert instrument["fwhm_hi"]["min"] > 0
    codes = {c["code"] for c in configs["physical"]["constraints"]}
    assert {"PHYS_PEAK_ORDER", "PHYS_BASELINE_SLOPE_SIGN"} <= codes
    assert configs["model"]["master_seed"] == 20261204


def test_generator_deterministic(configs):
    first = generate_dataset(configs["model"])
    second = generate_dataset(configs["model"])
    assert [row["sample_id"] for row in first["rows"]] == [row["sample_id"] for row in second["rows"]]
    assert first["rows"] == second["rows"]
    assert first["curves"] == second["curves"]
    assert first["manifest"]["total_rows"] == 278


def test_input_validation_rejects_illegal_rows_with_codes(configs):
    raw_rows = load_raw_rows(cfg.SAMPLE_CSV)
    result = validate_rows(raw_rows, configs["instrument"])
    summary = result.to_summary()
    assert summary["total_rows"] == 278
    assert summary["rejected_samples"] == 12
    assert summary["anomaly_records"] == 12
    counts = summary["business_code_counts"]
    assert counts[CODE_MISSING_POSITION] == 4
    assert counts[CODE_NEGATIVE_FWHM] == 4
    assert counts[CODE_HEIGHT_OUT_OF_RANGE] == 4
    bad_ids = {f"BAD-{i:03d}" for i in range(1, 13)}
    assert set(result.rejected_ids) == bad_ids
    # 每条异常都含字段名与业务码，且高度越界记录携带阈值。
    for anomaly in result.anomalies:
        assert anomaly["field"]
        assert anomaly["business_code"]
        assert anomaly["message_zh"]
    height_anomaly = next(a for a in result.anomalies if a["business_code"] == CODE_HEIGHT_OUT_OF_RANGE)
    assert height_anomaly["threshold"]["max"] == 2.5
    # 合法记录七特征齐全且无非法值。
    for record in result.valid_records:
        for feature in cfg.FEATURE_ORDER:
            assert isinstance(record[feature], float)
        assert record["peak_height_hi"] <= 2.5 and record["fwhm_hi"] >= 0


def _base_sample(**overrides):
    sample = {
        "peak_pos_hi": 1045.0, "peak_pos_lo": 815.0,
        "peak_height_hi": 1.6, "peak_height_lo": 0.85,
        "fwhm_hi": 58.0, "fwhm_lo": 44.0, "baseline_slope": 0.001,
    }
    sample.update(overrides)
    return sample


def test_constraint_checker_covers_every_rejection_code(configs):
    instrument, physical = configs["instrument"], configs["physical"]

    # 1) 峰位低于仪器可调下限。
    original = _base_sample()
    changes = [{"feature": "peak_pos_lo", "old_value": 815.0, "new_value": 665.0}]
    result = evaluate_feasibility(original, changes, instrument, physical)
    assert result["feasible"] is False
    codes = {r["code"] for r in result["rejection_reasons"]}
    assert "INSTR_POSITION_ADJUSTABLE_RANGE" in codes
    reason = next(r for r in result["rejection_reasons"] if r["code"] == "INSTR_POSITION_ADJUSTABLE_RANGE")
    assert reason["threshold"]["adjustable_min"] == 680.0
    assert reason["observed"] == 665.0

    # 2) 峰高超过量程上限。
    changes = [{"feature": "peak_height_hi", "old_value": 2.0, "new_value": 2.6}]
    result = evaluate_feasibility(_base_sample(peak_height_hi=2.0), changes, instrument, physical)
    codes = {r["code"] for r in result["rejection_reasons"]}
    assert "INSTR_PEAK_HEIGHT_LIMIT" in codes
    reason = next(r for r in result["rejection_reasons"] if r["code"] == "INSTR_PEAK_HEIGHT_LIMIT")
    assert reason["threshold"]["max"] == 2.5

    # 3) 半高宽低于下限。
    changes = [{"feature": "fwhm_hi", "old_value": 30.0, "new_value": 18.0}]
    result = evaluate_feasibility(_base_sample(fwhm_hi=30.0), changes, instrument, physical)
    codes = {r["code"] for r in result["rejection_reasons"]}
    assert "INSTR_FWHM_FLOOR" in codes
    reason = next(r for r in result["rejection_reasons"] if r["code"] == "INSTR_FWHM_FLOOR")
    assert reason["threshold"]["min"] == 20.0

    # 4) 峰位顺序颠倒/间距不足（新值仍在仪器区间内，仅物性约束失败）。
    original = _base_sample(peak_pos_hi=905.0, peak_pos_lo=880.0)
    changes = [{"feature": "peak_pos_lo", "old_value": 880.0, "new_value": 900.0}]
    result = evaluate_feasibility(original, changes, instrument, physical)
    codes = {r["code"] for r in result["rejection_reasons"]}
    assert "PHYS_PEAK_ORDER" in codes
    reason = next(r for r in result["rejection_reasons"] if r["code"] == "PHYS_PEAK_ORDER")
    assert reason["threshold"]["min_separation_cm-1"] == 20.0

    # 5) 基线斜率符号反向（新值仍在仪器量程内）。
    original = _base_sample(baseline_slope=0.001)
    changes = [{"feature": "baseline_slope", "old_value": 0.001, "new_value": -0.0002}]
    result = evaluate_feasibility(original, changes, instrument, physical)
    codes = {r["code"] for r in result["rejection_reasons"]}
    assert "PHYS_BASELINE_SLOPE_SIGN" in codes

    # 6) 正常小改动全部通过。
    changes = [{"feature": "fwhm_lo", "old_value": 36.0, "new_value": 34.0}]
    result = evaluate_feasibility(_base_sample(fwhm_lo=36.0), changes, instrument, physical)
    assert result["feasible"] is True
    assert result["rejection_reasons"] == []
    assert all(check["passed"] for fc in result["feature_checks"] for check in fc["checks"])


def test_scoring_monotonic_and_components(configs):
    scoring_cfg = configs["model"]["scoring"]
    low_d = score_counterfactual(0.5, 0.5, scoring_cfg)
    high_d = score_counterfactual(4.0, 0.5, scoring_cfg)
    assert low_d["distance_component"] > high_d["distance_component"]
    assert low_d["feasibility_score"] > high_d["feasibility_score"]
    low_gain = score_counterfactual(1.0, 0.1, scoring_cfg)
    high_gain = score_counterfactual(1.0, 0.5, scoring_cfg)
    assert high_gain["confidence_component"] > low_gain["confidence_component"]
    assert high_gain["feasibility_score"] > low_gain["feasibility_score"]
    # 分量权重与合成公式一致。
    expected = 0.5 * low_d["distance_component"] + 0.5 * low_d["confidence_component"]
    assert abs(low_d["feasibility_score"] - round(expected, 6)) < 1e-6


def test_pipeline_outputs_flip_and_artifacts(tmp_path, configs):
    from spectra_lab.pipeline import OUTPUT_FILES, run_pipeline

    out_a = tmp_path / "run_a"
    result = run_pipeline(out_a)
    summary = result["run_summary"]

    for name in OUTPUT_FILES:
        assert (out_a / name).exists(), name

    predictions = json.loads((out_a / "predictions.json").read_text(encoding="utf-8"))
    metrics = json.loads((out_a / "model_metrics.json").read_text(encoding="utf-8"))
    cf_payload = json.loads((out_a / "counterfactuals.json").read_text(encoding="utf-8"))
    attr_payload = json.loads((out_a / "attribution_list.json").read_text(encoding="utf-8"))

    # 概率每行归一，混淆矩阵计数等于留出集大小。
    for sample in predictions["samples"]:
        assert abs(sum(sample["probabilities"].values()) - 1.0) < 1e-6
    cm_total = sum(sum(row) for row in metrics["confusion_matrix"]["matrix"])
    assert cm_total == predictions["test_count"] == summary["counts"]["test_samples"]

    # 每条反事实都真实翻转了 argmax，并记录目标类别。
    for cf in cf_payload["counterfactuals"]:
        assert cf["flip_found"] is True
        assert cf["target_class"] != cf["predicted_class"]
        assert cf["final_prediction_check"] == cf["target_class"]
        assert cf["changed_feature_count"] >= 1
        assert len(cf["changes"]) == cf["changed_feature_count"]
        for change in cf["changes"]:
            assert change["old_value"] != change["new_value"]
            assert change["direction"] in {"increase", "decrease"}

    # 归因清单字段完整、按评分降序（可行段）、去重键唯一。
    attributions = attr_payload["attributions"]
    assert attributions
    keys = [(a["original_class"], a["target_class"], a["change_set_key"]) for a in attributions]
    assert len(keys) == len(set(keys))
    # 排序规则：按原预测类别分组，组内可行建议按评分降序（不可行排组末）。
    for original_class in {a["original_class"] for a in attributions}:
        group = [a for a in attributions if a["original_class"] == original_class]
        feasible_scores = [a["feasibility_score"] for a in group if a["feasible"]]
        assert feasible_scores == sorted(feasible_scores, reverse=True)
        feasible_count = sum(1 for a in group if a["feasible"])
        assert all(not a["feasible"] for a in group[feasible_count:])
    for attr in attributions:
        assert {"attribution_id", "original_class", "target_class", "changes",
                "feasibility_score", "confidence_gain", "feasible", "rejection_reasons"} <= set(attr)
        if attr["feasible"]:
            assert attr["score_components"] and attr["score_components"]["distance_component"] >= 0
        else:
            assert attr["feasibility_score"] is None
            assert attr["rejection_reasons"]
            for reason in attr["rejection_reasons"]:
                assert reason["code"] and reason["threshold"] and reason["message_zh"]

    # 固定种子主线案例：磷酸盐 -> 硅酸盐误判，且存在翻回磷酸盐的可行建议。
    story = summary["phosphate_as_silicate_cases"]
    assert any(c["sample_id"] == "SMP-PHO-039" and c["predicted_class"] == "silicate"
               and c["true_label"] == "phosphate" and c["target_class"] == "phosphate"
               and c["feasible"] is True for c in story)

    # 端到端产物中确实存在越界拒绝的不可行归因（低波数峰位可调窗口）。
    infeasible = [a for a in attributions if not a["feasible"]]
    assert infeasible, "应至少产出一条不可行归因"
    codes = {r["code"] for a in infeasible for r in a["rejection_reasons"]}
    assert "INSTR_POSITION_ADJUSTABLE_RANGE" in codes


def test_two_runs_field_identical(tmp_path):
    from spectra_lab.pipeline import run_pipeline

    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    run_pipeline(dir_a)
    run_pipeline(dir_b)
    report = compare_run_directories(dir_a, dir_b)
    assert report["total_differences"] == 0, json.dumps(report["files"], ensure_ascii=False)


def test_attribution_dedup_keeps_best_score(configs):
    cf_like = {
        "sample_id": "T1", "predicted_class": "silicate", "predicted_class_zh": "硅酸盐",
        "true_label": "silicate", "true_label_zh": "硅酸盐", "target_class": "phosphate",
        "changes": [{"feature": "peak_pos_lo", "feature_label_zh": "低波数峰位",
                     "old_value": 850.0, "new_value": 875.0, "direction": "increase",
                     "delta": 25.0, "unit": "cm^-1"}],
        "changed_feature_count": 1, "weighted_distance": 2.0,
        "target_confidence_before": 0.05, "target_confidence_after": 0.95, "confidence_gain": 0.9,
        "feasibility": {"feasible": True, "rejection_reasons": [], "feature_checks": [], "physical_checks": []},
        "score": {"feasibility_score": 0.9, "distance_component": 0.8, "confidence_component": 1.0},
        "search_strategy": "x", "layers_tried": [1], "candidates_evaluated": 10,
    }
    lower = dict(cf_like, sample_id="T2", weighted_distance=4.0,
                 score={"feasibility_score": 0.4, "distance_component": 0.5, "confidence_component": 0.8})
    records = [build_attribution_record(cf_like, configs["model"]),
               build_attribution_record(lower, configs["model"])]
    aggregated = aggregate_attributions(records, configs["model"])
    assert aggregated["summary"]["deduped_attributions"] == 1
    assert aggregated["attributions"][0]["sample_id"] == "T1"
    assert aggregated["summary"]["dedup_removed"] == 1


def test_flask_workbench_routes():
    from spectra_lab.web.app import create_app

    app = create_app()
    client = app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert "反事实" in response.get_data(as_text=True)

    meta = client.get("/api/meta").get_json()
    assert meta["master_seed"] == 20261204
    assert len(meta["classes"]) == 4

    listing = client.get("/api/attributions?feasible=false").get_json()
    assert listing["count"] >= 1
    detail_id = listing["attributions"][0]["attribution_id"]
    detail = client.get(f"/api/attributions/{detail_id}").get_json()
    assert detail["rejection_reasons"]

    ok_list = client.get("/api/attributions?feasible=true").get_json()
    first_id = ok_list["attributions"][0]["attribution_id"]
    first = client.get(f"/api/attributions/{first_id}").get_json()
    curve = client.get(f"/api/curve/{first['sample_id']}?attr={first_id}").get_json()
    assert len(curve["x"]) == len(curve["y_original"])
    assert len(curve["y_counterfactual"]) == len(curve["x"])

    anomalies = client.get("/api/anomalies").get_json()
    assert anomalies["count"] == 12
    model = client.get("/api/model").get_json()
    assert "confusion_matrix" in model
    health = client.get("/api/health").get_json()
    assert health["status"] == "ok"

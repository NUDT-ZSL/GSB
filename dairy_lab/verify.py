"""验收核对：用注入真值核对检出与归因一致性，并校验标准样已知峰位偏差。"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from . import archive as archive_io
from . import config as C
from .features import extract_features
from .generator import generate_dataset, write_dataset_files
from .smoothing import smooth_curve


def _dir_file_hashes(root: Path) -> dict[str, str]:
    root = Path(root)
    hashes: dict[str, str] = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        hashes[rel] = digest.hexdigest()
    return hashes


def _check(checks: list[dict[str, Any]], name: str, passed: bool, detail: Any) -> None:
    checks.append({"name": name, "passed": bool(passed), "detail": detail})


def run_acceptance(
    output_dir: Path = C.OUTPUT_DIR,
    samples_dir: Path = C.SAMPLES_DIR,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    samples_dir = Path(samples_dir)
    checks: list[dict[str, Any]] = []

    import numpy

    _check(checks, "numpy_runtime_available", True, {"numpy_version": numpy.__version__})

    # 1) 确定性：同一配置两次生成的文件逐字节一致，并与工作区样本一致
    dir_a = Path(tempfile.mkdtemp(prefix="dairy_gen_a_"))
    dir_b = Path(tempfile.mkdtemp(prefix="dairy_gen_b_"))
    try:
        write_dataset_files(generate_dataset(C.SEED), dir_a)
        write_dataset_files(generate_dataset(C.SEED), dir_b)
        hash_a = _dir_file_hashes(dir_a)
        hash_b = _dir_file_hashes(dir_b)
        _check(
            checks,
            "generator_byte_identical_across_runs",
            hash_a == hash_b,
            {"files": sorted(hash_a.keys()), "all_sha256_equal": hash_a == hash_b},
        )
        if (samples_dir / "batch_curves.csv").exists():
            hash_workspace = _dir_file_hashes(samples_dir)
            common = sorted(set(hash_a) & set(hash_workspace))
            match = all(hash_a[k] == hash_workspace[k] for k in common) and len(common) == len(hash_a)
            _check(
                checks,
                "workspace_samples_match_deterministic_generator",
                match,
                {"compared_files": common, "match": match},
            )
    finally:
        shutil.rmtree(dir_a, ignore_errors=True)
        shutil.rmtree(dir_b, ignore_errors=True)

    # 2) 产物完整性与档案可按批号读取
    archive_dir = output_dir / "archives"
    records = {rec["batch_id"]: rec for rec in archive_io.iter_archive_records(archive_dir)}
    required_top = {
        "batch_id", "condition", "functional_representation", "morphological_features",
        "shape_distance", "detection", "attribution", "grading", "evidence_index",
    }
    archives_ok = len(records) == C.N_BATCHES and all(required_top <= set(r.keys()) for r in records.values())
    coef_ok = all(
        len(r["functional_representation"]["coefficients"])
        == len(C.bspline_knots()) - C.BSPLINE_DEGREE - 1
        for r in records.values()
    )
    _check(
        checks,
        "batch_archives_complete_and_readable",
        archives_ok and coef_ok,
        {"archive_count": len(records), "expected": C.N_BATCHES, "coefficient_count": len(C.bspline_knots()) - C.BSPLINE_DEGREE - 1},
    )

    standard_ref = archive_io.load_json(output_dir / C.STANDARD_REF_JSON.name)
    std_feat = standard_ref["features"]
    std_peak_err = abs(float(std_feat["peak_t_min"]) - C.STD_PEAK_T)
    std_fwhm_true = float(standard_ref["standard_truth"]["known_fwhm_min"])
    std_fwhm_rel_err = abs(float(std_feat["fwhm_min"]) - std_fwhm_true) / std_fwhm_true
    _check(
        checks,
        "standard_known_peak_position_within_tolerance",
        std_peak_err <= C.ACCEPT_STD_PEAK_TOL_MIN,
        {
            "smoothed_peak_t_min": std_feat["peak_t_min"],
            "known_peak_t_min": C.STD_PEAK_T,
            "abs_error_min": round(std_peak_err, 4),
            "tolerance_min": C.ACCEPT_STD_PEAK_TOL_MIN,
        },
    )
    _check(
        checks,
        "standard_known_fwhm_within_tolerance",
        std_fwhm_rel_err <= C.ACCEPT_STD_FWHM_REL_TOL,
        {
            "smoothed_fwhm_min": std_feat["fwhm_min"],
            "known_fwhm_min": round(std_fwhm_true, 4),
            "relative_error": round(std_fwhm_rel_err, 4),
            "tolerance": C.ACCEPT_STD_FWHM_REL_TOL,
        },
    )

    # 3) 处理顺序无关性：逆序重算平滑/特征，与档案系数和特征一致
    order_checks = []
    order_ok = True
    for bid in reversed(C.BATCH_IDS):
        rec = records.get(bid)
        if rec is None:
            order_ok = False
            continue
        raw_t = np.asarray(rec["functional_representation"]["raw_time_min"])
        raw_y = np.asarray(rec["functional_representation"]["raw_response_ru"])
        smooth = smooth_curve(bid, raw_t, raw_y)
        feat = extract_features(smooth.eval_t, smooth.eval_y)
        coef_diff = float(np.max(np.abs(smooth.coefficients - np.asarray(rec["functional_representation"]["coefficients"]))))
        fwhm_diff = abs(feat["fwhm_min"] - rec["morphological_features"]["fwhm_min"])
        if coef_diff > 1e-10 or fwhm_diff > 1e-9:
            order_ok = False
            order_checks.append({"batch_id": bid, "coef_max_diff": coef_diff, "fwhm_diff": fwhm_diff})
    _check(checks, "smoothing_order_independent_and_recomputable", order_ok, {"mismatches": order_checks})

    # 4) 注入真值 vs 检出/归因一致性
    truth_doc = archive_io.load_json(C.INJECTION_TRUTH_JSON)
    truth_records = truth_doc["records"]
    expected_ids = {tr["batch_id"] for tr in truth_records}
    detected_ids = {bid for bid, rec in records.items() if rec["detection"]["per_batch"]["is_anomaly"]}

    _check(
        checks,
        "all_injected_anomalies_detected",
        expected_ids <= detected_ids,
        {"expected": sorted(expected_ids), "detected": sorted(detected_ids), "missed": sorted(expected_ids - detected_ids)},
    )
    _check(
        checks,
        "detected_set_matches_injection_truth",
        detected_ids == expected_ids,
        {
            "injected_ids": sorted(expected_ids),
            "anomaly_ids": sorted(detected_ids),
            "false_positive_ids": sorted(detected_ids - expected_ids),
            "missed_ids": sorted(expected_ids - detected_ids),
        },
    )

    attribution_details: list[dict[str, Any]] = []
    attribution_ok = True
    for tr in truth_records:
        bid = tr["batch_id"]
        itype = tr["injection_type"]
        rec = records[bid]
        cats = set(rec["attribution"]["categories"])
        grade = rec["grading"]["grade"]
        item: dict[str, Any] = {"batch_id": bid, "injected_type": itype, "attributed_categories": sorted(cats), "grade": grade}
        ok = itype in cats and grade == C.GRADE_REJECT

        if itype == C.CATEGORY_SHOULDER:
            shoulder_ev = next(
                (ev for ev in rec["attribution"]["evidence_index"] if ev["category"] == C.CATEGORY_SHOULDER),
                None,
            )
            pos = shoulder_ev["structured_evidence"].get("shoulder_position_min") if shoulder_ev else None
            truth_pos = float(tr["realized_shoulder_t_min"])
            pos_err = abs(float(pos) - truth_pos) if pos is not None else None
            item["shoulder"] = {"detected_position_min": pos, "truth_position_min": truth_pos, "abs_error_min": pos_err}
            if pos_err is None or pos_err > C.ACCEPT_SHOULDER_POS_TOL_MIN:
                ok = False
        elif itype == C.CATEGORY_DRIFT:
            # 与标准样平滑参考的外缘基线偏差（距离模块字段），
            # 真值 expected_* 为注入漂移在边缘窗口中位时刻的加性幅值。
            dev_l = float(rec["shape_distance"]["baseline_deviation_left_ru"])
            dev_r = float(rec["shape_distance"]["baseline_deviation_right_ru"])
            err_l = abs(dev_l - float(tr["expected_base_dev_left_ru"]))
            err_r = abs(dev_r - float(tr["expected_base_dev_right_ru"]))
            item["drift"] = {
                "dev_left_ru": dev_l, "expected_left_ru": tr["expected_base_dev_left_ru"], "abs_error": round(err_l, 4),
                "dev_right_ru": dev_r, "expected_right_ru": tr["expected_base_dev_right_ru"], "abs_error_r": round(err_r, 4),
            }
            if max(err_l, err_r) > C.ACCEPT_DRIFT_DEV_TOL_RU:
                ok = False
        elif itype == C.CATEGORY_WIDEN:
            ratio = float(rec["grading"]["boundary_values"]["fwhm_ratio"])
            wf = float(tr["width_factor"])
            ratio_err = abs(ratio - wf)
            item["widen"] = {"fwhm_ratio": ratio, "injected_width_factor": wf, "abs_error": round(ratio_err, 4)}
            if ratio_err > C.ACCEPT_FWHM_RATIO_TOL:
                ok = False

        item["consistent"] = bool(ok)
        attribution_details.append(item)
        attribution_ok = attribution_ok and ok

    _check(
        checks,
        "attribution_matches_injected_types_and_evidence",
        attribution_ok,
        {"details": attribution_details},
    )

    # 5) 异常档案均含可定位证据
    evidence_ok = True
    evidence_detail = []
    for bid in sorted(detected_ids):
        rec = records[bid]
        evs = rec["evidence_index"]
        if not evs or not all(e.get("evidence_text") and e.get("structured_evidence") for e in evs):
            evidence_ok = False
            evidence_detail.append(bid)
    _check(checks, "anomaly_archives_have_locatable_evidence", evidence_ok, {"missing_evidence": evidence_detail})

    overall = all(c["passed"] for c in checks)
    report = {
        "schema": "dairy-acceptance-report/v1",
        "overall_passed": overall,
        "seed": C.SEED,
        "check_count": len(checks),
        "passed_count": sum(1 for c in checks if c["passed"]),
        "checks": checks,
    }
    archive_io.write_json(output_dir / C.ACCEPTANCE_JSON.name, report)
    return report

"""批次档案写出与重新读取。

数值数组以 float64/int32 写入 .npz（全精度、可追溯），结构化清单与参数
写入 .json。重新读取后用保存的标准化参数与 GMM 参数复算归属判决与
异常标记，验证与档案内结果一致。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .attribution import assign_wafers, identify_anomalies
from .config import Config
from .gmm import GaussianMixture
from .scaling import Standardizer


def _basis_to_dict(basis) -> dict:
    return {
        "wafer_id": basis.wafer_id,
        "n_sectors": basis.n_sectors,
        "n_rings": basis.n_rings,
        "radius": basis.radius,
        "cell_counts": basis.cell_counts.tolist(),
        "cell_areas": basis.cell_areas.tolist(),
        "cell_densities": basis.cell_densities.tolist(),
        "type_names": list(basis.type_names),
        "type_counts": basis.type_counts.tolist(),
        "type_ratios": basis.type_ratios.tolist(),
        "feature_names": list(basis.feature_names),
    }


def write_archive(path: str | Path, *, cfg: Config, wafers, feature_matrix,
                  feature_names, bases, standardizer: Standardizer,
                  scaled_matrix, selection, assignments, anomalies,
                  process_summary, cross_check_report, transition_report,
                  synthetic_check, reference_selection) -> Path:
    archive_dir = Path(path)
    archive_dir.mkdir(parents=True, exist_ok=True)
    npz_path = archive_dir / "batch_data.npz"
    json_path = archive_dir / "batch_archive.json"

    wafer_ids = [w.wafer_id for w in wafers]
    coordinates = np.concatenate([w.coordinates for w in wafers], axis=0)
    wafer_offsets = np.cumsum([0] + [w.coordinates.shape[0] for w in wafers[:-1]])
    point_labels = np.array([lab for w in wafers for lab in w.point_labels])
    defect_types = np.array([t for w in wafers for t in w.defect_types])
    hidden_patterns = np.array([w.hidden_pattern for w in wafers])
    all_steps = list(cfg.get("generation", "process", "steps"))
    step_index = {s: i for i, s in enumerate(all_steps)}
    max_steps = max(len(w.process_steps) for w in wafers)
    step_matrix = np.full((len(wafers), max_steps), -1, dtype=np.int32)
    for i, w in enumerate(wafers):
        for j, s in enumerate(w.process_steps):
            step_matrix[i, j] = step_index[s]

    model: GaussianMixture = selection.models[selection.selected_k]
    np.savez(
        npz_path,
        coordinates=coordinates.astype(np.float64),
        wafer_offsets=wafer_offsets.astype(np.int64),
        step_matrix=step_matrix,
        feature_matrix=np.asarray(feature_matrix, dtype=np.float64),
        scaled_matrix=np.asarray(scaled_matrix, dtype=np.float64),
        scaler_mean=standardizer.mean.astype(np.float64),
        scaler_scale=standardizer.scale.astype(np.float64),
        gmm_weights=model.weights.astype(np.float64),
        gmm_means=model.means.astype(np.float64),
        gmm_covariances=model.covariances.astype(np.float64),
        posterior=np.asarray(
            [row["posterior"] for row in assignments], dtype=np.float64),
        posterior_gap=np.asarray(
            [row["posterior_gap"] for row in assignments], dtype=np.float64),
    )

    payload = {
        "config_path": str(cfg.source_path) if cfg.source_path else None,
        "config": cfg.raw,
        "batch_id": wafers[0].batch_id,
        "process_steps": all_steps,
        "wafer_ids": wafer_ids,
        "wafers": [w.to_dict() for w in wafers],
        "point_labels": point_labels.tolist(),
        "defect_types": defect_types.tolist(),
        "hidden_patterns": hidden_patterns.tolist(),
        "feature_names": list(feature_names),
        "feature_basis": [_basis_to_dict(b) for b in bases],
        "standardizer": standardizer.to_dict(),
        "component_selection": {
            "criterion": selection.criterion,
            "selected_k": selection.selected_k,
            "curve": selection.curve,
        },
        "gmm_model": model.to_dict(),
        "assignments": assignments,
        "anomalies": anomalies,
        "process_summary": process_summary,
        "transition_detection": transition_report,
        "reference_cross_check": {
            key: value for key, value in cross_check_report.items()
            if key != "ref_model"
        },
        "reference_selection_curve": reference_selection["curve"],
        "reference_selected_k": reference_selection["selected_k"],
        "synthetic_check": synthetic_check,
        "float_dtype": "float64",
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return archive_dir


def load_archive(path: str | Path):
    archive_dir = Path(path)
    arrays = np.load(archive_dir / "batch_data.npz", allow_pickle=False)
    payload = json.loads((archive_dir / "batch_archive.json").read_text(encoding="utf-8"))
    return arrays, payload


def verify_archive(path: str | Path, cfg: Config, tol: float = 1e-12) -> dict:
    arrays, payload = load_archive(path)
    standardizer = Standardizer.from_dict(payload["standardizer"])
    model = GaussianMixture.from_dict(payload["gmm_model"])

    # 用保存的标准化参数重算，并与保存的标准化矩阵比对。
    rescaled = standardizer.transform(arrays["feature_matrix"])
    scaling_ok = np.allclose(rescaled, arrays["scaled_matrix"], rtol=tol, atol=tol)

    # 重新做归属判决。
    reassigned = assign_wafers(
        model, rescaled, payload["wafer_ids"], cfg)
    saved = payload["assignments"]
    mismatches = []
    for i, (new_row, old_row) in enumerate(zip(reassigned, saved)):
        if new_row["component"] != old_row["component"]:
            mismatches.append({"index": i, "dimension": "component"})
            break
        if abs(new_row["posterior_gap"] - old_row["posterior_gap"]) > tol:
            mismatches.append({"index": i, "dimension": "posterior_gap"})
            break
        if new_row["is_transition"] != old_row["is_transition"]:
            mismatches.append({"index": i, "dimension": "is_transition"})
            break
        if not np.allclose(new_row["posterior"], old_row["posterior"],
                           rtol=tol, atol=tol):
            mismatches.append({"index": i, "dimension": "posterior"})
            break

    re_anomalies = identify_anomalies(reassigned, model, cfg)
    anomaly_ok = [a["wafer_id"] for a in re_anomalies] == \
        [a["wafer_id"] for a in payload["anomalies"]]

    return {
        "scaling_recomputed_match": bool(scaling_ok),
        "assignment_recomputed_match": len(mismatches) == 0,
        "first_mismatch": mismatches[0] if mismatches else None,
        "anomaly_flag_match": bool(anomaly_ok),
        "n_wafers": len(saved),
        "tolerance": tol,
    }

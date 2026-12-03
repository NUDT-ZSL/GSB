"""生成确定性的本地批次样本（层间图像特征 + 过程曲线特征 + 缺陷标注）。

设计要点：
- 固定随机种子，重复生成逐字节一致（数值一致）；
- 特征间用因子模型构造物理相关结构；
- 三个当前批次内嵌不同偏移场景：单维偏移(CUR-S1)、无偏移(CUR-N0)、
  多维偏移主炉(CUR-M1)，偏移方向以训练标准化尺度的 delta 符号记录在
  data/ground_truth/shift_truth.json，供验收核对；
- 缺陷标签由同一潜在风险函数生成（协变量偏移设定：P(y|x) 不变，P(x) 变化），
  目标批次缺陷率随偏移方向升高，从而旧分类器漏检上升、重加权+阈值校准可恢复。
"""

from __future__ import annotations

import numpy as np

from . import config as C
from .io_csv import write_csv_rows, write_json


def _build_correlation() -> np.ndarray:
    """由三因子载荷 + 残差方差构造正定相关矩阵（顺序同 C.FEATURE_NAMES）。"""
    p = C.N_FEATURES
    index = {name: i for i, name in enumerate(C.FEATURE_NAMES)}
    loadings = np.zeros((p, 3))

    # F0 能量输入因子：高功率/低速度/高能量密度/高熔池温度/宽熔池
    energy_load = {
        "proc_laser_power_w": 0.75,
        "proc_scan_speed_mm_s": -0.65,
        "proc_hatch_spacing_um": -0.25,
        "proc_layer_thickness_um": -0.15,
        "proc_energy_density": 0.95,
        "proc_meltpool_temp_c": 0.70,
        "proc_cooling_rate_k_s": 0.35,
        "img_meltpool_width_um": 0.65,
        "img_thermal_anomaly_frac": 0.30,
        "img_pore_area_frac": -0.35,
    }
    # F1 过程稳定性因子：高保护气流量、低飞溅/低纹理变异/低缺陷图像信号
    stability_load = {
        "proc_shield_gas_flow_lmin": 0.55,
        "img_spatter_area": -0.55,
        "img_layer_texture_cv": -0.50,
        "img_pore_area_frac": 0.35,
        "img_thermal_anomaly_frac": 0.45,
        "proc_cooling_rate_k_s": 0.20,
        "img_meltpool_width_um": 0.20,
    }
    # F2 图像共性因子：层间图像各通道的共同成像/层间波动
    image_load = {
        "img_pore_area_frac": 0.50,
        "img_spatter_area": 0.50,
        "img_layer_texture_cv": 0.50,
        "img_thermal_anomaly_frac": 0.50,
        "img_meltpool_width_um": 0.30,
    }
    for name, value in energy_load.items():
        loadings[index[name], 0] = value
    for name, value in stability_load.items():
        loadings[index[name], 1] = value
    for name, value in image_load.items():
        loadings[index[name], 2] = value

    residual_var = np.full(p, 0.55)
    residual_var[index["proc_energy_density"]] = 0.12
    residual_var[index["proc_meltpool_temp_c"]] = 0.30
    residual_var[index["img_meltpool_width_um"]] = 0.35

    cov = loadings @ loadings.T + np.diag(residual_var)
    sd = np.sqrt(np.diag(cov))
    corr = cov / np.outer(sd, sd)
    # 数值对称化，保证 multivariate_normal 稳定
    corr = (corr + corr.T) / 2.0
    eig = np.linalg.eigvalsh(corr).min()
    if eig <= 0:
        corr += np.eye(p) * (abs(eig) + 1e-6)
        d = np.sqrt(np.diag(corr))
        corr = corr / np.outer(d, d)
    return corr


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return np.where(x >= 0, 1.0 / (1.0 + np.exp(-x)), np.exp(x) / (1.0 + np.exp(x)))


def _risk_score(z: np.ndarray) -> np.ndarray:
    score = np.full(z.shape[0], C.DEFECT_INTERCEPT)
    for name, coeff in C.DEFECT_RISK_COEFFS.items():
        j = C.FEATURE_NAMES.index(name)
        score = score + coeff * z[:, j]
    return score


def _risk_probability(z: np.ndarray) -> np.ndarray:
    return _sigmoid(_risk_score(z))


def generate_all(*, force: bool = True) -> dict:
    """生成全部原始批次文件与偏移真值。返回真值字典。"""
    C.ensure_dirs()
    if not force and (C.RAW_DIR / "batch_meta.csv").exists():
        return read_truth()

    corr = _build_correlation()
    rng = np.random.default_rng(C.SEED)
    phys_mean = np.array([C.PHYS_MEAN[name] for name in C.FEATURE_NAMES])
    phys_std = np.array([C.PHYS_STD[name] for name in C.FEATURE_NAMES])

    meta_rows = []
    truth_batches = []
    prevalence_by_batch = {}

    for spec in C.BATCH_SPECS:
        bid = spec["batch_id"]
        n = int(spec["n_samples"])
        z = rng.multivariate_normal(np.zeros(C.N_FEATURES), corr, size=n)

        applied_shifts = []
        for shift in spec.get("shifts", []):
            j = C.FEATURE_NAMES.index(shift["feature"])
            z[:, j] = z[:, j] + float(shift["delta"])
            applied_shifts.append({
                "feature": shift["feature"],
                "feature_cn": C.FEATURE_CN[shift["feature"]],
                "process_factor": C.FEATURE_FACTOR[shift["feature"]],
                "delta_sigma": float(shift["delta"]),
                "direction": int(np.sign(shift["delta"])),
                "root_cause": shift.get("root_cause", ""),
            })

        x_phys = phys_mean[None, :] + phys_std[None, :] * z
        risk_score = _risk_score(z)
        y_clean = (risk_score > C.DEFECT_DECISION_THRESHOLD).astype(int)
        flip_mask = rng.random(n) < C.LABEL_NOISE_PROB
        y = np.where(flip_mask, 1 - y_clean, y_clean).astype(int)
        prevalence_by_batch[bid] = round(float(y.mean()), 4)

        # 缺测注入：确定性随机位置，写空字符串，由加载器识别。
        missing_mask = rng.random((n, C.N_FEATURES)) < C.MISSING_CELL_PROB

        # 样本划分：当前批次切出校准审计集与留出评估集。
        if spec["role"] == "train_fit":
            splits = ["fit"] * n
        elif spec["role"] == "train_calib":
            splits = ["source_calib"] * n
        elif spec["role"] == "source_holdout":
            splits = ["source_eval"] * n
        else:
            n_calib = int(round(float(spec.get("calib_frac", 0.34)) * n))
            perm = rng.permutation(n)
            splits = ["eval"] * n
            for idx in perm[:n_calib]:
                splits[int(idx)] = "calib"

        sample_ids = [f"{bid}-S{i + 1:04d}" for i in range(n)]
        layer_ids = [f"L{i + 1:04d}" for i in range(n)]

        image_names = [spec[0] for spec in C.IMAGE_FEATURES]
        process_names = [spec[0] for spec in C.PROCESS_FEATURES]
        image_idx = [C.FEATURE_NAMES.index(name) for name in image_names]
        process_idx = [C.FEATURE_NAMES.index(name) for name in process_names]

        image_rows = []
        process_rows = []
        label_rows = []
        for i in range(n):
            image_row = {
                "sample_id": sample_ids[i],
                "batch_id": bid,
                "layer_id": layer_ids[i],
            }
            for k, j in enumerate(image_idx):
                col = image_names[k]
                image_row[col] = "" if missing_mask[i, j] else f"{x_phys[i, j]:.6g}"
            image_rows.append(image_row)

            process_row = {
                "sample_id": sample_ids[i],
                "batch_id": bid,
                "layer_id": layer_ids[i],
            }
            for k, j in enumerate(process_idx):
                col = process_names[k]
                process_row[col] = "" if missing_mask[i, j] else f"{x_phys[i, j]:.6g}"
            process_rows.append(process_row)

            label_rows.append({
                "sample_id": sample_ids[i],
                "batch_id": bid,
                "layer_id": layer_ids[i],
                "y_defect": int(y[i]),
                "split": splits[i],
                "label_source": "inspector_annotation",
            })

        write_csv_rows(
            C.RAW_DIR / f"{bid}__image_features.csv",
            ["sample_id", "batch_id", "layer_id"] + [s[0] for s in C.IMAGE_FEATURES],
            image_rows,
        )
        write_csv_rows(
            C.RAW_DIR / f"{bid}__process_features.csv",
            ["sample_id", "batch_id", "layer_id"] + [s[0] for s in C.PROCESS_FEATURES],
            process_rows,
        )
        write_csv_rows(
            C.RAW_DIR / f"{bid}__labels.csv",
            ["sample_id", "batch_id", "layer_id", "y_defect", "split", "label_source"],
            label_rows,
        )

        meta_rows.append({
            "batch_id": bid,
            "role": spec["role"],
            "powder_lot": spec["powder_lot"],
            "equipment_state": spec["equipment_state"],
            "n_samples": n,
            "shift_scenario": spec["shift_scenario"],
            "shift_count": len(applied_shifts),
            "seed": C.SEED,
        })
        truth_batches.append({
            "batch_id": bid,
            "role": spec["role"],
            "powder_lot": spec["powder_lot"],
            "equipment_state": spec["equipment_state"],
            "n_samples": n,
            "split_rule": "all_fit" if spec["role"] == "train_fit"
            else "source_calib" if spec["role"] == "train_calib"
            else "source_eval" if spec["role"] == "source_holdout"
            else f"calib_{round(float(spec.get('calib_frac', 0.34)) * 100)}pct_audit",
            "shift_scenario": spec["shift_scenario"],
            "shifts": applied_shifts,
            "true_defect_prevalence": prevalence_by_batch[bid],
        })

    write_csv_rows(C.RAW_DIR / "batch_meta.csv", C.META_COLUMNS, meta_rows)

    schema_rows = [
        {
            "order": i,
            "feature": name,
            "feature_cn": C.FEATURE_CN[name],
            "group": C.FEATURE_GROUP[name],
            "process_factor": C.FEATURE_FACTOR[name],
            "unit": C.FEATURE_UNIT[name],
            "phys_mean": C.PHYS_MEAN[name],
            "phys_std": C.PHYS_STD[name],
        }
        for i, name in enumerate(C.FEATURE_NAMES)
    ]
    write_csv_rows(
        C.RAW_DIR / "FEATURE_SCHEMA.csv",
        ["order", "feature", "feature_cn", "group", "process_factor", "unit", "phys_mean", "phys_std"],
        schema_rows,
    )

    truth = {
        "generator": "am_transfer.data_generator",
        "seed": C.SEED,
        "feature_order": C.FEATURE_NAMES,
        "risk_coefficients": C.DEFECT_RISK_COEFFS,
        "defect_intercept": C.DEFECT_INTERCEPT,
        "label_mechanism": "deterministic_linear_boundary_plus_annotation_noise",
        "label_noise_prob": C.LABEL_NOISE_PROB,
        "decision_threshold": C.DEFECT_DECISION_THRESHOLD,
        "scenarios": truth_batches,
        "acceptance_expectations": {
            "CUR-S1": {"branch": "single_shift", "n_flagged": 1,
                       "top_feature": "proc_energy_density", "direction": -1},
            "CUR-N0": {"branch": "no_shift", "n_flagged": 0},
            "CUR-M1": {"branch": "multi_shift", "n_flagged": 3,
                       "features": ["proc_meltpool_temp_c", "proc_shield_gas_flow_lmin",
                                    "img_layer_texture_cv"],
                       "directions": {"proc_meltpool_temp_c": 1,
                                      "proc_shield_gas_flow_lmin": -1,
                                      "img_layer_texture_cv": 1}},
        },
    }
    write_json(C.GROUND_TRUTH_DIR / "shift_truth.json", truth)
    return truth


def read_truth() -> dict:
    from .io_csv import read_json

    return read_json(C.GROUND_TRUTH_DIR / "shift_truth.json")

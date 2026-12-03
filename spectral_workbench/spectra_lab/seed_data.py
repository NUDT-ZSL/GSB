"""固定种子合成光谱样本生成脚本。

运行方式：
    python -m spectra_lab.seed_data            # 生成并写入 data/
    python scripts/generate_data.py            # 等价的脚本入口

产出：
    data/spectra_samples.csv   数值特征 + 材料类别标签（含故意构造的非法行）
    data/spectra_curves.json   每条样本的原始光谱曲线（供交互视图绘图）
    data/generation_manifest.json  生成参数与计数

所有随机量均来自 master_seed 派生的确定性随机源，重跑逐字段一致。
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from .config import (
    CURVES_JSON,
    DATA_DIR,
    GENERATION_MANIFEST,
    SAMPLE_CSV,
    load_model_config,
)
from .curves import curve_to_json, spectrum_curve, x_grid
from .utils import write_json

COLUMNS = [
    "sample_id",
    "material_label",
    "material_name_zh",
    "sample_group",
    "peak_pos_hi",
    "peak_pos_lo",
    "peak_height_hi",
    "peak_height_lo",
    "fwhm_hi",
    "fwhm_lo",
    "baseline_slope",
]

# 四类材料的合成谱带参数：(均值, 标准差)。
# 硅酸盐与磷酸盐在 950-1100 cm^-1 的主谱带区域故意高度重叠
# （峰位、峰宽、峰高均有交叉），形成“磷酸盐被判成硅酸盐”的真实混淆区；
# 低波数次峰与峰高强度比提供较弱的区分线索，供 GBDT 学习但不保证全对。
CLASS_PROFILES: Dict[str, Dict[str, tuple[float, float]]] = {
    "silicate": {
        "name_zh": "硅酸盐",
        "peak_pos_hi": (1045.0, 20.0),
        "peak_pos_lo": (815.0, 26.0),
        "peak_height_hi": (1.60, 0.28),
        "peak_height_lo": (0.85, 0.22),
        "fwhm_hi": (56.0, 11.0),
        "fwhm_lo": (43.0, 8.0),
        "baseline_slope": (1.00e-3, 0.30e-3),
    },
    "phosphate": {
        "name_zh": "磷酸盐",
        "peak_pos_hi": (1058.0, 22.0),
        "peak_pos_lo": (900.0, 26.0),
        "peak_height_hi": (1.48, 0.28),
        "peak_height_lo": (1.15, 0.28),
        "fwhm_hi": (46.0, 11.0),
        "fwhm_lo": (36.0, 8.0),
        "baseline_slope": (0.80e-3, 0.26e-3),
    },
    "carbonate": {
        "name_zh": "碳酸盐",
        "peak_pos_hi": (1082.0, 10.0),
        "peak_pos_lo": (715.0, 8.0),
        "peak_height_hi": (1.98, 0.20),
        "peak_height_lo": (0.56, 0.11),
        "fwhm_hi": (26.0, 5.0),
        "fwhm_lo": (20.0, 4.0),
        "baseline_slope": (0.95e-3, 0.22e-3),
    },
    "sulfate": {
        "name_zh": "硫酸盐",
        "peak_pos_hi": (988.0, 11.0),
        "peak_pos_lo": (622.0, 8.0),
        "peak_height_hi": (1.78, 0.18),
        "peak_height_lo": (0.62, 0.11),
        "fwhm_hi": (30.0, 5.0),
        "fwhm_lo": (18.0, 3.0),
        "baseline_slope": (1.20e-3, 0.24e-3),
    },
}

FEATURE_KEYS = [
    "peak_pos_hi",
    "peak_pos_lo",
    "peak_height_hi",
    "peak_height_lo",
    "fwhm_hi",
    "fwhm_lo",
    "baseline_slope",
]

# 故意构造的非法输入行：覆盖缺失峰位 / 负半高宽 / 峰高超量程三类业务码。
# 每行只破坏一个字段，便于校验模块逐条产出含字段名与业务码的异常记录。
INVALID_ROW_SPECS: List[Dict[str, Any]] = [
    {"sample_id": "BAD-001", "material_label": "silicate", "overrides": {"peak_pos_hi": None}},
    {"sample_id": "BAD-002", "material_label": "phosphate", "overrides": {"peak_pos_hi": None}},
    {"sample_id": "BAD-003", "material_label": "carbonate", "overrides": {"peak_pos_lo": None}},
    {"sample_id": "BAD-004", "material_label": "sulfate", "overrides": {"peak_pos_lo": None}},
    {"sample_id": "BAD-005", "material_label": "silicate", "overrides": {"fwhm_hi": -12.0}},
    {"sample_id": "BAD-006", "material_label": "phosphate", "overrides": {"fwhm_hi": -6.5}},
    {"sample_id": "BAD-007", "material_label": "carbonate", "overrides": {"fwhm_lo": -3.0}},
    {"sample_id": "BAD-008", "material_label": "sulfate", "overrides": {"fwhm_lo": -8.0}},
    {"sample_id": "BAD-009", "material_label": "silicate", "overrides": {"peak_height_hi": 3.10}},
    {"sample_id": "BAD-010", "material_label": "phosphate", "overrides": {"peak_height_hi": 2.95}},
    {"sample_id": "BAD-011", "material_label": "carbonate", "overrides": {"peak_height_lo": 2.72}},
    {"sample_id": "BAD-012", "material_label": "sulfate", "overrides": {"peak_height_hi": 2.68}},
]

# 定向复核探针样本（确定性常数，不参与随机抽样）：
#  - CASE-PHOS-*：磷酸盐但谱带偏硅酸盐边界，用于复现“磷酸盐被判成硅酸盐”的主线案例；
#  - CASE-EDGE-*：贴近仪器量程/物性边界的合法样本，用于触发越界反事实拒绝原因。
PROBE_ROWS: List[Dict[str, Any]] = [
    {
        "sample_id": "CASE-PHOS-SIL-01",
        "material_label": "phosphate",
        "features": {
            # 谱带位置/宽峰/弱次峰全部落在硅酸盐质心附近，固定种子模型将其判为硅酸盐；
            # 最小反事实仅需把低波数峰位 842 -> 875 cm^-1 即可翻回磷酸盐（约束内可落地）。
            "peak_pos_hi": 1042.0, "peak_pos_lo": 842.0,
            "peak_height_hi": 1.62, "peak_height_lo": 0.84,
            "fwhm_hi": 58.0, "fwhm_lo": 44.0,
            "baseline_slope": 0.00105,
        },
    },
    {
        "sample_id": "CASE-PHOS-SIL-02",
        "material_label": "phosphate",
        "features": {
            # 硅酸盐/磷酸盐交界的真实模糊样本：两类线索互相拉扯。
            "peak_pos_hi": 1050.0, "peak_pos_lo": 880.0,
            "peak_height_hi": 1.50, "peak_height_lo": 1.00,
            "fwhm_hi": 50.0, "fwhm_lo": 38.0,
            "baseline_slope": 0.00080,
        },
    },
    {
        "sample_id": "CASE-EDGE-POSHI-MAX",
        "material_label": "silicate",
        "features": {
            "peak_pos_hi": 1146.0, "peak_pos_lo": 805.0,
            "peak_height_hi": 1.70, "peak_height_lo": 0.85,
            "fwhm_hi": 58.0, "fwhm_lo": 42.0,
            "baseline_slope": 0.00110,
        },
    },
    {
        "sample_id": "CASE-EDGE-POSLO-MIN",
        "material_label": "sulfate",
        "features": {
            "peak_pos_hi": 985.0, "peak_pos_lo": 606.0,
            "peak_height_hi": 1.80, "peak_height_lo": 0.60,
            "fwhm_hi": 30.0, "fwhm_lo": 18.0,
            "baseline_slope": 0.00125,
        },
    },
    {
        "sample_id": "CASE-EDGE-HEIGHT-MAX",
        "material_label": "carbonate",
        "features": {
            "peak_pos_hi": 1085.0, "peak_pos_lo": 712.0,
            "peak_height_hi": 2.48, "peak_height_lo": 0.55,
            "fwhm_hi": 24.0, "fwhm_lo": 20.0,
            "baseline_slope": 0.00095,
        },
    },
    {
        "sample_id": "CASE-EDGE-FWHM-MIN",
        "material_label": "carbonate",
        "features": {
            "peak_pos_hi": 1085.0, "peak_pos_lo": 712.0,
            "peak_height_hi": 2.00, "peak_height_lo": 0.55,
            "fwhm_hi": 21.0, "fwhm_lo": 20.0,
            "baseline_slope": 0.00095,
        },
    },
    {
        "sample_id": "CASE-EDGE-SLOPE-NEG",
        "material_label": "sulfate",
        "features": {
            "peak_pos_hi": 985.0, "peak_pos_lo": 620.0,
            "peak_height_hi": 1.80, "peak_height_lo": 0.60,
            "fwhm_hi": 30.0, "fwhm_lo": 18.0,
            "baseline_slope": -0.00120,
        },
    },
    {
        "sample_id": "CASE-EDGE-ORDER-NEAR",
        "material_label": "phosphate",
        "features": {
            "peak_pos_hi": 975.0, "peak_pos_lo": 952.0,
            "peak_height_hi": 1.45, "peak_height_lo": 1.25,
            "fwhm_hi": 42.0, "fwhm_lo": 34.0,
            "baseline_slope": 0.00070,
        },
    },
    {
        "sample_id": "CASE-CARBO-NARROW",
        "material_label": "carbonate",
        "features": {
            "peak_pos_hi": 1092.0, "peak_pos_lo": 718.0,
            "peak_height_hi": 2.10, "peak_height_lo": 0.58,
            "fwhm_hi": 22.0, "fwhm_lo": 18.0,
            "baseline_slope": 0.00090,
        },
    },
    {
        "sample_id": "CASE-SIL-LOWPOS",
        "material_label": "silicate",
        "features": {
            "peak_pos_hi": 1002.0, "peak_pos_lo": 788.0,
            "peak_height_hi": 1.62, "peak_height_lo": 0.80,
            "fwhm_hi": 62.0, "fwhm_lo": 44.0,
            "baseline_slope": 0.00105,
        },
    },
]


def _draw_bulk_row(rng: np.random.Generator, label: str, index: int) -> Dict[str, Any]:
    profile = CLASS_PROFILES[label]
    features: Dict[str, float] = {}
    for key in FEATURE_KEYS:
        mean, std = profile[key]
        value = float(rng.normal(loc=mean, scale=std))
        # 生成端的保护性裁剪：保证正常合成样本落在合理物理域内。
        if key.startswith("peak_pos"):
            value = float(np.clip(value, 560.0, 1240.0))
        elif key.startswith("peak_height"):
            value = float(np.clip(value, 0.05, 2.45))
        elif key.startswith("fwhm"):
            value = float(np.clip(value, 12.0, 120.0))
        else:
            value = float(np.clip(value, -0.004, 0.004))
        features[key] = round(value, 4)
    return {
        "sample_id": f"SMP-{label[:3].upper()}-{index:03d}",
        "material_label": label,
        "material_name_zh": profile["name_zh"],
        "sample_group": "bulk",
        **features,
    }


def _invalid_row(spec: Dict[str, Any], master_seed: int) -> Dict[str, Any]:
    label = spec["material_label"]
    stable_id_seed = int.from_bytes(
        hashlib.md5(spec["sample_id"].encode("utf-8")).digest()[:4], byteorder="little"
    )
    base = _draw_bulk_row(np.random.default_rng(master_seed + stable_id_seed % 100000), label, 900)
    row = {
        "sample_id": spec["sample_id"],
        "material_label": label,
        "material_name_zh": CLASS_PROFILES[label]["name_zh"],
        "sample_group": "invalid",
    }
    for key in FEATURE_KEYS:
        row[key] = base[key]
    for key, value in spec["overrides"].items():
        row[key] = value
    return row


def generate_dataset(model_config: Dict[str, Any]) -> Dict[str, Any]:
    """生成全部样本行与曲线数据（纯函数，不写文件）。"""
    seed = int(model_config["master_seed"])
    per_class = int(model_config["dataset"]["samples_per_class"])
    rng = np.random.default_rng(seed)

    rows: List[Dict[str, Any]] = []
    for label in [item["code"] for item in model_config["classes"]]:
        for index in range(1, per_class + 1):
            row = _draw_bulk_row(rng, label, index)
            rows.append(row)

    for spec in INVALID_ROW_SPECS:
        rows.append(_invalid_row(spec, seed))

    for probe in PROBE_ROWS:
        rows.append(
            {
                "sample_id": probe["sample_id"],
                "material_label": probe["material_label"],
                "material_name_zh": CLASS_PROFILES[probe["material_label"]]["name_zh"],
                "sample_group": "probe",
                **{key: float(value) for key, value in probe["features"].items()},
            }
        )

    x = x_grid(
        float(model_config["dataset"]["curve_x_min"]),
        float(model_config["dataset"]["curve_x_max"]),
        float(model_config["dataset"]["curve_x_step"]),
    )
    noise_sigma = float(model_config["dataset"]["curve_noise_sigma"])
    curves: Dict[str, Any] = {}
    for order, row in enumerate(rows):
        curve_seed = seed + 100003 * (order + 1)
        params = {key: row[key] for key in FEATURE_KEYS if row.get(key) is not None}
        if len(params) != len(FEATURE_KEYS):
            # 非法行（含缺失字段）不绘制曲线。
            continue
        y = spectrum_curve(params, x, curve_seed=curve_seed, noise_sigma=noise_sigma)
        curves[row["sample_id"]] = {"x": x.tolist(), **curve_to_json(x, y), "curve_seed": curve_seed}

    manifest = {
        "master_seed": seed,
        "generator": "spectra_lab.seed_data.generate_dataset",
        "samples_per_class": per_class,
        "bulk_rows": per_class * len(model_config["classes"]),
        "invalid_rows": len(INVALID_ROW_SPECS),
        "probe_rows": len(PROBE_ROWS),
        "total_rows": len(rows),
        "curve_points": int(x.shape[0]),
        "class_profiles": CLASS_PROFILES,
        "invalid_spec_ids": [spec["sample_id"] for spec in INVALID_ROW_SPECS],
        "probe_ids": [probe["sample_id"] for probe in PROBE_ROWS],
    }
    return {"rows": rows, "curves": curves, "x": x.tolist(), "manifest": manifest}


def write_dataset(dataset: Dict[str, Any], data_dir: Path | str = DATA_DIR) -> None:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_path = data_dir / SAMPLE_CSV.name
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for row in dataset["rows"]:
            writer.writerow({column: ("" if row.get(column) is None else row.get(column, "")) for column in COLUMNS})
    write_json(data_dir / CURVES_JSON.name, {"x": dataset["x"], "curves": dataset["curves"]})
    write_json(data_dir / GENERATION_MANIFEST.name, dataset["manifest"])


def main() -> None:
    config = load_model_config()
    dataset = generate_dataset(config)
    write_dataset(dataset)
    print(
        f"[seed_data] seed={config['master_seed']} rows={dataset['manifest']['total_rows']} "
        f"curves={len(dataset['curves'])} -> {SAMPLE_CSV}"
    )


if __name__ == "__main__":
    main()

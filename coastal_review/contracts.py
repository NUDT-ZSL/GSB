"""Canonical field, label and attribution contracts.

The task statement deliberately does not fix file names.  The loader accepts
common English and Chinese schemas and maps them to stable internal names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import (
    CAUSE_BOUNDARY,
    CAUSE_INDICATOR_CONFLICT,
    CAUSE_MISSING,
    CAUSE_OBSERVED,
    CAUSE_RARE_STRUCTURE,
    CAUSE_WAVE_TIDE,
    CAUSE_WET_JUMP,
    CLASS_ORDER,
)


def normalize_text(value: Any) -> str:
    """Normalize a column/value name for alias matching."""
    if value is None:
        return ""
    text = str(value).strip().lower()
    text = text.replace("（", "(").replace("）", ")")
    text = re.sub(r"[\s\-/\\:：;；,，.。\[\]【】{}()（）]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text


LABEL_ALIASES: dict[str, set[str]] = {
    "erosion": {
        "erosion", "eroded", "erosional", "erosion_coast", "retreat",
        "shoreline_erosion", "coastal_erosion", "侵蚀", "侵蚀岸段",
        "海岸侵蚀", "岸线侵蚀", "明显后退", "后退", "侵蚀类",
    },
    "accretion": {
        "accretion", "accreted", "deposition", "depositional", "progradation",
        "advance", "sedimentation", "淤积", "淤积岸段", "沉积", "淤涨",
        "岸线淤积", "海岸淤积", "淤积类",
    },
    "stable": {
        "stable", "stability", "steady", "unchanged", "stable_coast",
        "稳定", "稳定岸段", "基本稳定", "稳定类", "无明显变化",
    },
    "artificial": {
        "artificial", "artificial_modification", "artificial_change",
        "human_modified", "human_intervention", "anthropogenic",
        "engineered", "hard_engineered", "reclaimed", "reclamation",
        "疑似人工改造", "人工改造", "人工干预", "人工修改", "人为改造",
        "人工构筑物", "硬质护岸", "人工岸线", "疑似人工", "人工类",
    },
}

LABEL_ZH_ALIASES = {
    "侵蚀": "erosion",
    "侵蚀岸段": "erosion",
    "海岸侵蚀": "erosion",
    "岸线侵蚀": "erosion",
    "淤积": "accretion",
    "淤积岸段": "accretion",
    "沉积": "accretion",
    "稳定": "stable",
    "稳定岸段": "stable",
    "疑似人工改造": "artificial",
    "人工改造": "artificial",
    "人工干预": "artificial",
    "人为改造": "artificial",
}


def canonical_label(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw or raw.lower() in {"nan", "none", "null", "na", "--"}:
        return None
    key = normalize_text(raw)
    if key in LABEL_ALIASES:
        return key
    for canonical, aliases in LABEL_ALIASES.items():
        if key in {normalize_text(a) for a in aliases}:
            return canonical
    if raw in LABEL_ZH_ALIASES:
        return LABEL_ZH_ALIASES[raw]
    for canonical, aliases in LABEL_ALIASES.items():
        for alias in aliases:
            if len(alias) >= 2 and alias in raw:
                return canonical
    return f"other:{raw}"


def label_display(code: str) -> str:
    from . import CLASS_ZH

    return CLASS_ZH.get(code, code)


# Canonical numeric measurements.  Order is only used for documentation and
# tests; feature matrices are sorted independently of input column order.
NUMERIC_FEATURE_SPECS: dict[str, dict[str, Any]] = {
    "profile_elevation_diff_mean_m": {
        "zh": "剖面高程差均值(m)",
        "aliases": [
            "profile_elevation_diff_mean_m", "profile_elevation_diff_mean",
            "elevation_diff_mean_m", "elevation_diff_mean",
            "profile_elevation_stat_mean", "剖面高程差均值_m",
            "剖面高程差统计均值", "剖面高程差均值", "高程差均值",
        ],
        "direction": "erosion_loss",
    },
    "profile_elevation_diff_std_m": {
        "zh": "剖面高程差标准差(m)",
        "aliases": [
            "profile_elevation_diff_std_m", "profile_elevation_diff_std",
            "elevation_diff_std_m", "elevation_diff_std",
            "profile_elevation_stat_std", "剖面高程差标准差",
            "高程差标准差", "剖面高程差波动",
        ],
    },
    "profile_area_change_m2": {
        "zh": "剖面面积变化(m2)",
        "aliases": [
            "profile_area_change_m2", "profile_area_change",
            "profile_area_delta_m2", "area_change_m2", "area_change",
            "剖面面积变化_m2", "剖面面积变化", "剖面面积差", "剖面面积",
        ],
        "direction": "erosion_loss",
    },
    "shoreline_retreat_m": {
        "zh": "岸线后退量(m，正为后退)",
        "aliases": [
            "shoreline_retreat_m", "shoreline_retreat", "retreat_distance_m",
            "retreat_m", "shoreline_recession_m", "shoreline_recession",
            "shoreline_change_m", "shoreline_change", "coastline_change_m",
            "岸线后退量_m", "岸线后退量", "岸线后退距离", "岸线后退",
            "后退距离_m", "后退量", "岸线变化量", "岸线迁移量",
        ],
        "direction": "erosion_positive",
    },
    "foreshore_slope_change": {
        "zh": "前滨坡度变化",
        "aliases": [
            "foreshore_slope_change", "foreshore_slope_delta",
            "foreshore_slope", "beach_slope_change", "beach_slope",
            "前滨坡度变化", "前滨坡度", "滩面坡度变化", "坡度变化",
        ],
    },
    "vegetation_cover_change_ratio": {
        "zh": "植被覆盖变化比例",
        "aliases": [
            "vegetation_cover_change_ratio", "vegetation_cover_change",
            "vegetation_change_ratio", "vegetation_cover_delta",
            "vegetation_cover_ratio", "vegetation_coverage_change",
            "植被覆盖变化比例", "植被覆盖变化率", "植被覆盖变化",
            "植被覆盖率变化", "植被覆盖比例", "植被覆盖",
        ],
        "direction": "erosion_loss",
    },
    "wet_sand_width_m": {
        "zh": "湿沙带宽度(m)",
        "aliases": [
            "wet_sand_width_m", "wet_sand_width", "wet_sand_band_width_m",
            "wet_sand_width_meters", "wet_sand_band_width",
            "湿沙带宽度_m", "湿沙带宽度", "湿沙带宽", "湿沙带",
        ],
        "direction": "jump_sensitive",
    },
    "bare_rock_exposure_ratio": {
        "zh": "裸岩暴露比例",
        "aliases": [
            "bare_rock_exposure_ratio", "bare_rock_exposure",
            "bare_rock_ratio", "rock_exposure_ratio", "bare_rock_cover",
            "裸岩暴露比例", "裸岩暴露率", "裸岩暴露", "裸岩比例", "裸岩",
        ],
    },
    "hard_defense_coverage_ratio": {
        "zh": "硬质防护覆盖比例",
        "aliases": [
            "hard_defense_coverage_ratio", "hard_structure_coverage_ratio",
            "hard_defense_ratio", "artificial_structure_ratio",
            "seawall_coverage_ratio", "revetment_coverage_ratio",
            "硬质防护覆盖比例", "硬质护岸比例", "人工构筑物覆盖比例",
            "护岸覆盖比例", "硬质结构比例",
        ],
    },
    "tide_level_m": {
        "zh": "潮位(m)",
        "aliases": [
            "tide_level_m", "tide_level", "tidal_level_m", "tidal_level",
            "tide_height_m", "tide_height", "潮位_m", "潮位高度", "潮位",
        ],
    },
    "wave_height_m": {
        "zh": "波高(m)",
        "aliases": [
            "wave_height_m", "wave_height", "significant_wave_height_m",
            "sig_wave_height", "hs_m", "wave_h_m", "波高_m",
            "有效波高", "波高", "浪高",
        ],
    },
    "wave_energy_kwm": {
        "zh": "波能(kW/m)",
        "aliases": [
            "wave_energy_kwm", "wave_energy", "wave_power_kwm",
            "wave_power", "wave_energy_flux", "波能_kw_m", "波能",
            "波浪能量", "波浪功率",
        ],
    },
}

ID_ALIASES = {
    "segment_id": [
        "segment_id", "segmentid", "segment_no", "segment_code",
        "shoreline_segment_id", "coastal_segment_id", "reach_id",
        "岸段编号", "岸段id", "岸段ID", "岸段号", "岸段代码", "段编号",
        "岸段", "segment",
    ],
    "quarter_index": [
        "quarter_index", "quarter_no", "quarter_number", "quarter_order",
        "quarter_sequence", "season_index", "period_index", "observation_index",
        "季次序号", "季度序号", "季次编号", "观测季次", "季次",
    ],
    "quarter_label": [
        "quarter_label", "quarter", "quarter_name", "season_label",
        "season", "period_label", "observation_quarter", "survey_quarter",
        "季度标签", "季度", "季节季度", "观测季度",
    ],
    "observation_date": [
        "observation_date", "survey_date", "record_date", "measure_date",
        "date", "timestamp", "观测日期", "调查日期", "测量日期", "记录日期",
        "日期", "时间",
    ],
    "split": [
        "split", "dataset_split", "data_split", "partition", "fold",
        "subset", "split_name", "数据划分", "划分", "数据集划分", "折别",
    ],
    "review_conclusion": [
        "review_conclusion", "manual_conclusion", "field_conclusion",
        "review_label", "verified_label", "复核结论", "人工复核结论",
        "现场复核结论", "复核结果",
    ],
    "reviewer": ["reviewer", "analyst", "operator", "复核人", "分析员", "记录人"],
    "review_note": ["review_note", "note", "comment", "remarks", "复核备注", "备注", "说明"],
}

LABEL_COLUMN_ALIASES = {
    "label": [
        "label", "labels", "class", "classes", "category", "categories",
        "change_type", "change_label", "variation_type", "change_category",
        "truth_label", "ground_truth", "manual_label", "verified_type",
        "变化类型", "变化类别", "变化标签", "类别", "标签", "人工核定标签",
        "人工标签", "核定标签", "真实标签", "人工核定变化类型",
    ],
}

CATEGORICAL_ALIASES = {
    "segment_type": [
        "segment_type", "coast_type", "coastal_type", "shoreline_type",
        "岸段类型", "岸段分类", "海岸类型", "岸线类型", "地貌类型",
    ],
    "shoreline_material": [
        "shoreline_material", "coast_material", "sediment_material",
        "material", "substrate", "shoreline_substrate", "岸线材料",
        "海岸材料", "岸段材料", "底质类型", "沉积物类型", "材料类别",
    ],
    "region": [
        "region", "area", "zone", "district", "management_zone",
        "区域", "海区", "区段", "管理区", "行政区",
    ],
}

CAUSE_ALIASES = {
    "error_cause": [
        "error_cause", "true_error_cause", "real_error_cause", "failure_cause",
        "root_cause", "attribution_cause", "cause", "true_cause",
        "error_reason", "misclassification_cause", "人工核定出错成因",
        "真实出错成因", "真实成因", "出错成因", "错误成因", "归因标签",
        "成因", "原因",
    ],
    "cause_family": [
        "cause_family", "cause_type", "attribution_family", "error_family",
        "成因大类", "成因类型", "归因类型",
    ],
    "fusion_error_flag": [
        "fusion_error", "is_fusion_error", "fusion_mismatch",
        "融合判别与实际变化类型不符", "融合错误", "判别错误",
    ],
}

CAUSE_VALUE_MAP: dict[str, str] = {
    "missing_dominant": CAUSE_MISSING,
    "missing": CAUSE_MISSING,
    "missing_data": CAUSE_MISSING,
    "data_missing": CAUSE_MISSING,
    "lack_of_data": CAUSE_MISSING,
    "缺测主导": CAUSE_MISSING,
    "缺测": CAUSE_MISSING,
    "数据缺测": CAUSE_MISSING,
    "剖面缺测": CAUSE_MISSING,
    "缺测导致": CAUSE_MISSING,
    "observation_dominant": CAUSE_OBSERVED,
    "observed_dominant": CAUSE_OBSERVED,
    "observed": CAUSE_OBSERVED,
    "observation": CAUSE_OBSERVED,
    "observed_value": CAUSE_OBSERVED,
    "观测值主导": CAUSE_OBSERVED,
    "观测主导": CAUSE_OBSERVED,
    "观测值": CAUSE_OBSERVED,
    "实测值主导": CAUSE_OBSERVED,
    "wet_sand_jump": CAUSE_WET_JUMP,
    "wet_sand_width_jump": CAUSE_WET_JUMP,
    "wet_sand_jump_observed": CAUSE_WET_JUMP,
    "湿沙带跳变": CAUSE_WET_JUMP,
    "湿沙带宽度跳变": CAUSE_WET_JUMP,
    "湿沙跳变": CAUSE_WET_JUMP,
    "wave_tide": CAUSE_WAVE_TIDE,
    "wave_tide_forcing": CAUSE_WAVE_TIDE,
    "tide_wave": CAUSE_WAVE_TIDE,
    "潮位波候": CAUSE_WAVE_TIDE,
    "潮波扰动": CAUSE_WAVE_TIDE,
    "潮位与波候": CAUSE_WAVE_TIDE,
    "indicator_conflict": CAUSE_INDICATOR_CONFLICT,
    "feature_conflict": CAUSE_INDICATOR_CONFLICT,
    "指标冲突": CAUSE_INDICATOR_CONFLICT,
    "特征冲突": CAUSE_INDICATOR_CONFLICT,
    "rare_class": CAUSE_RARE_STRUCTURE,
    "rare_artificial": CAUSE_RARE_STRUCTURE,
    "rare_artificial_structure": CAUSE_RARE_STRUCTURE,
    "rare_category": CAUSE_RARE_STRUCTURE,
    "稀有类别": CAUSE_RARE_STRUCTURE,
    "稀少类别": CAUSE_RARE_STRUCTURE,
    "人工改造稀有类": CAUSE_RARE_STRUCTURE,
    "boundary": CAUSE_BOUNDARY,
    "boundary_ambiguity": CAUSE_BOUNDARY,
    "critical_boundary": CAUSE_BOUNDARY,
    "临界边界": CAUSE_BOUNDARY,
    "模型边界": CAUSE_BOUNDARY,
}

SPLIT_TRAIN_VALUES = {
    "train", "training", "fit", "fit_train", "train_set", "labeled_train",
    "训练", "训练集", "拟合",
}
SPLIT_HOLDOUT_VALUES = {
    "holdout", "held_out", "heldout", "test", "testing", "eval", "evaluation",
    "validate", "validation", "val", "dev", "留出", "留出集", "测试", "测试集",
    "验证", "验证集", "评估", "考核", "验收",
}


def canonical_cause(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "--"}:
        return None
    key = normalize_text(text)
    if key in CAUSE_VALUE_MAP:
        return CAUSE_VALUE_MAP[key]
    for alias, code in CAUSE_VALUE_MAP.items():
        if alias in key or (len(alias) >= 2 and alias in text):
            return code
    if "缺测" in text:
        return CAUSE_MISSING
    if "湿沙" in text and "跳" in text:
        return CAUSE_WET_JUMP
    if ("潮" in text or "波" in text) and ("扰动" in text or "影响" in text or "异常" in text):
        return CAUSE_WAVE_TIDE
    if "人工" in text or "改造" in text or "稀有" in text or "稀少" in text:
        return CAUSE_RARE_STRUCTURE
    if "观测" in text or "实测" in text:
        return CAUSE_OBSERVED
    return CAUSE_OBSERVED


def canonical_split(value: Any) -> str | None:
    if value is None:
        return None
    key = normalize_text(value)
    if key in SPLIT_TRAIN_VALUES:
        return "train"
    if key in SPLIT_HOLDOUT_VALUES:
        return "holdout"
    raw = str(value)
    if any(token in raw for token in ("训练",)):
        return "train"
    if any(token in raw for token in ("留出", "测试", "验证", "评估", "验收", "考核")):
        return "holdout"
    return None


def build_alias_lookup(groups: dict[str, list[str]]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical, aliases in groups.items():
        names = [canonical, *aliases]
        for name in names:
            lookup[normalize_text(name)] = canonical
    for spec_name, spec in NUMERIC_FEATURE_SPECS.items():
        for name in [spec_name, spec["zh"], *spec["aliases"]]:
            lookup[normalize_text(name)] = spec_name
    return lookup


COLUMN_ALIASES: dict[str, list[str]] = {
    **ID_ALIASES,
    **CATEGORICAL_ALIASES,
    **CAUSE_ALIASES,
    **LABEL_COLUMN_ALIASES,
}
ALIAS_LOOKUP = build_alias_lookup(COLUMN_ALIASES)


def canonical_column_name(column: Any) -> str:
    """Map a raw column name to a canonical name when known."""
    key = normalize_text(column)
    if key in ALIAS_LOOKUP:
        return ALIAS_LOOKUP[key]
    # Chinese semantic columns may include units or extra wording.

    def matches(candidate: str) -> bool:
        candidate_key = normalize_text(candidate)
        if not candidate_key:
            return False
        if key == candidate_key:
            return True
        if re.fullmatch(r"[a-z0-9_]+", candidate_key):
            return re.search(rf"(?:^|_){re.escape(candidate_key)}(?:_|$)", key) is not None
        return candidate_key in key

    for canonical, spec in NUMERIC_FEATURE_SPECS.items():
        candidates = [canonical, spec["zh"], *spec["aliases"]]
        for candidate in candidates:
            if matches(candidate):
                return canonical
    for group, aliases in COLUMN_ALIASES.items():
        for alias in [group, *aliases]:
            if matches(alias):
                return group
    return re.sub(r"[^0-9a-zA-Z_]+", "_", key).strip("_") or f"col_{abs(hash(str(column))) % 100000}"


@dataclass
class InputBundle:
    observations: Any = None
    metadata: Any = None
    labels: Any = None
    cause_truth: Any = None
    holdout_ids: list[str] = field(default_factory=list)
    train_ids: list[str] = field(default_factory=list)
    split_by_segment: dict[str, str] = field(default_factory=dict)
    input_files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def safe_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    text = str(value).strip().replace(",", "")
    if text in {"", "NA", "N/A", "null", "None", "nan", "--", "缺失"}:
        return None
    try:
        result = float(text)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def canonical_class_order(present: Iterable[str]) -> list[str]:
    present_set = set(present)
    ordered = [code for code in CLASS_ORDER if code in present_set]
    ordered.extend(sorted(code for code in present_set if code not in CLASS_ORDER))
    return ordered

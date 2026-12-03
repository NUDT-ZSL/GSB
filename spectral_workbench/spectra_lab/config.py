"""项目路径与配置文件加载。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "outputs"

SAMPLE_CSV = DATA_DIR / "spectra_samples.csv"
CURVES_JSON = DATA_DIR / "spectra_curves.json"
GENERATION_MANIFEST = DATA_DIR / "generation_manifest.json"

ANOMALIES_JSON = OUTPUT_DIR / "anomalies.json"
ANOMALIES_CSV = OUTPUT_DIR / "anomalies.csv"
MODEL_METRICS_JSON = OUTPUT_DIR / "model_metrics.json"
PREDICTIONS_JSON = OUTPUT_DIR / "predictions.json"
FEATURE_ENGINEERING_JSON = OUTPUT_DIR / "feature_engineering.json"
COUNTERFACTUALS_JSON = OUTPUT_DIR / "counterfactuals.json"
ATTRIBUTION_LIST_JSON = OUTPUT_DIR / "attribution_list.json"
RUN_SUMMARY_JSON = OUTPUT_DIR / "run_summary.json"
DIFF_REPORT_JSON = OUTPUT_DIR / "diff_report.json"
DIFF_REPORT_MD = OUTPUT_DIR / "diff_report.md"

# 七类数值特征的固定顺序（峰位两类、峰高两类、半高宽两类、基线斜率一类）。
POSITION_FEATURES = ["peak_pos_hi", "peak_pos_lo"]
HEIGHT_FEATURES = ["peak_height_hi", "peak_height_lo"]
FWHM_FEATURES = ["fwhm_hi", "fwhm_lo"]
SLOPE_FEATURE = "baseline_slope"
FEATURE_ORDER = [
    "peak_pos_hi",
    "peak_pos_lo",
    "peak_height_hi",
    "peak_height_lo",
    "fwhm_hi",
    "fwhm_lo",
    "baseline_slope",
]


def load_json(path: Path | str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_model_config() -> Dict[str, Any]:
    return load_json(CONFIG_DIR / "model_config.json")


def load_instrument_ranges() -> Dict[str, Any]:
    return load_json(CONFIG_DIR / "instrument_ranges.json")


def load_physical_constraints() -> Dict[str, Any]:
    return load_json(CONFIG_DIR / "physical_constraints.json")


def class_table(model_config: Dict[str, Any]) -> list[Dict[str, str]]:
    return list(model_config["classes"])


def class_codes(model_config: Dict[str, Any]) -> list[str]:
    return [item["code"] for item in model_config["classes"]]


def class_name_map(model_config: Dict[str, Any]) -> Dict[str, str]:
    return {item["code"]: item["name_zh"] for item in model_config["classes"]}

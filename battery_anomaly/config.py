"""全局固定配置：所有随机性均由固定整数种子驱动，运行不联网。"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SEED = 20240607
BATCH_ID = "BATCH-001"

N_CELLS = 60
N_CYCLES = 30
ANOMALY_RATIO = 0.30
N_CONFIRMED_POS = 5
N_CONFIRMED_NEG = 5

SEGMENTS = ("cc_charge", "cv_charge", "rest", "discharge")
SEGMENT_LABELS = {
    "cc_charge": "恒流充电段",
    "cv_charge": "恒压充电段",
    "rest": "静置段",
    "discharge": "放电段",
}

GRID_SIZE = 128
LATE_CYCLES = 10
DISCHARGE_PLATEAU_WINDOW = (0.20, 0.70)
CV_LATE_WINDOW = 0.70

FEATURE_NAMES = (
    "f_plateau_slope",
    "f_cc_duration_ratio",
    "f_charge_end_temp_rate",
    "f_capacity_fade_rate",
)
FEATURE_DESCRIPTIONS = {
    "f_plateau_slope": "放电中段电压平台斜率（V/归一化时间，末10循环均值）",
    "f_cc_duration_ratio": "恒流段时长占比（CC/(CC+CV)，末10循环均值）",
    "f_charge_end_temp_rate": "充电末段温升速率（°C/min，CV段后30%回归，末10循环均值）",
    "f_capacity_fade_rate": "容量衰减率（放电容量对循环序号回归斜率/均值，每循环）",
}

NEAR_ZERO_IQR = 1e-8
CORR_THRESHOLD = 0.90
PROB_EPS = 1e-6

COST_FP = 20.0
COST_FN = 100.0
FIXED_THRESHOLD = 0.5

RAW_DIR = REPO_ROOT / "data" / "raw"
RESULT_DIR = REPO_ROOT / "data" / "results"
REPORT_DIR = REPO_ROOT / "reports"
DB_PATH = RESULT_DIR / "battery_anomaly.sqlite"
CELLS_CSV = RAW_DIR / "cells.csv"
SEGMENTS_CSV = RAW_DIR / "segments.csv"
COST_CSV = RAW_DIR / "cost_table.csv"
META_JSON = RAW_DIR / "meta.json"


def ensure_dirs() -> None:
    for path in (RAW_DIR, RESULT_DIR, REPORT_DIR):
        path.mkdir(parents=True, exist_ok=True)

"""全局配置：所有随机种子、网格、基函数与判定常量集中声明。

任何阈值都以本文件的命名常量为准，分析流程不读取注入真值，
保证“生成 -> 读取样本 -> 平滑 -> 特征 -> 距离 -> 判定 -> 归因 -> 分级 -> 档案”
是一条可复算、可复核的流水线。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = WORKSPACE_ROOT / "samples"
TRUTH_DIR = SAMPLES_DIR / "truth"
OUTPUT_DIR = WORKSPACE_ROOT / "output"
ARCHIVE_DIR = OUTPUT_DIR / "archives"

BATCH_CURVES_CSV = SAMPLES_DIR / "batch_curves.csv"
STANDARD_CURVES_CSV = SAMPLES_DIR / "standard_curves.csv"
CONDITIONS_JSON = SAMPLES_DIR / "conditions.json"
MANIFEST_JSON = SAMPLES_DIR / "dataset_manifest.json"
INJECTION_TRUTH_JSON = TRUTH_DIR / "injection_truth.json"
GEN_CONFIG_JSON = TRUTH_DIR / "generation_config.json"

GRADING_CSV = OUTPUT_DIR / "grading_list.csv"
FEATURES_CSV = OUTPUT_DIR / "batch_features.csv"
ANOMALY_CSV = OUTPUT_DIR / "anomaly_list.csv"
SUMMARY_JSON = OUTPUT_DIR / "pipeline_summary.json"
STANDARD_REF_JSON = OUTPUT_DIR / "standard_reference.json"
REPORT_MD = OUTPUT_DIR / "形态分析报告.md"
ACCEPTANCE_JSON = OUTPUT_DIR / "acceptance_report.json"

# ---------------------------------------------------------------------------
# 确定性生成器配置
# ---------------------------------------------------------------------------
SEED = 20261202
GENERATOR_VERSION = "1.0.0"

TIME_UNIT = "min"          # 声明的时间刻度：分钟
RESPONSE_UNIT = "RU"       # 仪器流变响应单位（相对响应值）
T_MIN = 0.0
T_MAX = 30.0
SAMPLE_DT = 0.5            # 原始固定采样时刻间隔
N_SAMPLE = int(round((T_MAX - T_MIN) / SAMPLE_DT)) + 1  # 61
EVAL_DT = 0.1              # 统一函数型评估网格步长
N_EVAL = int(round((T_MAX - T_MIN) / EVAL_DT)) + 1      # 301

N_BATCHES = 24
BATCH_IDS = [f"B{i:03d}" for i in range(1, N_BATCHES + 1)]

# 标准样（无噪声真值形态，验收用已知峰位）
STD_CURVE_ID = "STANDARD-01"
STD_PEAK_T = 12.0          # 标准样已知峰位（声明时间刻度）
STD_AMPLITUDE = 9.0        # 主峰相对基线幅度
STD_SIGMA = 2.3            # 高斯宽度参数；理论 FWHM = 2.35482*sigma ≈ 5.42
STD_BASELINE = 1.0
STD_NOISE_SIGMA = 0.04
BATCH_NOISE_SIGMA = 0.055

# 自然批间过程波动（固定种子下的确定性抽样区间）
NATURAL_PEAK_SHIFT = 0.35    # 峰位随机抖动 ±min
NATURAL_WIDTH_FACTOR = (0.92, 1.08)
NATURAL_AMPLITUDE_FACTOR = (0.94, 1.06)
NATURAL_BASELINE_JITTER = 0.06

# 旧的单点/终点指标合格区间（仅作对照，不参与形态分级）
PEAK_SINGLE_POINT_SPEC = (8.0, 11.6)
ACIDITY_SPEC_DEGT = (72.0, 80.0)   # 终点酸度 °T

# 已知形态异常注入计划（真值，仅生成器与验收脚本读取）
# 三类：peak_shoulder 不对称肩峰 / baseline_drift 基线漂移 / peak_widening 峰宽展宽
INJECTION_PLAN = {
    "B003": {"type": "peak_shoulder", "delta_min": 3.40, "sigma_min": 0.70, "amplitude_ru": 4.40},
    "B011": {"type": "peak_shoulder", "delta_min": 2.60, "sigma_min": 0.70, "amplitude_ru": 3.80},
    "B019": {"type": "peak_shoulder", "delta_min": 3.40, "sigma_min": 0.70, "amplitude_ru": 3.80},
    "B005": {"type": "baseline_drift", "d_left_ru": 0.10, "d_right_ru": 1.15},
    "B014": {"type": "baseline_drift", "d_left_ru": -0.20, "d_right_ru": 0.95},
    "B022": {"type": "baseline_drift", "d_left_ru": 0.05, "d_right_ru": 1.45},
    "B007": {"type": "peak_widening", "width_factor": 1.50},
    "B016": {"type": "peak_widening", "width_factor": 1.62},
    "B023": {"type": "peak_widening", "width_factor": 1.42},
}

# 少量“轻度过程波动”批次：应落入关注级而非异常级（用于检验分级边界）
MILD_VARIATION_PLAN = {
    "B002": {"kind": "width_factor", "value": 1.13},
    "B010": {"kind": "peak_shift_min", "value": 0.30},
    "B018": {"kind": "baseline_offset_ru", "value": 0.10},
}

# ---------------------------------------------------------------------------
# 固定基函数组：夹紧端点的三次 B 样条（所有批次与标准样共用同一组基）
# ---------------------------------------------------------------------------
BASIS_TYPE = "cubic_bspline"
BSPLINE_DEGREE = 3
KNOT_STEP_MIN = 1.0


def sample_time_grid() -> np.ndarray:
    """原始采样时刻网格（所有批号统一）。"""
    return np.linspace(T_MIN, T_MAX, N_SAMPLE)


def eval_time_grid() -> np.ndarray:
    """统一函数型评估网格（平滑曲线、距离与特征共用）。"""
    return np.linspace(T_MIN, T_MAX, N_EVAL)


def bspline_knots() -> list[float]:
    """夹紧三次 B 样条节点向量：端点重复 degree+1 次，内部等距 KNOT_STEP。"""
    interior = np.arange(T_MIN + KNOT_STEP_MIN, T_MAX, KNOT_STEP_MIN)
    knots = [T_MIN] * (BSPLINE_DEGREE + 1)
    knots.extend(float(v) for v in interior)
    knots.extend([T_MAX] * (BSPLINE_DEGREE + 1))
    return knots


# ---------------------------------------------------------------------------
# 特征提取常量
# ---------------------------------------------------------------------------
BASELINE_EDGE_LEFT_MAX_T = 3.0    # 左端基线估计窗口 [0, 3]
BASELINE_EDGE_RIGHT_MIN_T = 27.0  # 右端基线估计窗口 [27, 30]
PEAK_ZONE_LO_T = 6.0              # 峰形通道权重区
PEAK_ZONE_HI_T = 24.0

PROMINENCE_MIN_RU = 0.40          # 多候选峰的最小突出度（平滑曲线上）
PLATEAU_REL_TOL = 0.012           # 峰顶平坦段容差 = rel * 峰幅
PLATEAU_ABS_TOL_RU = 0.12
SHOULDER_PROMINENCE_RU = 0.45     # 归因：次级候选峰突出度下限
SHOULDER_PLATEAU_WIDTH_MIN = 1.05 # 归因：异常宽平顶段宽度(min)
SHOULDER_ASYM_LO = 0.72           # 半高左右宽比异常区间（右肩）
SHOULDER_ASYM_HI = 1.38

BASELINE_DEV_LIMIT_RU = 0.30      # 归因：基线端偏差硬限
BASELINE_DEV_WARN_RU = 0.15
EDGE_SLOPE_DEV_LIMIT = 0.025      # 归因：边缘基线斜率偏差 RU/min

FWHM_RATIO_WARN = 1.12            # 分级/归因：相对标准 FWHM 倍数
FWHM_RATIO_LIMIT = 1.25
WIDEN_COOCCUR_SHOULDER_RATIO = 1.35  # 肩峰共存时，FWHM 比值超过此值才同时归因展宽
PEAK_SHIFT_WARN_MIN = 0.45        # 峰位偏移关注限
PEAK_SHIFT_LIMIT_MIN = 0.90
SLOPE_RATIO_WARN = 0.86           # 升降斜率相对标准偏小的关注限
SLOPE_RATIO_LIMIT = 0.72

# ---------------------------------------------------------------------------
# 带权重时间域距离
# ---------------------------------------------------------------------------
W_BASE_ZONE = 1.0
W_TRANSITION_ZONE = 1.25
W_PEAK_ZONE = 2.0
W_SLOPE_SHAPE = 0.75               # 峰区内按标准斜率幅值再加权
DISTANCE_NORMALIZE_BY = "standard_peak_amplitude"

# ---------------------------------------------------------------------------
# 自适应异常判定（稳健散布 + 高斯核密度 + 密度谷修正）
# ---------------------------------------------------------------------------
KDE_KERNEL = "gaussian"
KDE_BANDWIDTH_METHOD = "silverman_robust"
ROBUST_K_FENCE = 4.5               # 稳健围栏阈值倍数（中位数 + k*稳健尺度）
ROBUST_K_WATCH = 1.5               # 关注带距离倍数（低于异常阈值，形成 合格<关注<异常 层级）
DENSITY_VALLEY_MIN_GAP = 0.35      # 密度谷相对主峰密度的显著度要求

GRADE_PASS = "合格"
GRADE_WATCH = "关注"
GRADE_REJECT = "不合格"

CATEGORY_SHOULDER = "peak_shoulder"
CATEGORY_DRIFT = "baseline_drift"
CATEGORY_WIDEN = "peak_widening"

CATEGORY_LABELS = {
    CATEGORY_SHOULDER: "峰顶不对称肩峰",
    CATEGORY_DRIFT: "基线偏移/漂移",
    CATEGORY_WIDEN: "峰宽展宽",
}

# 验收容差
ACCEPT_STD_PEAK_TOL_MIN = 0.25
ACCEPT_STD_FWHM_REL_TOL = 0.10
ACCEPT_SHOULDER_POS_TOL_MIN = 1.6
ACCEPT_DRIFT_DEV_TOL_RU = 0.20
ACCEPT_FWHM_RATIO_TOL = 0.15

"""全局配置：路径、特征模式、确定性批次场景与迁移策略常量。

本项目只依赖 NumPy / scikit-learn / scipy（sklearn 自带）/ Tkinter（标准库），
CSV 读写使用标准库，保证在仅安装要求依赖的环境中也能反复运行。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
GROUND_TRUTH_DIR = DATA_DIR / "ground_truth"

ARTIFACT_DIR = REPO_ROOT / "artifacts"
PROCESSED_DIR = ARTIFACT_DIR / "processed"
BY_BATCH_DIR = PROCESSED_DIR / "by_batch"
TABLES_DIR = ARTIFACT_DIR / "tables"
METRICS_DIR = ARTIFACT_DIR / "metrics"
DIAGNOSTICS_DIR = ARTIFACT_DIR / "diagnostics"
MODEL_DIR = ARTIFACT_DIR / "models"
COMPARISON_DIR = ARTIFACT_DIR / "comparison"
REVIEW_DIR = ARTIFACT_DIR / "review"
LOG_DIR = ARTIFACT_DIR / "logs"
RUNS_DIR = ARTIFACT_DIR / "runs"

ALL_OUTPUT_DIRS = [
    RAW_DIR,
    GROUND_TRUTH_DIR,
    PROCESSED_DIR,
    BY_BATCH_DIR,
    TABLES_DIR,
    METRICS_DIR,
    DIAGNOSTICS_DIR,
    MODEL_DIR,
    COMPARISON_DIR,
    REVIEW_DIR,
    LOG_DIR,
    RUNS_DIR,
]

# 确定性随机种子：数据生成、模型训练均可复现。
SEED = 20261204

# 缺测注入比例（仅用于生成确定性样本；真实数据由加载器识别空值）。
MISSING_CELL_PROB = 0.012

# 权重裁剪策略：对权重最高的至少 15% 样本做分位 Winsorize，并设绝对上界。
CLIP_TOP_FRAC = 0.15
WEIGHT_CAP = 5.0
# 单维密度比的数值稳定护栏（乘积构造样本权重前）。
DIM_RATIO_GUARD = (0.15, 6.0)

# 阈值校准：在校准集上满足召回目标的前提下取最高阈值（漏检代价高）。
CALIB_RECALL_TARGET = 0.95

# 偏移判定分支阈值（在训练标准化尺度上）。
SHIFT_PSI_STRONG = 0.10
SHIFT_MEAN_DIFF = 0.35

# 放行政策（可在报告中复核的确定性规则）。
RELEASE_MAX_MISS_RATE = 0.10
CONDITIONAL_MAX_MISS_RATE = 0.20

# ---------------------------------------------------------------------------
# 特征模式：顺序即全项目对齐后的规范特征顺序（先图像后过程曲线）。
# 每项: (列名, 中文名, 分组, 反查工艺因素, 单位, 物理均值, 物理标准差)
# ---------------------------------------------------------------------------
IMAGE_FEATURES = [
    ("img_pore_area_frac", "图像-孔隙面积占比", "image", "气孔/未熔合图像表征", "%", 0.55, 0.16),
    ("img_spatter_area", "图像-飞溅面积", "image", "飞溅与过程稳定性", "mm2", 14.0, 4.0),
    ("img_meltpool_width_um", "图像-熔池宽度", "image", "熔池几何(层间图像)", "um", 140.0, 16.0),
    ("img_layer_texture_cv", "图像-层间纹理变异", "image", "铺粉均匀性/层间纹理", "CV", 0.18, 0.05),
    ("img_thermal_anomaly_frac", "图像-热异常占比", "image", "热异常监控", "%", 1.10, 0.35),
]

PROCESS_FEATURES = [
    ("proc_laser_power_w", "过程-激光功率", "process", "激光功率设置", "W", 220.0, 18.0),
    ("proc_scan_speed_mm_s", "过程-扫描速度", "process", "扫描速度", "mm/s", 1000.0, 120.0),
    ("proc_hatch_spacing_um", "过程-扫描间距", "process", "扫描间距", "um", 105.0, 12.0),
    ("proc_layer_thickness_um", "过程-铺粉层厚", "process", "铺粉层厚", "um", 35.0, 5.0),
    ("proc_energy_density", "过程-体能量密度", "process", "体能量密度(功率/速度/间距/层厚)", "J/mm3", 60.0, 8.0),
    ("proc_meltpool_temp_c", "过程-熔池温度", "process", "熔池温度监控", "C", 1600.0, 70.0),
    ("proc_cooling_rate_k_s", "过程-冷却速率", "process", "冷却速率/热历史", "K/s", 320000.0, 80000.0),
    ("proc_shield_gas_flow_lmin", "过程-保护气流量", "process", "保护气流量", "L/min", 14.0, 2.5),
]

FEATURE_SPECS = IMAGE_FEATURES + PROCESS_FEATURES
FEATURE_NAMES = [spec[0] for spec in FEATURE_SPECS]
FEATURE_CN = {spec[0]: spec[1] for spec in FEATURE_SPECS}
FEATURE_GROUP = {spec[0]: spec[2] for spec in FEATURE_SPECS}
FEATURE_FACTOR = {spec[0]: spec[3] for spec in FEATURE_SPECS}
FEATURE_UNIT = {spec[0]: spec[4] for spec in FEATURE_SPECS}
PHYS_MEAN = {spec[0]: spec[5] for spec in FEATURE_SPECS}
PHYS_STD = {spec[0]: spec[6] for spec in FEATURE_SPECS}
N_FEATURES = len(FEATURE_NAMES)

ID_COLUMNS = ["sample_id", "batch_id", "layer_id"]
META_COLUMNS = ["batch_id", "role", "powder_lot", "equipment_state", "n_samples",
                "shift_scenario", "shift_count", "seed"]

# 批次角色与场景定义（确定性样本的“内嵌偏移方向”真值来源）。
# shift.delta 为训练标准化尺度上的均值偏移量，符号即内嵌偏移方向。
BATCH_SPECS = [
    {
        "batch_id": "SRC-T01",
        "role": "train_fit",
        "powder_lot": "P_OLD-A",
        "equipment_state": "EQ-STD",
        "n_samples": 360,
        "shift_scenario": "source_reference",
        "shifts": [],
    },
    {
        "batch_id": "SRC-T02",
        "role": "train_fit",
        "powder_lot": "P_OLD-A",
        "equipment_state": "EQ-STD",
        "n_samples": 360,
        "shift_scenario": "source_reference",
        "shifts": [],
    },
    {
        "batch_id": "SRC-C01",
        "role": "train_calib",
        "powder_lot": "P_OLD-A",
        "equipment_state": "EQ-STD",
        "n_samples": 320,
        "shift_scenario": "source_calibration",
        "shifts": [],
    },
    {
        "batch_id": "SRC-E01",
        "role": "source_holdout",
        "powder_lot": "P_OLD-A",
        "equipment_state": "EQ-STD",
        "n_samples": 300,
        "shift_scenario": "source_holdout",
        "shifts": [],
    },
    {
        "batch_id": "CUR-S1",
        "role": "current_single_shift",
        "powder_lot": "P_NEW-B",
        "equipment_state": "EQ-ADJ-A",
        "n_samples": 360,
        "calib_frac": 0.5,
        "shift_scenario": "single_energy_down",
        "shifts": [
            {"feature": "proc_energy_density", "delta": -1.25,
             "root_cause": "换粉后吸收特性变化，设备状态 EQ-ADJ-A 下有效体能量密度整体下调，低能区未熔合风险升高"},
        ],
    },
    {
        "batch_id": "CUR-N0",
        "role": "current_no_shift",
        "powder_lot": "P_NEW-B",
        "equipment_state": "EQ-STD",
        "n_samples": 360,
        "calib_frac": 0.5,
        "shift_scenario": "no_shift_negative_control",
        "shifts": [],
    },
    {
        "batch_id": "CUR-M1",
        "role": "current_main_release",
        "powder_lot": "P_NEW-B",
        "equipment_state": "EQ-ADJ-B",
        "n_samples": 420,
        "calib_frac": 0.5,
        "shift_scenario": "multi_shift_main_furnace",
        "shifts": [
            {"feature": "proc_meltpool_temp_c", "delta": 1.15,
             "root_cause": "EQ-ADJ-B 功率/温控调整后熔池温度整体上移，高热区匙孔孔隙风险升高"},
            {"feature": "proc_shield_gas_flow_lmin", "delta": -1.10,
             "root_cause": "EQ-ADJ-B 保护气流量下调，飞溅与氧化风险升高"},
            {"feature": "img_layer_texture_cv", "delta": 1.05,
             "root_cause": "新粉末流动性差异叠加设备状态调整，层间纹理变异增大，铺粉均匀性下降"},
        ],
    },
]

REFERENCE_BATCH_IDS = ["SRC-T01", "SRC-T02"]
SOURCE_CALIB_BATCH_ID = "SRC-C01"
SOURCE_HOLDOUT_BATCH_ID = "SRC-E01"
CURRENT_BATCH_IDS = ["CUR-S1", "CUR-N0", "CUR-M1"]
MAIN_BATCH_ID = "CUR-M1"

# 缺陷生成机制（仅数据生成器使用；验收真值另存 ground_truth）。
# 系数作用在“训练标准化尺度”的特征上，构成确定性的潜在缺陷风险。
DEFECT_RISK_COEFFS = {
    "proc_energy_density": -1.70,
    "proc_meltpool_temp_c": 1.35,
    "proc_shield_gas_flow_lmin": -1.15,
    "img_layer_texture_cv": 1.05,
    "img_pore_area_frac": 0.90,
    "img_spatter_area": 0.70,
}
DEFECT_INTERCEPT = -2.8
# 近确定性潜在缺陷边界上的标注噪声率（模拟质检员/CT 标注的少量不一致）。
LABEL_NOISE_PROB = 0.02
DEFECT_DECISION_THRESHOLD = 0.0


def ensure_dirs() -> None:
    for path in ALL_OUTPUT_DIRS:
        path.mkdir(parents=True, exist_ok=True)

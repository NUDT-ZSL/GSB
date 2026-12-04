"""全局配置：路径、固定种子与诊断阈值。"""
from __future__ import annotations

from pathlib import Path

SEED = 20261205

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "output"
TABLE_DIR = OUTPUT_DIR / "tables"
IMAGE_DIR = OUTPUT_DIR / "images"
SNAPSHOT_DIR = OUTPUT_DIR / "snapshots"
REPORT_DIR = OUTPUT_DIR / "reports"

SAMPLE_V1_DIR = DATA_DIR / "sample_v1"
SAMPLE_V2_RETEST_DIR = DATA_DIR / "sample_v2_retest"
SAMPLE_V2_TEXTURE_DIR = DATA_DIR / "sample_v2_texture"

for _d in (TABLE_DIR, IMAGE_DIR, SNAPSHOT_DIR, REPORT_DIR,
           SAMPLE_V1_DIR, SAMPLE_V2_RETEST_DIR, SAMPLE_V2_TEXTURE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---- 诊断阈值（均可在构建报告中复核） ----
REF_ANGLE_TOL_DEG = 5.0        # 平滑法线 vs 解析参考法线：超过即列入误差清单
JUMP_ANGLE_THRESHOLD_DEG = 12.0  # 接缝两侧法线夹角突变阈值
FLIP_OPPOSITE_ANGLE_DEG = 150.0  # “副法线与对侧平滑法线方向相反”判定角
BASIS_DET_FLIP = 0.5           # 行列式小于该值视为左手系/翻转（正常为 +1）
ANOMALY_ANGLE_THRESHOLD_DEG = 22.0  # 变换后贴图法线 vs 平滑法线异常角
UV_SINGULAR_SINE = 1e-4        # UV 两边夹角正弦小于该值 -> 接近奇异
SEAM_PROXIMITY_M = 0.08        # 误差顶点与接缝边的空间交叉距离
SNAPSHOT_CHANGE_ANGLE_DEG = 0.1  # 快照法线/切线变化超过该角计为变化顶点/三角形

LIGHT_DIR = (0.42, 0.78, 0.58)   # 世界空间主光方向（指向光源）
FILL_LIGHT_DIR = (-0.55, 0.25, 0.45)

# 渲染分辨率
DEFAULT_RENDER_SIZE = (720, 540)
CLOSEUP_RENDER_SIZE = (860, 640)


def thresholds() -> dict:
    return {
        "seed": SEED,
        "ref_angle_tol_deg": REF_ANGLE_TOL_DEG,
        "jump_angle_threshold_deg": JUMP_ANGLE_THRESHOLD_DEG,
        "flip_opposite_angle_deg": FLIP_OPPOSITE_ANGLE_DEG,
        "basis_det_flip": BASIS_DET_FLIP,
        "anomaly_angle_threshold_deg": ANOMALY_ANGLE_THRESHOLD_DEG,
        "uv_singular_sine": UV_SINGULAR_SINE,
        "seam_proximity_m": SEAM_PROXIMITY_M,
        "snapshot_change_angle_deg": SNAPSHOT_CHANGE_ANGLE_DEG,
    }

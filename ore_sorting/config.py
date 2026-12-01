"""全局配置：列名、类别、代价矩阵、随机种子。"""

import numpy as np

SEED = 20261202

# 三类标签（索引即标签编码，顺序与混淆矩阵行列一致）
CLASSES = ("concentrate", "middling", "gangue")
CLASS_CN = ("精矿", "中矿", "脉石")
N_CLASSES = 3

# 纹理与颜色特征列
TEXTURE_COLS = ["texture_roughness", "texture_grain", "color_r", "color_g", "color_b"]
# 多光谱波段反射率列
BAND_COLS = ["band_vis", "band_nir", "band_swir", "band_tir"]
# 化验品位列（保留用于核对，不进入模型特征）
GRADE_COL = "grade"
LABEL_COL = "label"
ID_COL = "particle_id"

FEATURE_COLS = TEXTURE_COLS + BAND_COLS
REQUIRED_COLS = [ID_COL] + FEATURE_COLS + [GRADE_COL, LABEL_COL]

# 分层切分
TEST_SIZE = 0.3

# 梯度提升树参数（固定，保证可复现）
GBT_PARAMS = dict(
    n_estimators=180,
    max_depth=3,
    learning_rate=0.08,
    subsample=0.9,
    random_state=SEED,
)

# 交叉组合筛选
CROSS_TOP_K = 10
CROSS_CORR_LIMIT = 0.95

# 阈值搜索网格：对三类对数几率施加加性平移
THRESHOLD_GRID = np.round(np.linspace(-2.0, 2.0, 17), 4)


def base_cost_matrix():
    """业务基线代价矩阵 C[true][pred]，行/列顺序：精矿、中矿、脉石。"""
    return np.array(
        [
            [0.0, 4.0, 18.0],   # 真精矿：流失到脉石代价最高
            [3.0, 0.0, 6.0],    # 真中矿
            [20.0, 7.0, 0.0],   # 真脉石：混入精矿代价最高
        ],
        dtype=float,
    )


# 业务要求中默认使用的代价矩阵构造名
def default_cost_matrix():
    """业务默认代价矩阵（与基线一致）。"""
    return base_cost_matrix()


def reversed_cost_matrix():
    """代价矩阵反转：把脉石混入成本压低、精矿流失成本抬高。

    用于检验阈值搜索方向是否随代价反转而反向调整。
    """
    return np.array(
        [
            [0.0, 8.0, 24.0],   # 真精矿：流失代价进一步抬高
            [5.0, 0.0, 4.0],
            [4.0, 2.0, 0.0],    # 真脉石：混入精矿代价反而很低
        ],
        dtype=float,
    )


# 场景检验的样本量与占比
SURGE_N = 600
SURGE_GANGUE_RATIO = 0.65
BASE_GANGUE_RATIO = 0.25

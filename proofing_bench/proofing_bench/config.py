"""全局常量与默认参数（单一定义点，主流程与独立参考模块共用）。"""

import numpy as np

# 醒发阶段（模板标签即阶段索引）
STAGES = ("initial", "under_proofed", "ready", "over_proofed")
STAGE_INDEX = {name: idx for idx, name in enumerate(STAGES)}

# 表面状态
SURFACE_STATES = ("normal", "collapsed", "sticky", "bubbly")

# LBP（uniform riu2，P=8, R=1）
LBP_POINTS = 8
LBP_RADIUS = 1
LBP_BINS = 10  # 9 个均匀模式 + 1 个非均匀桶

# GLCM
GLCM_LEVELS = 16  # 灰度量化级数
GLCM_DIRECTIONS = 2  # 水平、垂直
GLCM_STATS = 2  # contrast、correlation

# 纹理单帧向量：LBP 直方图 + GLCM 对比度/相关性
TEXTURE_FRAME_DIM = LBP_BINS + GLCM_DIRECTIONS * GLCM_STATS
# 纹理通道：14 维帧向量的首段/末段均值（28）+ 纹理强度/纹理变化（2）
TEXTURE_BLOCK_DIM = 30

# 温度通道：整段/首段/末段各 4 个统计（q10/q50/q90/均值）+ 升温斜率
THERMAL_BLOCK_DIM = 13

# 融合表示：两个通道块 + 两路可用性标志
FUSION_DIM = TEXTURE_BLOCK_DIM + THERMAL_BLOCK_DIM + 2
TEXTURE_SLICE = slice(0, TEXTURE_BLOCK_DIM)
THERMAL_SLICE = slice(TEXTURE_BLOCK_DIM, TEXTURE_BLOCK_DIM + THERMAL_BLOCK_DIM)
AVAIL_OFFSET = TEXTURE_BLOCK_DIM + THERMAL_BLOCK_DIM

# 生成器默认参数
DEFAULT_IMAGE_SIZE = 28
DEFAULT_MINUTES = 10
DEFAULT_SEED = 20241104

# 对齐容差（分钟）
DEFAULT_TIMESTAMP_TOL = 0.25

# 可靠度映射范围
RELIABILITY_FLOOR = 0.05
RELIABILITY_CAP = 0.95
# 权重温度压缩系数（1.0 为不压缩，越小越接近等权）
RELIABILITY_WEIGHT_GAMMA = 0.5
# 块紧致度 softmax 温度（越小，越信任更紧致的视图通道）
BLOCK_WEIGHT_TEMPERATURE = 2.0

# 一致性采样与聚类
DEFAULT_N_ROUNDS = 10
DEFAULT_N_CLUSTERS = len(STAGES)
DEFAULT_KMEANS_ITERS = 60
DEFAULT_KMEANS_INIT = 8
DEFAULT_PERTURB_SCALE = 0.04
DEFAULT_CONSISTENCY_THRESHOLD = 0.75
# 跨视图阶段翻转达到该级别（簇编号差）才判为多视图矛盾
VIEW_FLIP_DISAGREEMENT_LEVEL = 2

# 局部密度离群度
DEFAULT_LOCAL_K = 5

# 参考模块允许偏差
REF_DIST_TOL = 1e-8
REF_CONSISTENCY_TOL = 1e-12


STAGE_TEMPERATURE_BASE = np.array([27.0, 29.0, 31.5, 34.0], dtype=np.float64)
STAGE_TEMPERATURE_SLOPE = np.array([0.06, 0.22, 0.46, 0.68], dtype=np.float64)
STAGE_TEXTURE_BUBBLE = np.array([0.55, 1.40, 2.70, 4.20], dtype=np.float64)

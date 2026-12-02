"""常量与地物类别定义。

整个处理台只依赖 NumPy 与 Pillow，类别用小整数编码，便于栅格运算与图像上色。
"""

import numpy as np

# 地物类别编码
BARE = 0       # 裸地
WETLAND = 1    # 湿地
WATER = 2      # 水系
ROAD = 3       # 道路

CLASS_NAME = {
    BARE: "bare",
    WETLAND: "wetland",
    WATER: "water",
    ROAD: "road",
}

NAME_TO_CLASS = {v: k for k, v in CLASS_NAME.items()}

# 诊断视图上色（RGB）
CLASS_RGB = {
    BARE: (214, 196, 158),
    WETLAND: (107, 168, 79),
    WATER: (63, 124, 196),
    ROAD: (208, 96, 96),
}

# 类别相容关系：道路直接跨越水系视为不相容（应通过桥/断开表达），
# 其余相邻关系视为相容，作为伪连接判定的语义依据。
INCOMPATIBLE_PAIRS = frozenset({
    tuple(sorted((ROAD, WATER))),
})

# 4-连通邻域偏移（行, 列）
NEIGHBOR_4 = ((-1, 0), (1, 0), (0, -1), (0, 1))

# 校正控制点残差容差（单位：统一网格像素）
CP_RESIDUAL_TOL = 0.6

# 拼接缝附近的检测带宽（像素）
SEAM_BAND = 12

# 缺陷候选与人工注入位置匹配的最大中心距离（像素，曼哈顿距离）
HIT_RADIUS = 18

# 断裂判定的最大像素间隙（跨越水平拼接缝，含畸变造成的横向错位）
FRACTURE_GAP = 8

# 断裂判定容许的高程差（水系高程连续）
ELEV_CONT_TOL = 4.0

DTYPE_CAT = np.uint8
DTYPE_ELEV = np.float32

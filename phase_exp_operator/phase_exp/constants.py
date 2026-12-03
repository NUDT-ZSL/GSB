"""固定常量与默认配置。"""

import math

# 固定随机种子：仓库内生成器按该种子产出样本，保证可复现。
DEFAULT_SEED = 20261204

# 误差上限默认值（复指数逐元素绝对误差）。
DEFAULT_ERROR_CAP = 1e-8

# 查表位数网格（表条目数为 2**bits + 1；含 5 位粗表以暴露误差上限触发）。
DEFAULT_TABLE_BITS = (5, 6, 8, 10, 12)

# 分块大小网格（每块包含的依赖边数）。
DEFAULT_CHUNK_SIZES = (16, 64, 256, 1024)

# 多项式修正阶数（三次 Taylor 修正，围绕查表网格节点展开）。
POLY_DEGREE = 3

# Cody-Waite 常数展开项数默认值。
DEFAULT_CW_TERMS = 3

# 小角度归约区间 [-PI/4, PI/4]。
SMALL_ANGLE_HALF = math.pi / 4.0

# Cody-Waite 对模 PI/2 的常数展开（float64 项）。
# 由高精度 PI/2 = 1.57079632679489661923132169163975144209858...
# 逐次取最近 float64 并求余得到（Decimal 80 位精度拆分）:
#   term0 = 1.5707963267948966      (0x1.921fb54442d18p+0)
#   term1 = 6.123233995736766e-17   (0x1.1a62633145c07p-54)
#   term2 = -1.4973849048591698e-33 (0x1.f1976b7ed8fbcp-110)
# 三项之和与真实 PI/2 的偏差 < 1e-49；在 float64 运算中第三项位于
# 1e-16 量级结果的舍入噪声之下，但仍按展开项记录。
CW_PI_OVER_2_TERMS: tuple[float, ...] = (
    1.5707963267948966,
    6.123233995736766e-17,
    -1.4973849048591698e-33,
)

# 象限 -> (sin 符号, cos 符号, sin 是否取小角 cos, cos 是否取小角 sin)
# x = q * PI/2 + r, r in [-PI/4, PI/4], quad = q mod 4。
QUADRANT_SIN_SIGN = (1.0, 1.0, -1.0, -1.0)
QUADRANT_COS_SIGN = (1.0, -1.0, -1.0, 1.0)
QUADRANT_SWAP = (False, True, False, True)

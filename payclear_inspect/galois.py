"""GF(2**8) 有限域算术（本原多项式 x**8+x**4+x**3+x**2+1，即 0x11D）。

纠删码要求在有限域上做矩阵运算。这里只用查表实现乘法、逆元与矩阵求逆，
域内加减法即按字节异或。
"""

_GF_POLY = 0x11D
_FIELD_SIZE = 256


def _build_tables():
    exp_table = [0] * (_FIELD_SIZE * 2)
    log_table = [0] * _FIELD_SIZE
    value = 1
    for exponent in range(_FIELD_SIZE - 1):
        exp_table[exponent] = value
        log_table[value] = exponent
        value <<= 1
        if value >= _FIELD_SIZE:
            value ^= _GF_POLY
    for exponent in range(_FIELD_SIZE - 1, _FIELD_SIZE * 2):
        exp_table[exponent] = exp_table[exponent - (_FIELD_SIZE - 1)]
    return tuple(exp_table), tuple(log_table)


EXP, LOG = _build_tables()


def add(a, b):
    """GF(2**8) 加法（即异或）。"""
    return a ^ b


def mul(a, b):
    """GF(2**8) 乘法（对数查表法）。"""
    if a == 0 or b == 0:
        return 0
    return EXP[LOG[a] + LOG[b]]


def inverse(a):
    """GF(2**8) 乘法逆元，0 无逆元。"""
    if a == 0:
        raise ZeroDivisionError("0 在 GF(2**8) 中没有乘法逆元")
    return EXP[(_FIELD_SIZE - 1) - LOG[a]]


def div(a, b):
    """GF(2**8) 除法。"""
    if b == 0:
        raise ZeroDivisionError("GF(2**8) 除数不能为 0")
    if a == 0:
        return 0
    return EXP[LOG[a] - LOG[b]]


def identity(size):
    """构造 size 阶单位矩阵。"""
    matrix = [[0] * size for _ in range(size)]
    for index in range(size):
        matrix[index][index] = 1
    return matrix


def invert(matrix):
    """高斯-约旦消元求 GF(2**8) 上的方阵逆矩阵。

    矩阵不可逆时抛出 ``ValueError``。
    """
    size = len(matrix)
    for row in matrix:
        if len(row) != size:
            raise ValueError("只能对方阵求逆")
    identity_matrix = identity(size)
    work = [list(matrix[row]) + identity_matrix[row] for row in range(size)]
    for column in range(size):
        pivot = next(
            (row for row in range(column, size) if work[row][column] != 0),
            None,
        )
        if pivot is None:
            raise ValueError("矩阵在 GF(2**8) 上不可逆")
        work[column], work[pivot] = work[pivot], work[column]
        pivot_value = work[column][column]
        if pivot_value != 1:
            factor = inverse(pivot_value)
            work[column] = [mul(entry, factor) for entry in work[column]]
        for row in range(size):
            if row == column or work[row][column] == 0:
                continue
            factor = work[row][column]
            work[row] = [
                add(entry, mul(factor, pivot_entry))
                for entry, pivot_entry in zip(work[row], work[column])
            ]
    return [row[size:] for row in work]


def mat_vec(matrix, vector):
    """矩阵乘列向量。"""
    return [_gf_dot(row, vector) for row in matrix]


def _gf_dot(row, vector):
    total = 0
    for coefficient, element in zip(row, vector):
        total ^= mul(coefficient, element)
    return total

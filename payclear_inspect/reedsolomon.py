"""GF(2**8) 上的 Reed-Solomon 条带纠删码（系统码 + Cauchy 校验矩阵）。

条带由 ``k`` 个数据块和 ``m`` 个校验分片组成，可容忍条带内任意至多 ``m``
个分片（数据块或校验分片）同时损坏。校验矩阵采用 Cauchy 矩阵：
``C[i][j] = 1 / (x_i XOR y_j)``，其任意同阶子方阵在 GF(2**8) 上都可逆，
因此取任意 ``k`` 个健康分片都能重建全部数据块。
"""

from . import galois


class UnrecoverableError(Exception):
    """条带内健康分片数量不足，超过可恢复上限。"""

    def __init__(self, stripe_index, missing, available, required):
        self.stripe_index = stripe_index
        self.missing = tuple(missing)
        self.available = available
        self.required = required
        super().__init__(
            "条带 %d 不可恢复：缺失/损坏分片 %d 个（%s），"
            "健康分片仅 %d 个，至少需要 %d 个健康分片"
            % (
                stripe_index,
                len(self.missing),
                ",".join(str(index) for index in self.missing),
                available,
                required,
            )
        )


def cauchy_matrix(rows, cols):
    """构造 rows x cols 的 Cauchy 矩阵，x_i=i，y_j=rows+j。"""
    if rows + cols > 256:
        raise ValueError("GF(2**8) 单条带最多支持 256 个分片")
    matrix = []
    for row_index in range(rows):
        line = []
        for col_index in range(cols):
            line.append(galois.inverse(row_index ^ (rows + col_index)))
        matrix.append(line)
    return matrix


def full_matrix(k, m):
    """完整编码矩阵：前 k 行为单位阵（系统码），后 m 行为 Cauchy 校验行。"""
    identity = galois.identity(k)
    parity = cauchy_matrix(m, k)
    return identity + parity


def encode(data_shards, m):
    """由 k 个数据分片生成 m 个校验分片，返回全部 k+m 个分片。"""
    k = len(data_shards)
    shard_len = len(data_shards[0])
    for shard in data_shards:
        if len(shard) != shard_len:
            raise ValueError("同一条带内分片长度必须一致（末块零填充到块大小）")
    matrix = full_matrix(k, m)
    all_shards = [bytes(shard) for shard in data_shards]
    for row in matrix[k:]:
        all_shards.append(vec_combine(row, data_shards))
    return all_shards


def vec_combine(coefficients, shards):
    """按 GF(2**8) 系数线性组合若干等长字节分片。"""
    if not shards:
        raise ValueError("至少需要一个分片参与线性组合")
    length = len(shards[0])
    result = bytearray(length)
    for coefficient, shard in zip(coefficients, shards):
        if coefficient == 0:
            continue
        if len(shard) != length:
            raise ValueError("参与组合的分片长度不一致")
        for index in range(length):
            result[index] ^= galois.mul(coefficient, shard[index])
    return bytes(result)


def reconstruct(shards, missing, k, m, stripe_index=0):
    """利用条带内任意 k 个健康分片重建缺失的数据分片。

    Args:
        shards: 长度 k+m 的列表，健康位置为 bytes，缺失/损坏位置为 ``None``。
        missing: 需要重建的数据分片下标（取值 0..k-1）。
        k: 数据分片数；m: 校验分片数。
        stripe_index: 条带编号，仅用于异常信息。

    Returns:
        ``{缺失下标: 重建 bytes}`` 字典。

    Raises:
        UnrecoverableError: 健康分片数少于 k（损坏数超过可恢复上限 m）。
    """
    if len(shards) != k + m:
        raise ValueError("分片数组长度应为 k+m")
    present = [index for index, shard in enumerate(shards) if shard is not None]
    if len(present) < k:
        raise UnrecoverableError(
            stripe_index,
            sorted(missing),
            available=len(present),
            required=k,
        )
    chosen = present[:k]
    matrix = full_matrix(k, m)
    survivor_matrix = [matrix[index] for index in chosen]
    decode_matrix = galois.invert(survivor_matrix)
    survivor_shards = [shards[index] for index in chosen]
    recovered = {}
    for missing_index in missing:
        recovered[missing_index] = vec_combine(
            decode_matrix[missing_index], survivor_shards
        )
    return recovered

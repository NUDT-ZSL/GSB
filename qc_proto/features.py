"""本地确定性特征提取器。

输入为 8 位灰度 PGM(P5) 图像，输出固定 16 维 int64 嵌入向量。
全部运算为确定性整数运算，不使用随机数、不访问网络。
"""

from __future__ import annotations

import numpy as np

EXTRACTOR_ID = "pgm-int16-v1"
EMBED_DIM = 16
_BAND_EDGES = (64, 128, 192)
_HASH_MASKS = (2147483647, 1073741789, 536870909, 268435399)


class FeatureError(Exception):
    """特征提取失败（文件缺失、格式非法等）。"""


def _read_pgm(path: str) -> np.ndarray:
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise FeatureError(f"无法读取图像: {exc}") from exc

    index = 0

    def next_token() -> bytes:
        nonlocal index
        while index < len(raw) and raw[index] in b" \t\r\n":
            index += 1
        if index >= len(raw):
            raise FeatureError("PGM 头部不完整")
        start = index
        while index < len(raw) and raw[index] not in b" \t\r\n":
            index += 1
        return raw[start:index]

    magic = next_token()
    if magic != b"P5":
        raise FeatureError(f"仅支持 P5 灰度 PGM，实际魔数={magic!r}")
    width = int(next_token())
    height = int(next_token())
    max_value = int(next_token())
    if max_value != 255:
        raise FeatureError(f"仅支持 maxval=255 的 PGM，实际={max_value}")
    index += 1  # 单字节头部分隔符
    payload = raw[index:index + width * height]
    if len(payload) != width * height:
        raise FeatureError(
            f"像素字节数不足: 期望 {width * height}，实际 {len(payload)}"
        )
    return np.frombuffer(payload, dtype=np.uint8).reshape(height, width)


def extract(path: str) -> np.ndarray:
    """提取固定维度整数嵌入向量，返回 dtype=int64、shape=(16,) 的数组。"""
    pixels = _read_pgm(path)
    height, width = pixels.shape
    flat = pixels.reshape(-1).astype(np.int64)

    mid_h, mid_w = height // 2, width // 2
    quadrants = (
        pixels[:mid_h, :mid_w],
        pixels[:mid_h, mid_w:],
        pixels[mid_h:, :mid_w],
        pixels[mid_h:, mid_w:],
    )
    # 0..3 四象限灰度均值（整数除法，纯整数语义）
    emb = np.empty(EMBED_DIM, dtype=np.int64)
    for idx, quadrant in enumerate(quadrants):
        emb[idx] = int(quadrant.sum()) // quadrant.size

    # 4..7 四条灰度带的像素计数
    emb[4] = int(np.count_nonzero(flat < _BAND_EDGES[0]))
    emb[5] = int(np.count_nonzero((flat >= _BAND_EDGES[0]) & (flat < _BAND_EDGES[1])))
    emb[6] = int(np.count_nonzero((flat >= _BAND_EDGES[1]) & (flat < _BAND_EDGES[2])))
    emb[7] = int(np.count_nonzero(flat >= _BAND_EDGES[2]))

    # 8..11 行方向相邻像素绝对差之和（整数梯度能量）
    row_diff = np.abs(pixels[:, 1:].astype(np.int64) - pixels[:, :-1].astype(np.int64))
    groups = np.array_split(row_diff, 4, axis=0)
    for idx, group in enumerate(groups):
        emb[8 + idx] = int(group.sum())

    # 12..15 四组确定性滚动哈希累加器（纯整数模运算）
    hashes = [0] * 4
    for order, value in enumerate(flat.tolist()):
        base = (order + 1) * (int(value) + 7)
        for idx, modulus in enumerate(_HASH_MASKS):
            hashes[idx] = (hashes[idx] * 31 + base) % modulus
    for idx, value in enumerate(hashes):
        emb[12 + idx] = value

    assert emb.shape == (EMBED_DIM,)
    return emb


def fingerprint_material(path: str) -> tuple[str, np.ndarray]:
    """返回 (提取器标识, 嵌入向量)，供快照指纹核对使用。"""
    return EXTRACTOR_ID, extract(path)

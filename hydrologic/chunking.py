"""五类确定性切分方案。

每个方案都是 ``data: bytes`` -> 产出 ``(start, end)`` 字节区间的生成器，
区间按流顺序拼接覆盖整个字节流且互不重叠。种子与方案固定后，
同一字节流在任意工作目录得到完全相同的切分计划。
"""

from __future__ import annotations

import random
from typing import Iterator

from . import config

Range = tuple[int, int]


def plan_bytewise(data: bytes) -> Iterator[Range]:
    n = len(data)
    for index in range(n):
        yield index, index + 1


def _random_fixed_size(data: bytes, seed: int, choices: tuple[int, ...]) -> Iterator[Range]:
    rng = random.Random(seed)
    pos = 0
    n = len(data)
    while pos < n:
        size = rng.choice(choices)
        end = pos + size
        if end > n:
            end = n
        yield pos, end
        pos = end


def plan_half_tag_random(data: bytes) -> Iterator[Range]:
    """方案二：半标签式随机小块。

    块长集中在 1..16 字节，边界以高概率落在键名/字符串标签内部，
    模拟终端把“半个标签”推送到网关、块边界切断键 token 的场景。
    """
    yield from _random_fixed_size(
        data,
        config.CHUNK_SEED_HALF_TAG,
        (1, 1, 1, 2, 2, 3, 3, 4, 5, 6, 8, 10, 12, 16),
    )


def _multibyte_cuts(data: bytes, seed: int) -> list[int]:
    """收集每个 UTF-8 多字节字符内部的确定性切分位置（块结束偏移）。"""
    rng = random.Random(seed)
    cuts: list[int] = []
    i = 0
    n = len(data)
    while i < n:
        byte = data[i]
        if byte < 0x80:
            i += 1
            continue
        if byte >> 5 == 0b110:
            length = 2
        elif byte >> 4 == 0b1110:
            length = 3
        elif byte >> 3 == 0b11110:
            length = 4
        else:
            length = 1  # 非法前导字节，按单字节跳过
        end = min(n, i + length)
        if end - i >= 2:
            cut = i + rng.randint(1, end - i - 1)
            if 0 < cut < n:
                cuts.append(cut)
        i = end
    return sorted(set(cuts))


def plan_mid_multibyte(data: bytes) -> Iterator[Range]:
    """方案三：多字节字符中间切分。

    强制在每个 UTF-8 多字节序列的字节之间下刀，其余间隙用 1..6 字节
    随机小块填充，保证“键名被切在多字节字符中间”在方案矩阵中必然发生。
    """
    rng = random.Random(config.CHUNK_SEED_MID_MULTIBYTE)
    forced = _multibyte_cuts(data, config.CHUNK_SEED_MID_MULTIBYTE)
    pos = 0
    n = len(data)
    for cut in forced:
        while cut - pos > 8:
            end = min(cut, pos + rng.randint(1, 6))
            yield pos, end
            pos = end
        yield pos, cut
        pos = cut
    while pos < n:
        end = min(n, pos + rng.randint(1, 6))
        yield pos, end
        pos = end


def plan_burst_large(data: bytes) -> Iterator[Range]:
    """方案四：突发大块。

    以 2KiB..32KiB 大块为主，每 4 个块中固定插入 1 个 1..4 字节的突发极小块
    （位置与长度由固定种子决定），模拟高水位时段终端突发推送与网关聚合抖动。
    """
    rng = random.Random(config.CHUNK_SEED_BURST_LARGE)
    pos = 0
    n = len(data)
    step = 0
    while pos < n:
        if step % 4 == 3:
            size = rng.randint(1, 4)
        else:
            size = rng.choice((2048, 4096, 8192, 16384, 32768))
        end = min(n, pos + size)
        yield pos, end
        pos = end
        step += 1


def plan_seeded_random(data: bytes) -> Iterator[Range]:
    """方案五：固定随机种子切分（块长 1..2048，偶发 64KiB 大块）。"""
    rng = random.Random(config.CHUNK_SEED_SEEDED)
    pos = 0
    n = len(data)
    while pos < n:
        if rng.random() < 0.05:
            size = rng.randint(4096, 65536)
        else:
            size = rng.randint(1, 2048)
        end = min(n, pos + size)
        yield pos, end
        pos = end


PLAN_FUNCTIONS = {
    config.SCHEME_BYTEWISE: plan_bytewise,
    config.SCHEME_HALF_TAG_RANDOM: plan_half_tag_random,
    config.SCHEME_MID_MULTIBYTE: plan_mid_multibyte,
    config.SCHEME_BURST_LARGE: plan_burst_large,
    config.SCHEME_SEEDED_RANDOM: plan_seeded_random,
}

PLAN_SEEDS = {
    config.SCHEME_BYTEWISE: 0,
    config.SCHEME_HALF_TAG_RANDOM: config.CHUNK_SEED_HALF_TAG,
    config.SCHEME_MID_MULTIBYTE: config.CHUNK_SEED_MID_MULTIBYTE,
    config.SCHEME_BURST_LARGE: config.CHUNK_SEED_BURST_LARGE,
    config.SCHEME_SEEDED_RANDOM: config.CHUNK_SEED_SEEDED,
}


def chunk_ranges(data: bytes, scheme: str) -> list[Range]:
    return list(PLAN_FUNCTIONS[scheme](data))


def iter_chunks(data: bytes, scheme: str) -> Iterator[bytes]:
    for start, end in PLAN_FUNCTIONS[scheme](data):
        yield data[start:end]


def lexical_boundary_stats(data: bytes, ranges: list[Range]) -> dict[str, int]:
    """统计切分边界落在何种词法区域（用于报告证明切割强度）。"""
    boundary_set = {end for _, end in ranges if 0 < end < len(data)}
    inside_string = 0
    inside_multibyte = 0
    inside_unicode_escape = 0
    in_string = False
    escaped = False
    i = 0
    n = len(data)
    while i < n:
        byte = data[i]
        if in_string:
            if escaped:
                escaped = False
                if byte == ord("u") and i >= 1 and data[i - 1:i] == b"\\":
                    pass
            elif byte == 0x5C:
                escaped = True
                # 边界落在 \uXXXX 转义区间内（反斜杠位置之后的 6 字节窗口）
                if data[i + 1:i + 2] == b"u":
                    for cut in range(i + 2, min(n, i + 6)):
                        if cut in boundary_set:
                            inside_unicode_escape += 1
            elif byte == 0x22:
                in_string = False
            if i in boundary_set and byte >= 0x80:
                inside_multibyte += 1
            if i in boundary_set:
                inside_string += 1
        elif byte == 0x22:
            in_string = True
        i += 1
    return {
        "chunk_count": len(ranges),
        "boundary_count": len(boundary_set),
        "boundaries_inside_string_bytes": inside_string,
        "boundaries_inside_multibyte_byte": inside_multibyte,
        "boundaries_inside_unicode_escape": inside_unicode_escape,
        "min_chunk": min((e - s for s, e in ranges), default=0),
        "max_chunk": max((e - s for s, e in ranges), default=0),
        "avg_chunk": round(len(data) / max(1, len(ranges)), 2),
    }

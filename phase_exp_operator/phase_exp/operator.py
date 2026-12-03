"""分块查表 + 多项式修正复指数算子。

对归约后的小角度 r（网格节点 g_i，格内偏移 delta = r - g_i）:

    sin(r) ≈ sin(g_i) + cos(g_i)·δ - sin(g_i)·δ²/2 - cos(g_i)·δ³/6
    cos(r) ≈ cos(g_i) - sin(g_i)·δ - cos(g_i)·δ²/2 + sin(g_i)·δ³/6

其中 sin(g_i) 为查表值，其余为三阶 Taylor 多项式修正（Horner 求值）。
随后按象限符号因子与 swap 映射还原 x 的 sin/cos，得到
复指数 e^{i x} 的虚部 im = sin x 与实部 re = cos x。

边按原始顺序切成大小 chunk_size 的块，块内 NumPy 向量化；
每块保留查表下标、网格节点与修正量，供逐块输出与审计。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from .constants import POLY_DEGREE
from .lut import SinLookupTable
from .models import ReductionResult

BLOCK_OVERHEAD_STEPS = 8


@dataclass
class ChunkResult:
    block_id: int
    chunk_index: int
    orig_start: int
    orig_end: int
    edge_ids: list[str]
    lut_index: np.ndarray
    grid_node: np.ndarray
    delta: np.ndarray
    lookup_sin: np.ndarray
    corr_sin: np.ndarray
    corr_cos: np.ndarray
    base_sin: np.ndarray
    base_cos: np.ndarray
    approx_re: np.ndarray
    approx_im: np.ndarray
    endpoint_hit: np.ndarray
    op_steps: int

    @property
    def edge_count(self) -> int:
        return int(self.orig_end - self.orig_start)

    @property
    def max_abs_corr(self) -> float:
        return float(
            max(
                float(np.max(np.abs(self.corr_sin))) if self.corr_sin.size else 0.0,
                float(np.max(np.abs(self.corr_cos))) if self.corr_cos.size else 0.0,
            )
        )


def per_edge_steps(poly_degree: int = POLY_DEGREE) -> int:
    """单条边的算子步数（透明计数模型）。

    1 步下标/偏移计算 + 2 步查表 gather(sin,cos)
    + 2*poly_degree 步两个修正多项式的 Horner 阶段。
    """
    return 1 + 2 + 2 * poly_degree


def count_operator_steps(
    n_edges: int,
    n_blocks: int,
    table: SinLookupTable,
    poly_degree: int = POLY_DEGREE,
) -> int:
    """总计算步数 = 建表 + 逐边算子 + 逐块开销。"""
    return (
        table.table_build_steps
        + n_edges * per_edge_steps(poly_degree)
        + n_blocks * BLOCK_OVERHEAD_STEPS
    )


def _correct_small_angle(
    table: SinLookupTable,
    r: np.ndarray,
) -> tuple[
    np.ndarray, np.ndarray, np.ndarray, np.ndarray,
    np.ndarray, np.ndarray, np.ndarray, np.ndarray,
]:
    """单块内：定位查表 + 三阶多项式修正。

    返回 (index, grid_node, delta, lookup_sin, corr_sin, corr_cos,
    base_sin, base_cos)。
    """
    index, grid_node, delta = table.locate(r)
    lookup_sin = table.sin_table[index]
    lookup_cos = table.cos_table[index]

    half = np.float64(0.5)
    sixth = np.float64(1.0 / 6.0)

    # corr_sin = δ*(c0 + δ*(-s0/2 + δ*(-c0/6)))
    corr_sin = delta * (
        lookup_cos
        + delta * (-lookup_sin * half + delta * (-lookup_cos * sixth))
    )
    # corr_cos = δ*(-s0 + δ*(-c0/2 + δ*(s0/6)))
    corr_cos = delta * (
        -lookup_sin
        + delta * (-lookup_cos * half + delta * (lookup_sin * sixth))
    )

    base_sin = lookup_sin + corr_sin
    base_cos = lookup_cos + corr_cos
    return index, grid_node, delta, lookup_sin, corr_sin, corr_cos, base_sin, base_cos


def _remap_quadrant(
    reduction: ReductionResult,
    sl: slice,
    base_sin: np.ndarray,
    base_cos: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """按象限符号因子与 swap 还原最终实部(re=cos x)与虚部(im=sin x)。"""
    sin_sign = reduction.sin_sign[sl]
    cos_sign = reduction.cos_sign[sl]
    sin_from_cos = reduction.sin_from_cos[sl]
    cos_from_sin = reduction.cos_from_sin[sl]

    sin_x_base = np.where(sin_from_cos, base_cos, base_sin)
    cos_x_base = np.where(cos_from_sin, base_sin, base_cos)
    approx_im = sin_sign * sin_x_base
    approx_re = cos_sign * cos_x_base
    return approx_re.astype(np.float64), approx_im.astype(np.float64)


def _execute_chunks(
    reduction: ReductionResult,
    table: SinLookupTable,
    chunk_size: int,
    edge_ids: list[str],
    poly_degree: int = POLY_DEGREE,
) -> list[ChunkResult]:
    """实际分块计算（不含计时）。"""
    if chunk_size < 1:
        raise ValueError(f"chunk_size 必须为正整数，收到 {chunk_size}")
    n_edges = int(reduction.reduced_angle.shape[0])
    if len(edge_ids) != n_edges:
        raise ValueError("edge_ids 长度与相位序列不一致")

    results: list[ChunkResult] = []
    block_id = 0
    for start in range(0, n_edges, chunk_size):
        end = min(start + chunk_size, n_edges)
        sl = slice(start, end)
        r_block = reduction.reduced_angle[sl]

        (
            index,
            grid_node,
            delta,
            lookup_sin,
            corr_sin,
            corr_cos,
            base_sin,
            base_cos,
        ) = _correct_small_angle(table, r_block)

        approx_re, approx_im = _remap_quadrant(reduction, sl, base_sin, base_cos)
        endpoint_hit = (index == 0) | (index == table.n_cells)

        steps_for_block = (
            (end - start) * per_edge_steps(poly_degree) + BLOCK_OVERHEAD_STEPS
        )
        results.append(
            ChunkResult(
                block_id=block_id,
                chunk_index=block_id,
                orig_start=start,
                orig_end=end,
                edge_ids=list(edge_ids[start:end]),
                lut_index=index,
                grid_node=grid_node,
                delta=delta,
                lookup_sin=lookup_sin,
                corr_sin=corr_sin,
                corr_cos=corr_cos,
                base_sin=base_sin,
                base_cos=base_cos,
                approx_re=approx_re,
                approx_im=approx_im,
                endpoint_hit=endpoint_hit,
                op_steps=steps_for_block,
            )
        )
        block_id += 1

    return results


def run_chunked_operator(
    reduction: ReductionResult,
    table: SinLookupTable,
    chunk_size: int,
    edge_ids: list[str] | None = None,
    poly_degree: int = POLY_DEGREE,
    repeats: int = 1,
) -> tuple[list[ChunkResult], float]:
    """按 chunk_size 分块执行近似算子。

    返回 (块结果列表, 算子耗时秒)；repeats>1 时重复执行并取最小耗时，
    以降低亚毫秒级 NumPy 小算子的调度噪声（计算结果确定性不变）。
    """
    n_edges = int(reduction.reduced_angle.shape[0])
    if edge_ids is None:
        edge_ids = [f"E{i + 1:06d}" for i in range(n_edges)]
    if repeats < 1:
        raise ValueError("repeats 必须 >= 1")

    results: list[ChunkResult] | None = None
    best_elapsed = float("inf")
    for _ in range(repeats):
        started = time.perf_counter()
        results = _execute_chunks(
            reduction, table, chunk_size, edge_ids, poly_degree=poly_degree
        )
        elapsed = time.perf_counter() - started
        best_elapsed = min(best_elapsed, elapsed)

    assert results is not None
    # 总步数中建表步数由调用方按 table 计入；块内步数已含逐边+块开销。
    return results, float(best_elapsed)


def concatenate_chunk_outputs(
    chunks: list[ChunkResult],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """把各块结果按原始边序拼接为 (approx_re, approx_im, lut_index, block_id)。"""
    approx_re = np.concatenate([c.approx_re for c in chunks])
    approx_im = np.concatenate([c.approx_im for c in chunks])
    lut_index = np.concatenate([c.lut_index for c in chunks])
    block_id = np.concatenate(
        [np.full(c.edge_count, c.block_id, dtype=np.int64) for c in chunks]
    )
    return approx_re, approx_im, lut_index, block_id

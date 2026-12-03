"""整数定点分块累加矩阵乘 + 反量化 + FP32 独立参考 + 排序。

整数路径（与 FP32 路径完全独立的代码）：
1. 量化码 ``qx`` (M,K)、``qw`` (K,N) 为整数；
2. 按缩放组把 K 轴切成 ``block_size`` 宽的累加块，逐块做 int64 矩阵乘，
   部分和按记录顺序累加到组累加器（整数加法精确、结合）；
3. 每组整数累加结果乘该组 ``sx * sw`` 反量化为实值得分。

分块大小只改变分块边界、累加顺序与逻辑访存/调用统计，不改变整数累加结果。
"""

from __future__ import annotations
import time
from typing import Any

import numpy as np

from .quant import CODE_DTYPE


def fp32_reference_scores(X: np.ndarray, W: np.ndarray) -> np.ndarray:
    """独立 FP32 参考矩阵乘：显式转 float32 后用 NumPy matmul。"""
    return np.matmul(X.astype(np.float32, copy=False),
                     W.astype(np.float32, copy=False)).astype(np.float64)


def rank_scores(scores: np.ndarray) -> np.ndarray:
    """返回排序索引矩阵 ``order``，order[i, r] 为第 r 名的类型列号。

    得分降序；同分时按类型列号升序（stable argsort of -scores）。
    """
    return np.argsort(-scores, axis=1, kind="stable")


def rank_positions(order: np.ndarray) -> np.ndarray:
    """由 order 得到 positions[i, j] = 类型 j 在器物 i 排序中的名次（0 基）。"""
    m, n = order.shape
    positions = np.empty((m, n), dtype=np.int64)
    rows = np.arange(m)[:, None]
    positions[rows, order] = np.arange(n)[None, :]
    return positions


def integer_blocked_matmul(
    qx: np.ndarray,
    qw: np.ndarray,
    groups: list[dict[str, Any]],
    bit_width: int,
    block_size: int,
    artifact_batch_size: int = 24,
    *,
    record_trace: bool = True,
) -> tuple[np.ndarray, dict[str, Any]]:
    """执行整数分块累加矩阵乘并反量化，返回 (scores float64, trace)。"""
    m, k = qx.shape
    n = qw.shape[1]
    code_bytes = np.dtype(CODE_DTYPE.get(bit_width, np.int8)).itemsize
    acc_bytes = np.dtype(np.int64).itemsize

    scores = np.zeros((m, n), dtype=np.float64)
    order_log: list[dict[str, Any]] = []
    k_partition_global: list[dict[str, Any]] = []
    for start in range(0, k, block_size):
        k_partition_global.append({"tile_id": len(k_partition_global),
                                   "k_start": start, "k_end": min(start + block_size, k),
                                   "width": min(block_size, k - start)})

    stats = {
        "bit_width": bit_width,
        "code_storage_bytes": code_bytes,
        "artifact_batch_size": int(artifact_batch_size),
        "n_artifact_batches": (m + artifact_batch_size - 1) // artifact_batch_size,
        "k_block_size": int(block_size),
        "k_tiles_global": len(k_partition_global),
        "scale_groups": len(groups),
        "gemm_calls": 0,
        "tiles_executed": 0,
        "feature_code_elements_read": 0,
        "weight_code_elements_read": 0,
        "feature_code_bytes_read": 0,
        "weight_code_bytes_read": 0,
        "accumulator_elements_touched": 0,
        "accumulator_bytes_touched": 0,
        "partial_elements_written": 0,
        "score_elements_written": int(m * n),
        "elapsed_ms": 0.0,
    }

    t0 = time.perf_counter()
    artifact_batches: list[dict[str, Any]] = []
    accumulation_seq = 0
    for batch_id, m0 in enumerate(range(0, m, artifact_batch_size)):
        m1 = min(m, m0 + artifact_batch_size)
        mbatch = m1 - m0
        batch_record = {"batch_id": batch_id, "artifact_row_start": m0,
                        "artifact_row_end": m1, "artifact_count": mbatch,
                        "tiles": []}
        for gid, group in enumerate(groups):
            cols = list(group["channels"])
            sx = float(group["x_scale"])
            sw = float(group["w_scale"])
            acc = np.zeros((mbatch, n), dtype=np.int64)
            tile_edges = list(range(0, len(cols), block_size))
            for tile_id, t0_col in enumerate(tile_edges):
                tile_cols = cols[t0_col:t0_col + block_size]
                px = qx[m0:m1][:, tile_cols].astype(np.int64, copy=False)
                pw = qw[tile_cols, :].astype(np.int64, copy=False)
                partial = px @ pw
                acc = acc + partial

                accumulation_seq += 1
                stats["gemm_calls"] += 1
                stats["tiles_executed"] += 1
                stats["feature_code_elements_read"] += mbatch * len(tile_cols)
                stats["weight_code_elements_read"] += len(tile_cols) * n
                stats["partial_elements_written"] += mbatch * n
                stats["accumulator_elements_touched"] += 2 * mbatch * n
                tile_record = {
                    "seq": accumulation_seq,
                    "batch_id": batch_id,
                    "group_id": group["group_id"],
                    "tile_id_in_group": tile_id,
                    "k_channels": [int(c) for c in tile_cols],
                    "k_start_global": int(tile_cols[0]),
                    "k_end_global": int(tile_cols[-1]) + 1,
                    "tile_width": len(tile_cols),
                    "accumulation": "acc_int64 += qx_tile @ qw_tile",
                }
                batch_record["tiles"].append(tile_record)
                if record_trace:
                    order_log.append(tile_record)
            scores[m0:m1] += acc.astype(np.float64) * (sx * sw)
            stats["accumulator_elements_touched"] += mbatch * n
        artifact_batches.append(batch_record)
    stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
    stats["feature_code_bytes_read"] = stats["feature_code_elements_read"] * code_bytes
    stats["weight_code_bytes_read"] = stats["weight_code_elements_read"] * code_bytes
    stats["accumulator_bytes_touched"] = (
        stats["accumulator_elements_touched"] * acc_bytes
        + stats["partial_elements_written"] * acc_bytes)
    stats["logical_bytes_total"] = (
        stats["feature_code_bytes_read"] + stats["weight_code_bytes_read"]
        + stats["accumulator_bytes_touched"])

    trace = {
        "partition": {
            "k_axis": int(k),
            "block_size": int(block_size),
            "artifact_batch_size": int(artifact_batch_size),
            "global_k_tiles": k_partition_global,
            "artifact_batches": artifact_batches,
        },
        "accumulation_order": order_log,
        "stats": stats,
    }
    return scores, trace


def scores_from_integer_codes(
    qx: np.ndarray,
    qw: np.ndarray,
    x_params: list[dict[str, Any]],
    w_params: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
    granularity: str,
    block_size: int,
    artifact_batch_size: int = 24,
) -> np.ndarray:
    """用任意整数码（如未截断原始码）按同一分组反量化计分，供归因反事实。"""
    from .quant import build_scale_groups

    groups = build_scale_groups(granularity, blocks)
    x_by_id = {p["group_id"]: p for p in x_params}
    w_by_id = {p["group_id"]: p for p in w_params}
    for g in groups:
        g["x_scale"] = x_by_id[g["group_id"]]["scale"]
        g["w_scale"] = w_by_id[g["group_id"]]["scale"]
    scores, _ = integer_blocked_matmul(
        qx, qw, groups,
        bit_width=int(x_params[0]["bit_width"]) if x_params else 8,
        block_size=block_size,
        artifact_batch_size=artifact_batch_size,
        record_trace=False,
    )
    return scores

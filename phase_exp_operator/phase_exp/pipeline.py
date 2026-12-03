"""单配置评估、网格基准与推荐配置。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from .constants import POLY_DEGREE
from .lut import SinLookupTable, build_sin_table
from .metrics import (
    EdgeErrors,
    block_metric_rows,
    cap_trigger_edge_ids,
    compute_edge_errors,
    error_distribution,
)
from .models import ReductionResult, ValidatedGraph
from .reduction import cody_waite_reduce
from .operator import (
    ChunkResult,
    concatenate_chunk_outputs,
    count_operator_steps,
    run_chunked_operator,
)
from .reference import reference_complex_exp


@dataclass
class ComboEvaluation:
    combo_id: str
    table_bits: int
    chunk_size: int
    error_cap: float
    cw_term_count: int
    table: SinLookupTable
    chunks: list[ChunkResult]
    approx_re: np.ndarray
    approx_im: np.ndarray
    lut_index: np.ndarray
    block_id: np.ndarray
    errors: EdgeErrors
    block_rows: list[dict[str, Any]]
    abs_distribution: dict[str, float]
    rel_distribution: dict[str, float]
    trigger_edges: list[str]
    n_blocks: int
    op_steps: int
    table_build_s: float
    operator_s: float
    throughput_eps: float
    coverage: dict[str, Any]
    special_checks: dict[str, Any]
    timing_repeats: int = 1

    @property
    def max_abs_err(self) -> float:
        return self.abs_distribution["max"]

    @property
    def cap_trigger_count(self) -> int:
        return len(self.trigger_edges)

    def summary_row(self) -> dict[str, Any]:
        return {
            "combo_id": self.combo_id,
            "table_bits": self.table_bits,
            "chunk_size": self.chunk_size,
            "table_size": self.table.size,
            "n_blocks": self.n_blocks,
            "op_steps": self.op_steps,
            "table_build_s": self.table_build_s,
            "operator_s": self.operator_s,
            "throughput_eps": self.throughput_eps,
            "timing_repeats": self.timing_repeats,
            "max_abs_err": self.max_abs_err,
            "mean_abs_err": self.abs_distribution["mean"],
            "p50_abs_err": self.abs_distribution["p50"],
            "p90_abs_err": self.abs_distribution["p90"],
            "p95_abs_err": self.abs_distribution["p95"],
            "p99_abs_err": self.abs_distribution["p99"],
            "p999_abs_err": self.abs_distribution["p999"],
            "max_rel_err": self.rel_distribution["max"],
            "error_cap": self.error_cap,
            "cap_trigger_count": self.cap_trigger_count,
            "cap_trigger_edges": ";".join(self.trigger_edges),
        }


def special_phase_checks(
    graph: ValidatedGraph,
    reduction: ReductionResult,
    errors: EdgeErrors,
) -> dict[str, Any]:
    """象限边界 / 整周期样本的归约残差与符号覆盖率核对。"""
    kinds = np.asarray(graph.kinds)
    residual = reduction.cw_residual
    quadrant = reduction.quadrant
    q = reduction.q

    period_mask = kinds == "period"
    boundary_mask = kinds == "boundary"

    period_truth_k = np.asarray(
        [int(t["truth_k"]) if str(t.get("truth_k", "")) != "" else 0 for t in graph.truth],
        dtype=np.int64,
    )
    period_q_expected = 4 * period_truth_k
    period_q_ok = bool(np.all(q[period_mask] == period_q_expected[period_mask])) if period_mask.any() else True

    boundary_m = np.asarray(
        [int(t["truth_m"]) if str(t.get("truth_m", "")) != "" else 0 for t in graph.truth],
        dtype=np.int64,
    )
    boundary_quad_expected = np.mod(boundary_m, 4)
    boundary_quad_ok = (
        bool(np.all(quadrant[boundary_mask] == boundary_quad_expected[boundary_mask]))
        if boundary_mask.any()
        else True
    )

    return {
        "period_count": int(period_mask.sum()),
        "period_max_abs_residual": float(np.max(np.abs(residual[period_mask]))) if period_mask.any() else 0.0,
        "period_max_abs_error": float(np.max(errors.abs_err_complex[period_mask])) if period_mask.any() else 0.0,
        "period_q_matches_4k": period_q_ok,
        "boundary_count": int(boundary_mask.sum()),
        "boundary_max_abs_residual": float(np.max(np.abs(residual[boundary_mask]))) if boundary_mask.any() else 0.0,
        "boundary_max_abs_error": float(np.max(errors.abs_err_complex[boundary_mask])) if boundary_mask.any() else 0.0,
        "boundary_quadrant_matches_m_mod_4": boundary_quad_ok,
        "normal_count": int((kinds == "normal").sum()),
    }


def coverage_report(
    graph: ValidatedGraph,
    reduction: ReductionResult,
    chunks: list[ChunkResult],
    lut_index: np.ndarray,
    table: SinLookupTable,
) -> dict[str, Any]:
    """分块覆盖与查表覆盖核对。"""
    block_sizes = [c.edge_count for c in chunks]
    quadrant_counts = {
        str(q): int(np.sum(reduction.quadrant == q)) for q in range(4)
    }
    endpoint_hits = int(sum(int(np.sum(c.endpoint_hit)) for c in chunks))
    return {
        "edges_total": graph.n_edges,
        "edges_processed": int(sum(block_sizes)),
        "blocks": len(chunks),
        "block_size_min": min(block_sizes) if block_sizes else 0,
        "block_size_max": max(block_sizes) if block_sizes else 0,
        "blocks_partition_edges": sum(block_sizes) == graph.n_edges,
        "quadrant_counts": quadrant_counts,
        "lut_bits": table.bits,
        "lut_cells": table.n_cells,
        "lut_entries": table.size,
        "lut_index_min": int(lut_index.min()) if lut_index.size else 0,
        "lut_index_max": int(lut_index.max()) if lut_index.size else 0,
        "lut_index_in_range": bool(
            lut_index.size
            and int(lut_index.min()) >= 0
            and int(lut_index.max()) <= table.n_cells
        ),
        "lut_endpoint_hits": endpoint_hits,
    }


def evaluate_combo(
    graph: ValidatedGraph,
    reduction: ReductionResult,
    ref_re: np.ndarray,
    ref_im: np.ndarray,
    table_bits: int,
    chunk_size: int,
    error_cap: float,
    table: SinLookupTable | None = None,
    poly_degree: int = POLY_DEGREE,
    timing_repeats: int = 1,
) -> ComboEvaluation:
    combo_id = f"b{table_bits}_c{chunk_size}"

    build_started = time.perf_counter()
    if table is None or table.bits != table_bits:
        table = build_sin_table(table_bits)
    table_build_s = time.perf_counter() - build_started

    chunks, operator_s = run_chunked_operator(
        reduction,
        table,
        chunk_size=chunk_size,
        edge_ids=graph.edge_ids,
        poly_degree=poly_degree,
        repeats=timing_repeats,
    )
    approx_re, approx_im, lut_index, block_id = concatenate_chunk_outputs(chunks)

    errors = compute_edge_errors(ref_re, ref_im, approx_re, approx_im)
    abs_dist = errors.distribution()
    rel_dist = error_distribution(errors.rel_err_complex)
    trigger_edges = cap_trigger_edge_ids(graph.edge_ids, errors.abs_err_complex, error_cap)
    block_rows = block_metric_rows(graph.edge_ids, block_id, errors, error_cap)

    n_blocks = len(chunks)
    op_steps = count_operator_steps(graph.n_edges, n_blocks, table, poly_degree)
    throughput = graph.n_edges / operator_s if operator_s > 0 else float("inf")

    coverage = coverage_report(graph, reduction, chunks, lut_index, table)
    special = special_phase_checks(graph, reduction, errors)

    return ComboEvaluation(
        combo_id=combo_id,
        table_bits=table_bits,
        chunk_size=chunk_size,
        error_cap=float(error_cap),
        cw_term_count=reduction.cw_term_count,
        table=table,
        chunks=chunks,
        approx_re=approx_re,
        approx_im=approx_im,
        lut_index=lut_index,
        block_id=block_id,
        errors=errors,
        block_rows=block_rows,
        abs_distribution=abs_dist,
        rel_distribution=rel_dist,
        trigger_edges=trigger_edges,
        n_blocks=n_blocks,
        op_steps=int(op_steps),
        table_build_s=float(table_build_s),
        operator_s=float(operator_s),
        throughput_eps=float(throughput),
        coverage=coverage,
        special_checks=special,
        timing_repeats=timing_repeats,
    )

def run_grid(
    graph: ValidatedGraph,
    cw_terms: int = 3,
    table_bits_list: tuple[int, ...] | list[int] = (6, 8, 10, 12),
    chunk_sizes: tuple[int, ...] | list[int] = (16, 64, 256, 1024),
    error_cap: float = 1e-8,
    timing_repeats: int = 5,
) -> tuple[ReductionResult, np.ndarray, np.ndarray, list[ComboEvaluation]]:
    """固定归约与参考，遍历查表位数 x 块大小网格。"""
    reduction = cody_waite_reduce(graph.phases, cw_terms=cw_terms)
    ref_re, ref_im = reference_complex_exp(graph.phases)

    combos: list[ComboEvaluation] = []
    for bits in table_bits_list:
        table = build_sin_table(int(bits))
        for chunk in chunk_sizes:
            combos.append(
                evaluate_combo(
                    graph,
                    reduction,
                    ref_re,
                    ref_im,
                    table_bits=int(bits),
                    chunk_size=int(chunk),
                    error_cap=error_cap,
                    table=table,
                    timing_repeats=timing_repeats,
                )
            )
    return reduction, ref_re, ref_im, combos


def recommend_config(
    combos: list[ComboEvaluation],
    error_cap: float,
) -> dict[str, Any]:
    """推荐规则（可解释、可复算，块大小选择不依赖易抖动的墙钟计时）:

    1. 硬约束：最大逐元素绝对误差 <= error_cap（即无触发边）；
    2. 在可行组合中取最小查表位数（误差预算驱动：表更小、建表步数更少）；
    3. 同一位数下取 op_steps 最小的块大小（分块簿记开销随块数下降，
       等价于取最大块；并列时再比实测吞吐），实测吞吐作为佐证写入依据。
    若无组合满足硬约束，则退化为全局最大误差最小的组合并标注。
    """
    feasible = [c for c in combos if c.cap_trigger_count == 0]
    throughput_leader = max(combos, key=lambda c: c.throughput_eps)
    error_leader = min(combos, key=lambda c: c.max_abs_err)

    if feasible:
        min_bits = min(c.table_bits for c in feasible)
        same_bits = [c for c in feasible if c.table_bits == min_bits]
        chosen = max(
            same_bits,
            key=lambda c: (-c.op_steps, c.throughput_eps, c.chunk_size),
        )
        rule = (
            f"在 max|err| <= {error_cap:.0e} 的可行组合中，选择最小查表位数 "
            f"bits={chosen.table_bits}；该位数下按确定性计算步数取最小者 "
            f"chunk={chosen.chunk_size}（op_steps={chosen.op_steps}，块数 {chosen.n_blocks}），"
            f"实测吞吐 {chosen.throughput_eps:.0f} edges/s 作为佐证。"
        )
        feasible_flag = True
    else:
        chosen = error_leader
        rule = (
            f"没有组合满足误差上限 {error_cap:.0e}；退化为最大误差最小的组合 "
            f"bits={chosen.table_bits}, chunk={chosen.chunk_size}，请提高查表位数或放宽上限。"
        )
        feasible_flag = False

    cap_failed = [c for c in combos if c.cap_trigger_count > 0]
    rationale = [
        (
            f"推荐配置 bits={chosen.table_bits}, chunk={chosen.chunk_size}: "
            f"max_abs_err={chosen.max_abs_err:.3e}, mean={chosen.abs_distribution['mean']:.3e}, "
            f"p99={chosen.abs_distribution['p99']:.3e}; "
            f"op_steps={chosen.op_steps}, 实测吞吐={chosen.throughput_eps:.1f} edges/s "
            f"(算子耗时 {chosen.operator_s * 1000:.2f} ms, 块数 {chosen.n_blocks})。"
        ),
        (
            f"误差上限 cap={error_cap:.0e} 下触发边数={chosen.cap_trigger_count}；"
            f"误差裕度 cap/max_err={error_cap / max(chosen.max_abs_err, 1e-300):.1f}x。"
        ),
        (
            "同位数各块大小步数/吞吐对比: "
            + ", ".join(
                f"chunk={c.chunk_size}: steps={c.op_steps}, tput={c.throughput_eps:.0f} eps"
                for c in sorted(same_bits, key=lambda c: c.chunk_size)
            )
            + "；步数最少者即推荐块大小。"
        ),
        (
            f"网格中吞吐最高组合为 bits={throughput_leader.table_bits}, "
            f"chunk={throughput_leader.chunk_size}，吞吐 "
            f"{throughput_leader.throughput_eps:.1f} edges/s，max_err="
            f"{throughput_leader.max_abs_err:.3e}（该组合"
            f"{'满足' if throughput_leader.cap_trigger_count == 0 else '不满足'}误差上限）。"
        ),
    ]
    for failed in sorted(cap_failed, key=lambda c: c.table_bits):
        rationale.append(
            f"未达标组合 bits={failed.table_bits}, chunk={failed.chunk_size}: "
            f"max_err={failed.max_abs_err:.3e} > cap={error_cap:.0e}，"
            f"触发边 {failed.cap_trigger_count} 条（示例: "
            f"{','.join(failed.trigger_edges[:5]) or '无'}）。"
        )

    return {
        "recommended_combo_id": chosen.combo_id,
        "table_bits": chosen.table_bits,
        "chunk_size": chosen.chunk_size,
        "error_cap": error_cap,
        "feasible_under_cap": feasible_flag,
        "rule": rule,
        "rationale": rationale,
        "chosen_metrics": chosen.summary_row(),
        "throughput_leader": throughput_leader.summary_row(),
        "error_leader_combo_id": error_leader.combo_id,
        "cap_failed_combo_ids": [c.combo_id for c in cap_failed],
    }


def edge_ledger_records(
    run_id: str,
    kind: str,
    combo: ComboEvaluation,
    graph: ValidatedGraph,
) -> list[dict[str, Any]]:
    """生成逐边账本记录（用于按边编号回查配置与误差）。"""
    records: list[dict[str, Any]] = []
    for i, edge_id in enumerate(graph.edge_ids):
        records.append(
            {
                "run_id": run_id,
                "kind": kind,
                "combo_id": combo.combo_id,
                "table_bits": combo.table_bits,
                "chunk_size": combo.chunk_size,
                "cw_term_count": combo.cw_term_count,
                "edge_id": edge_id,
                "orig_index": int(graph.orig_indices[i]),
                "seq_index": i,
                "kind_sample": graph.kinds[i],
                "block_id": int(combo.block_id[i]),
                "lut_index": int(combo.lut_index[i]),
                "abs_err": float(combo.errors.abs_err_complex[i]),
                "rel_err": float(combo.errors.rel_err_complex[i]),
                "cap_trigger": bool(combo.errors.abs_err_complex[i] > combo.error_cap),
            }
        )
    return records

"""运行产物写出：CSV / JSON / Markdown 报告。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .models import ReductionResult, ValidatedGraph
from .pipeline import ComboEvaluation


def ensure_dir(path: str | Path) -> Path:
    out = Path(path)
    out.mkdir(parents=True, exist_ok=True)
    return out


def write_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")


def write_reduction_csv(
    path: str | Path,
    graph: ValidatedGraph,
    reduction: ReductionResult,
) -> None:
    path = Path(path)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "seq_index", "orig_index", "edge_id", "phase", "q", "quadrant",
                "reduced_angle", "cw_residual", "cw_term_count",
                "sin_sign", "cos_sign", "sin_from_cos", "cos_from_sin",
            ]
        )
        for i, edge_id in enumerate(graph.edge_ids):
            writer.writerow(
                [
                    i,
                    graph.orig_indices[i],
                    edge_id,
                    repr(float(graph.phases[i])),
                    int(reduction.q[i]),
                    int(reduction.quadrant[i]),
                    repr(float(reduction.reduced_angle[i])),
                    repr(float(reduction.cw_residual[i])),
                    reduction.cw_term_count,
                    float(reduction.sin_sign[i]),
                    float(reduction.cos_sign[i]),
                    int(bool(reduction.sin_from_cos[i])),
                    int(bool(reduction.cos_from_sin[i])),
                ]
            )


def write_blocks_csv(path: str | Path, combo: ComboEvaluation) -> None:
    path = Path(path)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "block_id", "chunk_index", "orig_start", "orig_end", "edge_count",
                "table_bits", "chunk_size", "lut_cells", "op_steps",
                "max_abs_corr_sin", "max_abs_corr_cos", "index_boundary_hits",
                "first_edge_id", "last_edge_id",
            ]
        )
        for chunk in combo.chunks:
            writer.writerow(
                [
                    chunk.block_id,
                    chunk.chunk_index,
                    chunk.orig_start,
                    chunk.orig_end,
                    chunk.edge_count,
                    combo.table_bits,
                    combo.chunk_size,
                    combo.table.n_cells,
                    chunk.op_steps,
                    float(np.max(np.abs(chunk.corr_sin))) if chunk.corr_sin.size else 0.0,
                    float(np.max(np.abs(chunk.corr_cos))) if chunk.corr_cos.size else 0.0,
                    int(np.sum(chunk.endpoint_hit)),
                    chunk.edge_ids[0],
                    chunk.edge_ids[-1],
                ]
            )


def write_edge_blocks_csv(path: str | Path, combo: ComboEvaluation) -> None:
    """逐边保留块号、查表下标与多项式修正量（业务要求 3）。"""
    path = Path(path)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "seq_index", "edge_id", "block_id", "lut_index", "grid_node", "delta",
                "lookup_sin", "corr_sin", "corr_cos", "base_sin", "base_cos",
                "approx_re", "approx_im",
            ]
        )
        seq = 0
        for chunk in combo.chunks:
            for j, edge_id in enumerate(chunk.edge_ids):
                writer.writerow(
                    [
                        seq,
                        edge_id,
                        chunk.block_id,
                        int(chunk.lut_index[j]),
                        repr(float(chunk.grid_node[j])),
                        repr(float(chunk.delta[j])),
                        repr(float(chunk.lookup_sin[j])),
                        repr(float(chunk.corr_sin[j])),
                        repr(float(chunk.corr_cos[j])),
                        repr(float(chunk.base_sin[j])),
                        repr(float(chunk.base_cos[j])),
                        repr(float(chunk.approx_re[j])),
                        repr(float(chunk.approx_im[j])),
                    ]
                )
                seq += 1


def write_edge_errors_csv(
    path: str | Path,
    graph: ValidatedGraph,
    combo: ComboEvaluation,
    ref_re: np.ndarray,
    ref_im: np.ndarray,
    rich: bool = False,
) -> None:
    path = Path(path)
    header = [
        "seq_index", "orig_index", "edge_id", "kind", "block_id",
        "phase", "ref_re", "ref_im", "approx_re", "approx_im",
        "abs_err_re", "abs_err_im", "abs_err_complex", "rel_err_complex",
        "cap_trigger",
    ]
    if rich:
        header += ["lut_index", "delta", "corr_sin", "corr_cos"]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        for i, edge_id in enumerate(graph.edge_ids):
            row = [
                i,
                graph.orig_indices[i],
                edge_id,
                graph.kinds[i],
                int(combo.block_id[i]),
                repr(float(graph.phases[i])),
                repr(float(ref_re[i])),
                repr(float(ref_im[i])),
                repr(float(combo.approx_re[i])),
                repr(float(combo.approx_im[i])),
                repr(float(combo.errors.abs_err_re[i])),
                repr(float(combo.errors.abs_err_im[i])),
                repr(float(combo.errors.abs_err_complex[i])),
                repr(float(combo.errors.rel_err_complex[i])),
                int(bool(combo.errors.abs_err_complex[i] > combo.error_cap)),
            ]
            if rich:
                row += [
                    int(combo.lut_index[i]),
                    repr(float(combo.chunks[int(combo.block_id[i])].delta[
                        i - _block_start(combo, int(combo.block_id[i]))
                    ])),
                    repr(float(combo.chunks[int(combo.block_id[i])].corr_sin[
                        i - _block_start(combo, int(combo.block_id[i]))
                    ])),
                    repr(float(combo.chunks[int(combo.block_id[i])].corr_cos[
                        i - _block_start(combo, int(combo.block_id[i]))
                    ])),
                ]
            writer.writerow(row)


def _block_start(combo: ComboEvaluation, block_id: int) -> int:
    return combo.chunks[block_id].orig_start


def write_block_metrics_csv(path: str | Path, block_rows: list[dict[str, Any]]) -> None:
    path = Path(path)
    fields = [
        "block_id", "edge_count", "mean_abs_err", "max_abs_err",
        "p50_abs_err", "p90_abs_err", "p95_abs_err", "p99_abs_err", "p999_abs_err",
        "max_rel_err", "cap", "cap_trigger_count", "cap_trigger_edges",
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in block_rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def write_grid_csv(path: str | Path, combos: Iterable[ComboEvaluation]) -> None:
    path = Path(path)
    rows = [c.summary_row() for c in combos]
    fields = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _fmt(value: float) -> str:
    if value == 0.0:
        return "0"
    return f"{value:.3e}"


def write_run_report_md(
    path: str | Path,
    *,
    run_id: str,
    dataset_manifest: dict[str, Any],
    graph: ValidatedGraph,
    combo: ComboEvaluation,
    ledger_path: str,
) -> None:
    d = combo.abs_distribution
    lines: list[str] = []
    lines.append(f"# 单次运行报告 `{run_id}`")
    lines.append("")
    lines.append("## 配置")
    lines.append("")
    lines.append(f"- 查表位数 table_bits: `{combo.table_bits}`（表条目 {combo.table.size}，区间数 {combo.table.n_cells}）")
    lines.append(f"- 块大小 chunk_size: `{combo.chunk_size}`（块数 {combo.n_blocks}）")
    lines.append(f"- Cody-Waite 展开项数: `{combo.cw_term_count}`；多项式修正阶数: `3`")
    lines.append(f"- 误差上限 cap: `{combo.error_cap:.0e}`")
    lines.append(f"- 样本: 种子 `{dataset_manifest.get('seed')}`，有效边 {graph.n_edges} 条"
                 f"（normal {combo.special_checks['normal_count']} / boundary "
                 f"{combo.special_checks['boundary_count']} / period {combo.special_checks['period_count']}）")
    lines.append(f"- 计算步数 op_steps: `{combo.op_steps}`；算子耗时 `{combo.operator_s * 1000:.2f} ms`；"
                 f"吞吐 `{combo.throughput_eps:.0f} edges/s`（耗时取 {combo.timing_repeats} 次重复最小值）")
    lines.append("")
    lines.append("## 误差分布（相对 float64 逐边参考）")
    lines.append("")
    lines.append("| 指标 | mean | p50 | p90 | p95 | p99 | p999 | max |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    lines.append(
        "| abs\\|e^{ix}\\| | "
        + " | ".join(
            _fmt(d[name]) for name in ("mean", "p50", "p90", "p95", "p99", "p999", "max")
        )
        + " |"
    )
    lines.append("")
    lines.append(f"- 相对误差最大值: `{_fmt(combo.rel_distribution['max'])}`")
    lines.append(f"- 触发误差上限的边数: `{combo.cap_trigger_count}`")
    if combo.trigger_edges:
        shown = ", ".join(combo.trigger_edges[:20])
        more = f" …（共 {len(combo.trigger_edges)} 条）" if len(combo.trigger_edges) > 20 else ""
        lines.append(f"- 触发边编号: `{shown}{more}`")
    else:
        lines.append("- 所有边均在误差上限内。")
    lines.append("")
    lines.append("## 归约残差与覆盖率（验收核对）")
    lines.append("")
    sc = combo.special_checks
    cv = combo.coverage
    lines.append(f"- 整周期样本 {sc['period_count']} 条：最大归约残差 `{_fmt(sc['period_max_abs_residual'])}`，"
                 f"最大近似误差 `{_fmt(sc['period_max_abs_error'])}`，q=4k 全部成立: `{sc['period_q_matches_4k']}`")
    lines.append(f"- 象限边界样本 {sc['boundary_count']} 条：最大归约残差 `{_fmt(sc['boundary_max_abs_residual'])}`，"
                 f"最大近似误差 `{_fmt(sc['boundary_max_abs_error'])}`，象限与 m mod 4 全部一致: "
                 f"`{sc['boundary_quadrant_matches_m_mod_4']}`")
    lines.append(f"- 分块覆盖: 处理 {cv['edges_processed']}/{cv['edges_total']} 边，"
                 f"{cv['blocks']} 块，分块严格划分: `{cv['blocks_partition_edges']}`")
    lines.append(f"- 查表下标范围 `[{cv['lut_index_min']}, {cv['lut_index_max']}]`，"
                 f"合法范围 `[0, {cv['lut_cells']}]`（表 {cv['lut_entries']} 节点）: "
                 f"`{cv['lut_index_in_range']}`；端点节点命中 {cv['lut_endpoint_hits']} 边")
    lines.append(f"- 象限分布: {cv['quadrant_counts']}")
    lines.append("")
    lines.append("## 产物与账本")
    lines.append("")
    lines.append(f"- 误差账本: `{ledger_path}`（运行记录 `ledger.jsonl`，逐边回查 `edge_ledger.jsonl`）")
    lines.append("- 回查示例: `python run.py query-edge --edge <edge_id>`")
    lines.append("")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_benchmark_report_md(
    path: str | Path,
    *,
    run_id: str,
    combos: list[ComboEvaluation],
    recommendation: dict[str, Any],
    dataset_manifest: dict[str, Any],
) -> None:
    lines: list[str] = []
    lines.append(f"# 误差—吞吐对比基准 `{run_id}`")
    lines.append("")
    lines.append(f"样本种子 `{dataset_manifest.get('seed')}`，边数 "
                 f"{combos[0].coverage['edges_total'] if combos else 0}；"
                 f"误差上限 `{recommendation['error_cap']:.0e}`；Cody-Waite 项数 "
                 f"`{combos[0].cw_term_count if combos else '-'}`；"
                 f"吞吐耗时取 {combos[0].timing_repeats if combos else '-'} 次重复最小值。")
    lines.append("")
    lines.append("## 对比表")
    lines.append("")
    lines.append(
        "| bits | chunk | 表条目 | 块数 | op_steps | 算子耗时(ms) | 吞吐(edges/s) | "
        "max\\|err\\| | p99 | mean | max rel | 触发边数 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for c in combos:
        lines.append(
            "| {bits} | {chunk} | {size} | {blocks} | {steps} | {ms:.2f} | {tput:.0f} | "
            "{maxe} | {p99} | {mean} | {rel} | {trig} |".format(
                bits=c.table_bits,
                chunk=c.chunk_size,
                size=c.table.size,
                blocks=c.n_blocks,
                steps=c.op_steps,
                ms=c.operator_s * 1000.0,
                tput=c.throughput_eps,
                maxe=_fmt(c.max_abs_err),
                p99=_fmt(c.abs_distribution["p99"]),
                mean=_fmt(c.abs_distribution["mean"]),
                rel=_fmt(c.rel_distribution["max"]),
                trig=c.cap_trigger_count,
            )
        )
    lines.append("")
    lines.append("## 推荐配置")
    lines.append("")
    lines.append(f"- 推荐: `bits={recommendation['table_bits']}`, "
                 f"`chunk_size={recommendation['chunk_size']}` "
                 f"（combo `{recommendation['recommended_combo_id']}`，"
                 f"满足上限: `{recommendation['feasible_under_cap']}`）")
    lines.append(f"- 规则: {recommendation['rule']}")
    for item in recommendation["rationale"]:
        lines.append(f"- 依据: {item}")
    lines.append("")
    lines.append("## 验收核对（推荐组合）")
    lines.append("")
    chosen = next(c for c in combos if c.combo_id == recommendation["recommended_combo_id"])
    sc = chosen.special_checks
    cv = chosen.coverage
    lines.append(f"- 整周期残差 max `{_fmt(sc['period_max_abs_residual'])}`，"
                 f"q=4k 一致 `{sc['period_q_matches_4k']}`；"
                 f"边界象限一致 `{sc['boundary_quadrant_matches_m_mod_4']}`，"
                 f"边界残差 max `{_fmt(sc['boundary_max_abs_residual'])}`。")
    lines.append(f"- 分块覆盖 `{cv['edges_processed']}/{cv['edges_total']}`，"
                 f"划分严格 `{cv['blocks_partition_edges']}`，"
                 f"查表下标范围合法 `{cv['lut_index_in_range']}`。")
    lines.append("")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")

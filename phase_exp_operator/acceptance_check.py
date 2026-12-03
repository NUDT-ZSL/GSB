#!/usr/bin/env python3
"""验收自检脚本。

对照任务验收标准做端到端核对：
  A. 校验与规范化：边端点属于节点集、相位有限、权重非负、边序保留；
  B. 归约：整周期样本残差处于 float64 噪声量级且 q=4k；
     象限边界样本象限与 truth_m mod 4 一致；
  C. 近似精度：分块查表+多项式结果相对 float64 逐边参考的最大误差 <= cap；
  D. 覆盖率：所有边被分块处理且块严格划分，查表下标合法；
  E. 账本：output 下账本可解析且逐边索引覆盖全部边（若已运行 run/benchmark）。

用法:
    python acceptance_check.py
    python acceptance_check.py --data-dir data --bits 6 --chunk-size 1024 --cap 1e-8
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from phase_exp.io_csv import load_dataset
from phase_exp.ledger import ErrorLedger
from phase_exp.pipeline import evaluate_combo
from phase_exp.reduction import cody_waite_reduce
from phase_exp.reference import reference_complex_exp
from phase_exp.validation import validate_dataset


def _check(name: str, ok: bool, detail: str, failures: list[str]) -> bool:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}: {detail}")
    if not ok:
        failures.append(name)
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="phase-exp 验收自检")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--output-dir", default="output")
    parser.add_argument("--bits", type=int, default=6)
    parser.add_argument("--chunk-size", type=int, default=1024)
    parser.add_argument("--cap", type=float, default=1e-8)
    parser.add_argument("--residual-tol", type=float, default=1e-12)
    args = parser.parse_args(argv)

    failures: list[str] = []
    print("=" * 72)
    print("phase-exp-operator 验收自检")
    print("=" * 72)

    dataset = load_dataset(args.data_dir)
    graph = validate_dataset(dataset)
    _check(
        "A1 逐条校验",
        not graph.issues and graph.n_edges == len(dataset.edges),
        f"节点 {len(dataset.node_ids)}，边表 {len(dataset.edges)} 行，"
        f"有效 {graph.n_edges}，问题 {len(graph.issues)}",
        failures,
    )
    _check(
        "A2 原始边序保留",
        graph.orig_indices == list(range(graph.n_edges)),
        f"orig_index 为 0..{graph.n_edges - 1} 的连续排列",
        failures,
    )

    reduction = cody_waite_reduce(graph.phases, cw_terms=3)
    kinds = np.asarray(graph.kinds)
    truth_k = np.asarray(
        [int(t["truth_k"]) if str(t.get("truth_k", "")) != "" else 0 for t in graph.truth],
        dtype=np.int64,
    )
    truth_m = np.asarray(
        [int(t["truth_m"]) if str(t.get("truth_m", "")) != "" else 0 for t in graph.truth],
        dtype=np.int64,
    )
    period_mask = kinds == "period"
    boundary_mask = kinds == "boundary"

    period_res = float(np.max(np.abs(reduction.cw_residual[period_mask])))
    period_q_ok = bool(np.all(reduction.q[period_mask] == 4 * truth_k[period_mask]))
    _check(
        "B1 整周期归约残差",
        period_res < args.residual_tol,
        f"period n={int(period_mask.sum())}，max|r|={period_res:.3e} "
        f"(tol={args.residual_tol:.0e})",
        failures,
    )
    _check("B2 整周期 q=4k", period_q_ok, "所有 period 边 q 等于 4*truth_k", failures)

    boundary_quad_ok = bool(
        np.all(reduction.quadrant[boundary_mask] == np.mod(truth_m[boundary_mask], 4))
    )
    boundary_res = float(np.max(np.abs(reduction.cw_residual[boundary_mask])))
    _check(
        "B3 象限边界符号/象限一致",
        boundary_quad_ok,
        f"boundary n={int(boundary_mask.sum())}，quad==m mod 4 全部成立；"
        f"max|r|={boundary_res:.3e}（含设计偏移）",
        failures,
    )

    ref_re, ref_im = reference_complex_exp(graph.phases)
    combo = evaluate_combo(
        graph, reduction, ref_re, ref_im,
        table_bits=args.bits, chunk_size=args.chunk_size, error_cap=args.cap,
    )
    max_err = combo.max_abs_err
    _check(
        "C1 近似误差 vs float64 逐边参考",
        max_err <= args.cap,
        f"bits={args.bits}, chunk={args.chunk_size}: max|err|={max_err:.3e}, "
        f"p99={combo.abs_distribution['p99']:.3e}, cap={args.cap:.0e}, "
        f"触发边 {combo.cap_trigger_count}",
        failures,
    )
    period_err = float(np.max(combo.errors.abs_err_complex[period_mask]))
    _check(
        "C2 整周期相位近似一致性",
        period_err < 1e-12,
        f"period 样本最大近似误差 {period_err:.3e}（推荐配置下应接近 0）",
        failures,
    )

    cv = combo.coverage
    _check(
        "D1 分块覆盖率",
        cv["edges_processed"] == graph.n_edges and cv["blocks_partition_edges"],
        f"处理 {cv['edges_processed']}/{cv['edges_total']}，{cv['blocks']} 块，"
        f"严格划分={cv['blocks_partition_edges']}",
        failures,
    )
    _check(
        "D2 查表下标合法",
        cv["lut_index_in_range"],
        f"下标范围 [{cv['lut_index_min']}, {cv['lut_index_max']}]，"
        f"合法上界 {cv['lut_cells']}（表 {cv['lut_entries']} 节点）",
        failures,
    )
    _check(
        "D3 三类样本全覆盖",
        all(combo.special_checks[k] > 0 for k in ("normal_count", "boundary_count", "period_count")),
        f"normal={combo.special_checks['normal_count']}, "
        f"boundary={combo.special_checks['boundary_count']}, "
        f"period={combo.special_checks['period_count']}",
        failures,
    )

    ledger = ErrorLedger(args.output_dir)
    if ledger.ledger_path.exists():
        runs = ledger.list_runs()
        edge_lines = ledger.edge_ledger_path.read_text("utf-8").splitlines() if ledger.edge_ledger_path.exists() else []
        _check(
            "E1 误差账本可解析且有运行记录",
            len(runs) >= 1 and len(edge_lines) >= graph.n_edges,
            f"ledger.jsonl {len(runs)} 条运行；edge_ledger.jsonl {len(edge_lines)} 条逐边记录",
            failures,
        )
        probe = ledger.query_edge(graph.edge_ids[0])
        _check(
            "E2 按边编号回查",
            len(probe) >= 1 and all("block_id" in r and "abs_err" in r for r in probe),
            f"边 {graph.edge_ids[0]} 回查到 {len(probe)} 条配置-误差记录",
            failures,
        )
    else:
        print(f"[SKIP] E 账本核对: {ledger.ledger_path} 不存在（先运行 run/benchmark）")

    print("=" * 72)
    if failures:
        print(f"验收未通过：{len(failures)} 项 -> {failures}")
        return 1
    print("全部验收项通过。")
    print(json.dumps({
        "bits": args.bits, "chunk_size": args.chunk_size, "cap": args.cap,
        "max_abs_err": max_err, "period_residual_max": period_res,
        "blocks": combo.n_blocks, "op_steps": combo.op_steps,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

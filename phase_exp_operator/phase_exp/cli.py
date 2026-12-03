"""命令行入口：generate / validate / run / benchmark / query-edge / ledger-list。"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .constants import (
    DEFAULT_CHUNK_SIZES,
    DEFAULT_CW_TERMS,
    DEFAULT_ERROR_CAP,
    DEFAULT_SEED,
    DEFAULT_TABLE_BITS,
    POLY_DEGREE,
)
from .generator import generate_dataset
from .io_csv import load_dataset
from .ledger import ErrorLedger
from .pipeline import edge_ledger_records, recommend_config, run_grid
from .reference import reference_complex_exp
from .validation import validate_dataset, write_normalized_sequence
from . import reporting


def _parse_int_list(raw: str) -> list[int]:
    values = [part.strip() for part in raw.split(",") if part.strip()]
    return [int(value) for value in values]


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _load_validated(data_dir: str):
    dataset = load_dataset(data_dir)
    graph = validate_dataset(dataset)
    return dataset, graph


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(
        args.data_dir,
        seed=args.seed,
        n_normal=args.n_normal,
        n_boundary=args.n_boundary,
        n_period=args.n_period,
        n_nodes=args.n_nodes,
    )
    print(f"[generate] 已在 {Path(args.data_dir).resolve()} 生成固定种子样本 "
          f"(seed={args.seed})")
    print(f"[generate] 节点 {manifest['counts']['nodes']}，边 {manifest['counts']['edges']}："
          f"normal={manifest['counts']['normal']}, boundary={manifest['counts']['boundary']}, "
          f"period={manifest['counts']['period']}")
    print("[generate] 文件: nodes.txt / edges.csv / phases.csv / sample_manifest.json")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    dataset, graph = _load_validated(args.data_dir)
    print(f"[validate] 读取 {len(dataset.node_ids)} 个节点、{len(dataset.edges)} 条边、"
          f"{len(dataset.phases)} 条相位")
    if graph.issues:
        print(f"[validate] 发现 {len(graph.issues)} 个校验问题：")
        for issue in graph.issues[:50]:
            print(f"  - {issue.edge_id} {issue.field_name}={issue.value!r}: {issue.reason}")
        if len(graph.issues) > 50:
            print(f"  … 其余 {len(graph.issues) - 50} 条见日志/重新运行 run")
        print(f"[validate] 通过校验并进入规范化序列的边: {graph.n_edges}")
        return 1
    print(f"[validate] 全部通过：{graph.n_edges} 条边端点合法、相位有限、权重非负。")
    return 0


def _print_validation(graph) -> None:
    if graph.issues:
        print(f"[run] 校验问题 {len(graph.issues)} 条，仅处理通过校验的 {graph.n_edges} 条边：")
        for issue in graph.issues[:20]:
            print(f"  - {issue.edge_id} {issue.field_name}: {issue.reason}")
    else:
        print(f"[run] 校验通过：{graph.n_edges} 条边（端点∈节点集、相位有限、权重≥0）。")


def cmd_run(args: argparse.Namespace) -> int:
    dataset, graph = _load_validated(args.data_dir)
    _print_validation(graph)
    if graph.n_edges == 0:
        print("[run] 没有可计算的有效边，终止。")
        return 2

    run_id = args.run_id or f"run_{_timestamp()}_b{args.bits}_c{args.chunk_size}"
    run_dir = reporting.ensure_dir(Path(args.output_dir) / "runs" / run_id)
    ledger = ErrorLedger(args.output_dir)

    write_normalized_sequence(graph, run_dir / "normalized_phases.csv")

    # 单配置评估（run_grid 太重；这里直接复用 evaluate_combo）
    from .pipeline import evaluate_combo
    from .reduction import cody_waite_reduce

    reduction = cody_waite_reduce(graph.phases, cw_terms=args.cw_terms)
    reporting.write_reduction_csv(run_dir / "reduction.csv", graph, reduction)
    ref_re, ref_im = reference_complex_exp(graph.phases)

    combo = evaluate_combo(
        graph,
        reduction,
        ref_re,
        ref_im,
        table_bits=args.bits,
        chunk_size=args.chunk_size,
        error_cap=args.cap,
        poly_degree=POLY_DEGREE,
        timing_repeats=3,
    )

    reporting.write_blocks_csv(run_dir / "blocks.csv", combo)
    reporting.write_edge_blocks_csv(run_dir / "edge_blocks.csv", combo)
    reporting.write_edge_errors_csv(
        run_dir / "edge_errors.csv", graph, combo, ref_re, ref_im, rich=True
    )
    reporting.write_block_metrics_csv(run_dir / "block_metrics.csv", combo.block_rows)

    summary = {
        "run_id": run_id,
        "kind": "single",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "seed": dataset.manifest.get("seed"),
        "config": {
            "table_bits": combo.table_bits,
            "chunk_size": combo.chunk_size,
            "poly_degree": POLY_DEGREE,
            "cw_term_count": combo.cw_term_count,
            "error_cap": combo.error_cap,
        },
        "n_edges": graph.n_edges,
        "n_blocks": combo.n_blocks,
        "op_steps": combo.op_steps,
        "operator_s": combo.operator_s,
        "throughput_eps": combo.throughput_eps,
        "abs_error_distribution": combo.abs_distribution,
        "rel_error_distribution": combo.rel_distribution,
        "cap_trigger_count": combo.cap_trigger_count,
        "cap_trigger_edges": combo.trigger_edges,
        "coverage": combo.coverage,
        "special_checks": combo.special_checks,
        "artifacts": {
            "run_dir": str(run_dir),
            "normalized_phases": str(run_dir / "normalized_phases.csv"),
            "reduction": str(run_dir / "reduction.csv"),
            "blocks": str(run_dir / "blocks.csv"),
            "edge_blocks": str(run_dir / "edge_blocks.csv"),
            "edge_errors": str(run_dir / "edge_errors.csv"),
            "block_metrics": str(run_dir / "block_metrics.csv"),
        },
    }
    reporting.write_json(run_dir / "error_summary.json", summary)
    reporting.write_run_report_md(
        run_dir / "report.md",
        run_id=run_id,
        dataset_manifest=dataset.manifest,
        graph=graph,
        combo=combo,
        ledger_path=str(ledger.ledger_path),
    )

    ledger.append_run_record(summary)
    n_edge_records = ledger.append_edge_records(
        edge_ledger_records(run_id, "single", combo, graph)
    )

    d = combo.abs_distribution
    print(f"[run] run_id={run_id}")
    print(f"[run] 配置 bits={args.bits} chunk={args.chunk_size} cw_terms={args.cw_terms} "
          f"cap={args.cap:.0e}")
    print(f"[run] 误差 max={d['max']:.3e} mean={d['mean']:.3e} p99={d['p99']:.3e} "
          f"p999={d['p999']:.3e}")
    print(f"[run] op_steps={combo.op_steps} 吞吐={combo.throughput_eps:.0f} edges/s "
          f"块数={combo.n_blocks} 触发上限边={combo.cap_trigger_count}")
    print(f"[run] 整周期残差max={combo.special_checks['period_max_abs_residual']:.3e} "
          f"q=4k一致={combo.special_checks['period_q_matches_4k']}；"
          f"边界象限一致={combo.special_checks['boundary_quadrant_matches_m_mod_4']}")
    print(f"[run] 产物目录: {run_dir}")
    print(f"[run] 账本: {ledger.ledger_path}（逐边索引 {n_edge_records} 条 -> {ledger.edge_ledger_path}）")
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    dataset, graph = _load_validated(args.data_dir)
    _print_validation(graph)
    if graph.n_edges == 0:
        print("[benchmark] 没有可计算的有效边，终止。")
        return 2

    bits_list = _parse_int_list(args.bits) if args.bits else list(DEFAULT_TABLE_BITS)
    chunk_list = _parse_int_list(args.chunks) if args.chunks else list(DEFAULT_CHUNK_SIZES)

    run_id = f"bench_{_timestamp()}"
    run_dir = reporting.ensure_dir(Path(args.output_dir) / "runs" / run_id)
    combo_root = reporting.ensure_dir(run_dir / "combos")
    ledger = ErrorLedger(args.output_dir)

    print(f"[benchmark] grid bits={bits_list} chunks={chunk_list} cap={args.cap:.0e} "
          f"cw_terms={args.cw_terms}")
    reduction, ref_re, ref_im, combos = run_grid(
        graph,
        cw_terms=args.cw_terms,
        table_bits_list=bits_list,
        chunk_sizes=chunk_list,
        error_cap=args.cap,
    )

    for combo in combos:
        combo_dir = reporting.ensure_dir(combo_root / combo.combo_id)
        reporting.write_block_metrics_csv(combo_dir / "block_metrics.csv", combo.block_rows)
        reporting.write_edge_errors_csv(
            combo_dir / "edge_errors.csv", graph, combo, ref_re, ref_im, rich=True
        )

    reporting.write_grid_csv(run_dir / "grid_results.csv", combos)
    recommendation = recommend_config(combos, args.cap)
    reporting.write_json(run_dir / "recommendation.json", recommendation)
    reporting.write_benchmark_report_md(
        run_dir / "benchmark_report.md",
        run_id=run_id,
        combos=combos,
        recommendation=recommendation,
        dataset_manifest=dataset.manifest,
    )

    combo_summaries = [c.summary_row() for c in combos]
    ledger_record = {
        "run_id": run_id,
        "kind": "benchmark",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "seed": dataset.manifest.get("seed"),
        "config": {
            "table_bits_grid": bits_list,
            "chunk_size_grid": chunk_list,
            "poly_degree": POLY_DEGREE,
            "cw_term_count": args.cw_terms,
            "error_cap": args.cap,
        },
        "n_edges": graph.n_edges,
        "error_distribution": {
            combo.combo_id: combo.abs_distribution for combo in combos
        },
        "combos": combo_summaries,
        "recommendation": recommendation,
        "artifacts": {
            "run_dir": str(run_dir),
            "grid_results": str(run_dir / "grid_results.csv"),
            "recommendation": str(run_dir / "recommendation.json"),
            "report": str(run_dir / "benchmark_report.md"),
            "combo_dirs": str(combo_root),
        },
    }
    ledger.append_run_record(ledger_record)

    edge_records: list[dict] = []
    for combo in combos:
        edge_records.extend(edge_ledger_records(run_id, "benchmark", combo, graph))
    n_edge_records = ledger.append_edge_records(edge_records)

    print("[benchmark] 误差—吞吐对比（按 bits, chunk）:")
    print(f"  {'bits':>4} {'chunk':>6} {'steps':>7} {'tput(eps)':>11} {'max_err':>11} "
          f"{'p99':>11} {'trig':>5}")
    for row in combo_summaries:
        print(f"  {row['table_bits']:>4} {row['chunk_size']:>6} {row['op_steps']:>7} "
              f"{row['throughput_eps']:>11.0f} {row['max_abs_err']:>11.3e} "
              f"{row['p99_abs_err']:>11.3e} {row['cap_trigger_count']:>5}")
    rec = recommendation
    print(f"[benchmark] 推荐: bits={rec['table_bits']} chunk={rec['chunk_size']} "
          f"({rec['recommended_combo_id']}, feasible={rec['feasible_under_cap']})")
    for item in rec["rationale"][:2]:
        print(f"  - {item}")
    print(f"[benchmark] 报告: {run_dir / 'benchmark_report.md'}")
    print(f"[benchmark] 账本: {ledger.ledger_path}；逐边索引写入 {n_edge_records} 条")
    return 0


def cmd_query_edge(args: argparse.Namespace) -> int:
    ledger = ErrorLedger(args.output_dir)
    records = ledger.query_edge(
        args.edge,
        run_id=args.run_id,
        combo_id=args.combo,
        latest_only=args.latest,
    )
    if not records:
        print(f"[query-edge] 账本中未找到边 {args.edge} 的记录。")
        print(f"[query-edge] 检查账本: {ledger.edge_ledger_path}（先运行 run/benchmark）")
        return 1
    print(f"[query-edge] 边 {args.edge} 共 {len(records)} 条配置-误差记录:")
    header = (
        f"{'run_id':<22} {'combo':<10} {'bits':>4} {'chunk':>6} {'block':>6} "
        f"{'abs_err':>12} {'rel_err':>12} {'trigger':>8}"
    )
    print(header)
    for record in records:
        print(
            f"{record['run_id']:<22} {record['combo_id']:<10} {record['table_bits']:>4} "
            f"{record['chunk_size']:>6} {record['block_id']:>6} "
            f"{record['abs_err']:>12.3e} {record['rel_err']:>12.3e} "
            f"{str(record['cap_trigger']):>8}"
        )
    return 0


def cmd_ledger_list(args: argparse.Namespace) -> int:
    ledger = ErrorLedger(args.output_dir)
    runs = ledger.list_runs()
    if not runs:
        print(f"[ledger-list] 账本为空: {ledger.ledger_path}")
        return 0
    print(f"[ledger-list] {len(runs)} 条运行记录:")
    for record in runs:
        cfg = record.get("config", {})
        rec = record.get("recommendation") or {}
        max_err = ""
        if record.get("kind") == "single":
            max_err = f"max_err={record['abs_error_distribution']['max']:.3e}"
        print(f"  {record.get('run_id'):<24} kind={record.get('kind'):<9} "
              f"bits={cfg.get('table_bits', cfg.get('table_bits_grid'))} "
              f"chunk={cfg.get('chunk_size', cfg.get('chunk_size_grid'))} "
              f"cap={cfg.get('error_cap')} {max_err} "
              f"rec={rec.get('recommended_combo_id', '-')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phase-exp",
        description="线索依赖边相位复指数：Cody-Waite 归约 + 查表/多项式分块近似 + 误差账本",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--data-dir", default="data", help="样本数据目录（默认 ./data）")
        p.add_argument("--output-dir", default="output", help="产物与账本目录（默认 ./output）")

    p_gen = sub.add_parser("generate", help="按固定种子生成样本")
    add_common(p_gen)
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--n-normal", type=int, default=1500)
    p_gen.add_argument("--n-boundary", type=int, default=120)
    p_gen.add_argument("--n-period", type=int, default=120)
    p_gen.add_argument("--n-nodes", type=int, default=32)
    p_gen.set_defaults(func=cmd_generate)

    p_val = sub.add_parser("validate", help="读取并校验边表与相位序列")
    add_common(p_val)
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="单配置完整流水线并写账本")
    add_common(p_run)
    p_run.add_argument("--bits", type=int, default=8, help="查表位数（默认 8）")
    p_run.add_argument("--chunk-size", type=int, default=64, help="块大小（默认 64）")
    p_run.add_argument("--cap", type=float, default=DEFAULT_ERROR_CAP, help="误差上限")
    p_run.add_argument("--cw-terms", type=int, default=DEFAULT_CW_TERMS, choices=(1, 2, 3))
    p_run.add_argument("--run-id", default=None, help="自定义运行 ID")
    p_run.set_defaults(func=cmd_run)

    p_bench = sub.add_parser("benchmark", help="查表位数 x 块大小网格对比与推荐")
    add_common(p_bench)
    p_bench.add_argument("--bits", default=",".join(map(str, DEFAULT_TABLE_BITS)))
    p_bench.add_argument("--chunks", default=",".join(map(str, DEFAULT_CHUNK_SIZES)))
    p_bench.add_argument("--cap", type=float, default=DEFAULT_ERROR_CAP)
    p_bench.add_argument("--cw-terms", type=int, default=DEFAULT_CW_TERMS, choices=(1, 2, 3))
    p_bench.set_defaults(func=cmd_benchmark)

    p_q = sub.add_parser("query-edge", help="按边编号回查块配置与误差")
    add_common(p_q)
    p_q.add_argument("--edge", required=True, help="边编号，如 E000007")
    p_q.add_argument("--run-id", default=None)
    p_q.add_argument("--combo", default=None, help="组合 ID，如 b8_c64")
    p_q.add_argument("--latest", action="store_true", help="仅显示最近一次 run 的记录")
    p_q.set_defaults(func=cmd_query_edge)

    p_list = sub.add_parser("ledger-list", help="列出账本中的运行记录")
    add_common(p_list)
    p_list.set_defaults(func=cmd_ledger_list)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())

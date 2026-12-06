"""命令行入口：generate / run / accept / query / all。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .acceptance import run_acceptance
from .config import PROPERTIES, PROPERTY_CN, load_config, resolve_path
from .generator import write_dataset
from .pipeline import run_pipeline
from .storage import query_sample


def _add_config_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=None, help="种子配置 JSON 路径（默认 configs/seed_config.json）")


def cmd_generate(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    ledger_dir = Path(args.ledger_dir) if args.ledger_dir else resolve_path(cfg, root, "ledger_dir")
    truth_dir = Path(args.truth_dir) if args.truth_dir else resolve_path(cfg, root, "truth_dir")
    world = write_dataset(cfg, root, ledger_dir=ledger_dir, truth_dir=truth_dir)
    print(f"[generate] seed={world.seed} 生成 {len(world.points)} 个采样点、"
          f"{len(world.adjacency_rows)} 条邻接登记")
    print(f"[generate] 台账目录: {ledger_dir}")
    print(f"[generate] 真值目录: {truth_dir}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    bundle = run_pipeline(
        cfg, root,
        output_dir=args.output or None,
        db_path=args.db or None,
        ledger_dir=args.ledger_dir or None,
    )
    summary = bundle["summary"]
    print("[run] 管线完成。关键结果：")
    print(f"  有效样本 {summary['loading']['valid_samples']} / 登记 "
          f"{summary['loading']['registered_ids']}；装载错误 "
          f"{summary['loading']['errors']} 条，警告 {summary['loading']['warnings']} 条")
    print(f"  图边 {summary['graph']['n_edges']} 条，连通分量 {summary['graph']['n_components']} "
          f"个（规模 {summary['graph']['component_sizes']}），权重尺度 "
          f"{summary['graph']['weight_scale_m']} m")
    print(f"  选定簇数 k={summary['clustering']['k_chosen']}（肘部 k={summary['clustering']['elbow_k']}），"
          f"簇规模 {summary['clustering']['label_counts']}")
    print(f"  空间聚类保持连续土链: {summary['clustering']['chain_preserved_by_spatial']}；"
          f"传统聚类链上断裂边 {summary['clustering']['n_traditional_chain_crossings']} 条")
    print(f"  选中特征: {', '.join(summary['feature_selection']['selected_features'])}")
    print(f"  GP 方差尖峰记录 {summary['gpr']['n_variance_spike_records']} 条；"
          f"异常点 {summary['anomalies']['anomaly_samples']}")
    print(f"  优先补采区域 {len(summary['anomalies']['priority_regions'])} 个")
    print(f"  结果目录: {bundle['paths']['output_dir']}")
    print(f"  SQLite: {bundle['paths']['database']}")
    return 0


def cmd_accept(args: argparse.Namespace) -> int:
    report = run_acceptance(args.config, out_dir=args.output or None)
    return 0 if report["all_passed"] else 1


def _format_query(result: dict) -> str:
    sid = result["sample_id"]
    lines = [f"采样点回查: {sid}", "=" * 64]
    if not result.get("found"):
        lines.append("该编号不在有效样本表中。装载问题：")
        for issue in result.get("load_issues", []):
            lines.append(f"  - [{issue.get('severity')}] {issue.get('table_name')}."
                         f"{issue.get('field_path')} {issue.get('code')}: {issue.get('message')}")
        return "\n".join(lines)
    sample = result["valid_sample"]
    lines.append(f"坐标: ({sample['x_m']}, {sample['y_m']}) m")
    lines.append(f"层位描述: {sample['horizon_description']}")
    lines.append("")
    cluster = result.get("cluster")
    if cluster:
        basis = cluster.get("assignment_basis", {})
        lines.append(f"簇归属依据: 簇 {cluster['cluster_label']}（{cluster['cluster_name']}），"
                     f"k={cluster['k_chosen']}，图分量 {basis.get('graph_component_id')}")
        distances = basis.get("distances_to_embedding_centroids", {})
        if distances:
            lines.append("  到各簇嵌入中心距离: " +
                         ", ".join(f"簇{k}={v}" for k, v in sorted(distances.items(),
                                                                    key=lambda item: float(item[1]))))
        lines.append(f"  传统性质聚类标签: {cluster['traditional_label']}")
    lines.append("")
    lines.append("各性质 GP 预测（LOO 复合核，95% CI）:")
    lines.append(f"  {'性质':<28}{'实测':>10}{'均值':>10}{'方差':>12}{'CI 下限':>11}{'CI 上限':>11}")
    for pred in result.get("gp_predictions", []):
        lines.append(
            f"  {PROPERTY_CN.get(pred['property'], pred['property']):<26}"
            f"{pred['observed']:>10.3f}{pred['pred_mean']:>10.3f}{pred['pred_var']:>12.3f}"
            f"{pred['ci_low_95']:>11.3f}{pred['ci_high_95']:>11.3f}")
    spikes = result.get("variance_spikes", [])
    if spikes:
        lines.append("")
        lines.append("方差异常诊断（含核参数与邻域样本量）:")
        for spike in spikes:
            lines.append(f"  - {spike['property']}: var={spike['pred_var']:.4f}, "
                         f"var/median={spike['var_ratio_to_median']}, "
                         f"图邻域样本量={spike['neighborhood_size']}")
            lines.append(f"    kernel_params={spike['kernel_params_json']}")
    anomalies = result.get("anomalies", [])
    if anomalies:
        lines.append("")
        lines.append("异常清单:")
        for anomaly in anomalies:
            lines.append(f"  - [{anomaly['anomaly_type']}] 严重度={anomaly['severity']}, "
                         f"涉及性质={anomaly['flagged_properties']}, "
                         f"建议补采半径={anomaly['suggested_radius_m']} m")
    edges = result.get("graph_edges", [])
    if edges:
        lines.append("")
        lines.append("登记邻接边:")
        for edge in edges:
            other = edge["sample_id_b"] if edge["sample_id_a"] == sid else edge["sample_id_a"]
            lines.append(f"  - {edge['edge_id']}: {other}，距离 {edge['distance_m']} m，"
                         f"权重 {edge['weight']}（{edge['source']}）")
    issues = result.get("load_issues", [])
    if issues:
        lines.append("")
        lines.append("装载问题:")
        for issue in issues:
            lines.append(f"  - [{issue['severity']}] {issue['table_name']}."
                         f"{issue['field_path']}: {issue['message']}")
    return "\n".join(lines)


def cmd_query(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    db_path = Path(args.db) if args.db else resolve_path(cfg, root, "database")
    result = query_sample(db_path, args.sample_id)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(_format_query(result))
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    rc_generate = cmd_generate(argparse.Namespace(
        config=args.config, ledger_dir=None, truth_dir=None))
    if rc_generate != 0:
        return rc_generate
    rc_run = cmd_run(argparse.Namespace(config=args.config, output=None, db=None,
                                        ledger_dir=None))
    if rc_run != 0:
        return rc_run
    return cmd_accept(argparse.Namespace(config=args.config, output=None))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_pipeline.py",
        description="连片农田土壤台账：空间邻接图、谱聚类、特征筛选、GP 不确定性预测与补采优先级")
    sub = parser.add_subparsers(dest="command")

    p_generate = sub.add_parser("generate", help="用固定种子生成台账样本与真值")
    _add_config_arg(p_generate)
    p_generate.add_argument("--ledger-dir", default=None)
    p_generate.add_argument("--truth-dir", default=None)
    p_generate.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="读取台账运行完整分析并写出结果")
    _add_config_arg(p_run)
    p_run.add_argument("--output", default=None, help="结果目录（默认 output/）")
    p_run.add_argument("--db", default=None, help="SQLite 路径（默认 output/soil_pipeline.sqlite）")
    p_run.add_argument("--ledger-dir", default=None, help="台账目录（默认 data/ledger）")
    p_run.set_defaults(func=cmd_run)

    p_accept = sub.add_parser("accept", help="运行验收检查并写出 acceptance_report.json")
    _add_config_arg(p_accept)
    p_accept.add_argument("--output", default=None)
    p_accept.set_defaults(func=cmd_accept)

    p_query = sub.add_parser("query", help="按采样点编号回查簇依据与预测明细")
    _add_config_arg(p_query)
    p_query.add_argument("sample_id")
    p_query.add_argument("--db", default=None)
    p_query.add_argument("--json", action="store_true")
    p_query.set_defaults(func=cmd_query)

    p_all = sub.add_parser("all", help="生成台账 + 运行管线 + 验收（默认命令）")
    _add_config_arg(p_all)
    p_all.set_defaults(func=cmd_all)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if not argv_list or argv_list[0] not in {"generate", "run", "accept", "query", "all", "-h", "--help"}:
        argv_list = ["all"] + argv_list
    args = parser.parse_args(argv_list)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return int(args.func(args))

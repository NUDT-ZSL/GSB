"""命令行入口：generate / estimate / audit / all。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .audit import main as audit_main
from .config import PipelineConfig
from .generator import main as generate_main
from .pipeline import run_pipeline


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="waterstat",
        description="水表读数列间相关分析、多列统计、联合选择率估算与重建对账流水线",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="运行确定性样本生成器，生成 SQLite 与查询清单")
    p_gen.add_argument("--seed", type=int, default=None)
    p_gen.add_argument("--n-rows", type=int, default=None)
    p_gen.add_argument("--n-households", type=int, default=None)
    p_gen.add_argument("--skew", type=float, default=None)
    p_gen.add_argument("--n-queries", type=int, default=None)
    p_gen.add_argument("--root", type=Path, default=None)

    p_est = sub.add_parser(
        "estimate",
        help="主估算与对账命令：相关分析->统计v1->估算对账->选择性重建->重估->快照",
    )
    p_est.add_argument("--root", type=Path, default=None)
    p_est.add_argument("--threshold", type=float, default=None)
    p_est.add_argument("--no-regenerate", action="store_true", help="复用已有数据库")

    p_audit = sub.add_parser("audit", help="独立联合选择率核算并与主路径逐查询比对")
    p_audit.add_argument("--root", type=Path, default=None)
    p_audit.add_argument("--tol", type=float, default=None)

    p_all = sub.add_parser("all", help="依次运行 generate 与 estimate（含独立核算）")
    p_all.add_argument("--root", type=Path, default=None)
    p_all.add_argument("--threshold", type=float, default=None)
    return parser


def _config_from_args(args: argparse.Namespace) -> PipelineConfig:
    root = getattr(args, "root", None) or PipelineConfig.root
    config = PipelineConfig(root=Path(root))
    if getattr(args, "threshold", None) is not None:
        config.dev_threshold = float(args.threshold)
    return config


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        overrides = {}
        for key in ("seed", "n_rows", "n_households", "skew", "n_queries"):
            value = getattr(args, key, None)
            if value is not None:
                overrides[key] = value
        gen_args = ["--root", str(args.root or PipelineConfig.root)]
        for key, value in overrides.items():
            gen_args.append(f"--{key.replace('_', '-')}")
            gen_args.append(str(value))
        return generate_main(gen_args)

    if args.command == "audit":
        audit_args = ["--root", str(args.root or PipelineConfig.root)]
        if getattr(args, "tol", None) is not None:
            audit_args.extend(["--tol", str(args.tol)])
        return audit_main(audit_args)

    config = _config_from_args(args)
    if args.command == "estimate":
        summary = run_pipeline(config, regenerate=not args.no_regenerate)
    elif args.command == "all":
        summary = run_pipeline(config, regenerate=True)
    else:  # pragma: no cover
        parser.error(f"未知命令: {args.command}")
        return 2

    print("\n================ 流水线摘要 ================")
    print(f"强相关列对: {[p['pair_id'] for p in summary['correlation']['strong_pairs']]}")
    print(f"v1 超限查询: {summary['over_threshold_v1']}")
    print(
        f"平均端到端相对偏差: "
        f"{summary['reconciliation_v1_summary']['mean_relative_deviation']:.4f} "
        f"-> {summary['reconciliation_final_summary']['mean_relative_deviation']:.4f}；"
        f"列对最大偏差: "
        f"{summary['pair_convergence']['max_pair_deviation_v1']:.4f} "
        f"-> {summary['pair_convergence']['max_pair_deviation_v2']:.6f}"
    )
    conv = summary["convergence"]
    print(
        f"首个超限转未超限: {conv['first_recovered_query_id']}；"
        f"恢复 {conv['recovered_count']}；仍超限 {conv['still_over_count']} "
        f"{conv['still_over_threshold_ids']}"
    )
    print(
        f"独立核算一致: {summary['audit']['matched_count']}/{summary['audit']['n_queries']}，"
        f"不一致 {summary['audit']['mismatch_count']}"
    )
    changes = summary["snapshot_version_changes"]
    print(
        "快照版本变化: "
        + (", ".join(f"{c['pair_id']} v{c['from_version']}->v{c['to_version']}" for c in changes) or "无")
    )
    print(f"快照: {summary['snapshot']['snapshot_path']}")
    if not summary["audit"]["all_match"]:
        print("存在独立核算不一致项，请查看 output/audit_report.json", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

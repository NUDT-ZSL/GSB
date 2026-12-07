"""Command line entry point for the buoy correlation operator.

Examples (run from the repository root)::

    python -m buoy_corr generate-data
    python -m buoy_corr run --config configs/buoy_config.json
    python -m buoy_corr sensitivity
    python -m buoy_corr acceptance
"""
from __future__ import annotations

import argparse
import runpy
import sys
from pathlib import Path
from typing import Sequence

from .codes import Code, Reporter
from .config import ConfigError, PipelineConfig
from .data_generator import SEED, generate_dataset
from .pipeline import run_pipeline
from .sensitivity import run_sensitivity

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "configs" / "buoy_config.json"


def _common_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="流水线配置 JSON 路径（默认 configs/buoy_config.json）",
    )
    parser.add_argument("--root", default=str(REPO_ROOT), help="仓库根目录（默认包所在仓库）")
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="python -m buoy_corr",
        description="浮标多传感器滑动窗口分块相关分析离线算子（NumPy）",
        parents=[common],
    )
    subparsers = parser.add_subparsers(dest="command")

    gen = subparsers.add_parser("generate-data", parents=[common], help="用固定种子生成样本读数 CSV 与来源清单")
    gen.add_argument("--out", default=None, help="输出目录（默认取配置 data_csv 的父目录）")
    gen.add_argument("--seed", type=int, default=None, help="随机种子（默认配置 seed=20261208）")

    run = subparsers.add_parser("run", parents=[common], help="运行完整批量分析链路并持久化产物")
    run.add_argument("--output", default=None, help="覆盖配置 output_dir")
    run.add_argument("--workers", type=int, default=None, help="覆盖 parallel_workers（默认 1，保证逐项可复现）")

    sens = subparsers.add_parser("sensitivity", parents=[common], help="正则化强度敏感性分析")
    sens.add_argument("--output", default=None, help="覆盖配置 output_dir")

    subparsers.add_parser("acceptance", parents=[common], help="运行 tests/acceptance.py 验收脚本")
    return parser


def _load_config(args: argparse.Namespace, reporter: Reporter) -> PipelineConfig:
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = Path(args.root) / config_path
    config = PipelineConfig.load(config_path)
    reporter.info(Code.E_CONFIG_LOADED, "配置文件加载成功", config_path=str(config_path), seed=config.seed)
    return config


def _cmd_generate_data(args: argparse.Namespace) -> int:
    reporter = Reporter()
    try:
        config = _load_config(args, reporter)
        seed = args.seed if args.seed is not None else config.seed
        if args.out:
            out_dir = Path(args.out)
        else:
            data_csv = config.resolve_path(config.data_csv, Path(args.root))
            out_dir = data_csv.parent
        manifest = generate_dataset(out_dir, seed=seed)
        reporter.info(
            Code.E_DATA_GENERATED,
            "固定种子浮标读数数据已生成",
            out_dir=str(out_dir),
            csv=str(out_dir / "buoy_readings.csv"),
            rows=manifest["row_count"],
            buoys=[b["buoy_id"] for b in manifest["buoys"]],
        )
        reporter.info(Code.E_DATA_SEED_FIXED, "种子固定，重复生成逐项一致", seed=seed)
        print(f"[generate-data] 写入 {out_dir / 'buoy_readings.csv'}（{manifest['row_count']} 行，seed={seed}）")
        return 0
    except (ConfigError, OSError) as exc:
        reporter.error(Code.E_RUN_FAILED, f"数据生成失败: {exc}")
        return 2


def _cmd_run(args: argparse.Namespace) -> int:
    reporter = Reporter()
    try:
        config = _load_config(args, reporter)
        if args.workers is not None:
            config.parallel_workers = max(1, args.workers)
        run = run_pipeline(config, root=args.root, reporter=reporter, output_dir=args.output)
        comparison = run.comparison
        print("\n===== 浮标多传感器窗口相关分析完成 =====")
        print(f"输出目录: {run.output_dir}")
        print(
            f"窗口总数 {len(run.specs)} | 入算 {len(run.outcomes)} | "
            f"校验拒绝 {sum(1 for s in run.specs if s.rejected)}"
        )
        flagged = [item for item in run.conditioning if item["ill_conditioned"]]
        print(f"病态标记窗口 {len(flagged)}: " + ", ".join(
            f"{item['window_id']}(log10κ={item['illness_score_log10']}, {item['path_symbol']})"
            for item in flagged
        ))
        print(
            f"参考比对: 相关系数最大绝对误差 "
            f"{comparison['global_max_corr_abs_error']:.3e} "
            f"(容差 {config.corr_element_tol:g})；超差窗口 {len(comparison['windows_with_violations'])} 个"
        )
        print("误差排序前 5 的窗口:")
        for rank, item in enumerate(comparison["window_ranking_by_correlation_error"][:5], 1):
            print(
                f"  {rank}. {item['window_id']} ({item['buoy_id']}) "
                f"max_err={item['correlation_max_abs_error']:.3e} "
                f"violations={item['correlation_violation_count']} path={item['path_symbol']}"
            )
        return 0
    except (ConfigError, FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        reporter.error(Code.E_RUN_FAILED, f"流水线运行失败: {type(exc).__name__}: {exc}")
        return 2


def _cmd_sensitivity(args: argparse.Namespace) -> int:
    reporter = Reporter()
    try:
        config = _load_config(args, reporter)
        report = run_sensitivity(config, root=args.root, reporter=reporter, output_dir=args.output)
        out_dir = Path(args.output) if args.output else config.resolve_path(config.output_dir, Path(args.root))
        print(f"[sensitivity] 报告已写入 {Path(out_dir) / 'sensitivity_report.md'}")
        lin_default = next(
            row for row in report["linear_window"]["grid_rows"]
            if abs(row["relative_strength"] - config.regularization_relative_strength) < 1e-18
        )
        print(
            f"[sensitivity] 线性窗口成对相关 "
            f"{report['linear_window']['unregularized_pair_correlation']:.10f}；"
            f"默认 λ 下最大偏移 {lin_default['max_offdiag_correlation_shift']:.3e}"
        )
        return 0
    except (ConfigError, FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        reporter.error(Code.E_RUN_FAILED, f"敏感性分析失败: {exc}")
        return 2


def _cmd_acceptance(args: argparse.Namespace) -> int:
    script = REPO_ROOT / "tests" / "acceptance.py"
    if not script.is_file():
        print(f"验收脚本不存在: {script}", file=sys.stderr)
        return 2
    sys.argv = [str(script), "--config", args.config, "--root", args.root]
    runpy.run_path(str(script), run_name="__main__")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "run"
        args.output = None
        args.workers = None
    if args.command == "generate-data":
        return _cmd_generate_data(args)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "sensitivity":
        return _cmd_sensitivity(args)
    if args.command == "acceptance":
        return _cmd_acceptance(args)
    parser.error(f"未知子命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

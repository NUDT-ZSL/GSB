"""Command-line entry point for the paper-fold studio."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .acceptance import run_acceptance
from .generator import generate_all
from .io_utils import dump_json, load_json
from .pipeline import run_scenario, run_tune_compare
from .schema import ValidationRejected, validate_dataset
from .topology import TopologyError, build_topology


DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "config.json"


def load_config(path: str | Path | None) -> tuple[dict[str, Any], Path]:
    config_path = Path(path) if path else DEFAULT_CONFIG
    config_path = config_path.resolve()
    cfg = load_json(config_path)
    project_root = config_path.parent.parent
    return cfg, project_root


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_generate(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    result = generate_all(cfg, root)
    print(f"generated samples under {root / cfg['paths']['data_dir']}")
    print(f"manifest: {root / cfg['paths']['data_dir'] / 'generation_manifest.json'}")
    print(f"files: {len(result['manifest']['files'])}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    dataset = load_json(args.input)
    report = validate_dataset(dataset)
    _print_json(report.to_dict())
    if not report.ok:
        print(f"VALIDATION FAILED: {report.error_count} error(s)", file=sys.stderr)
        return 2
    print("VALIDATION OK", file=sys.stderr)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    dataset = load_json(args.input)
    out_dir = Path(args.out) if args.out else root / cfg["paths"]["output_dir"] / Path(args.input).stem
    reference = args.reference
    try:
        report = run_scenario(dataset, cfg, out_dir, reference_mask_path=reference)
    except ValidationRejected as error:
        dump_json(Path(out_dir) / "validation_errors.json", error.report.to_dict())
        _print_json(error.report.to_dict())
        print("REFUSED: dataset validation failed", file=sys.stderr)
        return 2
    except TopologyError as error:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dump_json(Path(out_dir) / "topology_conflict.json", error.to_dict())
        _print_json(error.to_dict())
        print("REFUSED: topology/chain conflict", file=sys.stderr)
        return 3
    _print_json(report)
    print(f"run outputs written to {Path(out_dir).resolve()}")
    return 0


def cmd_tune(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    comparison = run_tune_compare(
        cfg,
        root,
        reachable_path=args.reachable,
        override_path=args.override,
        base_solution_path=args.base_solution,
        out_dir=args.out,
    )
    _print_json(
        {
            "all_angles_consistent": comparison["all_angles_consistent"],
            "first_inconsistent_fold": comparison["first_inconsistent_fold"],
            "shadow_pixels_identical": comparison["shadow_pixel_comparison"]["pixels_identical"],
            "different_pixel_count": comparison["shadow_pixel_comparison"]["different_pixel_count"],
            "all_consistent": comparison["all_consistent"],
            "report": str(Path(args.out or root / cfg["paths"]["output_dir"] / "tune") / "tune_compare.json"),
        }
    )
    return 0 if comparison["all_consistent"] else 4


def cmd_check(args: argparse.Namespace) -> int:
    cfg, root = load_config(args.config)
    report = run_acceptance(cfg, root)
    return 0 if report["all_passed"] else 1


def cmd_topology(args: argparse.Namespace) -> int:
    dataset = load_json(args.input)
    report = validate_dataset(dataset)
    if not report.ok:
        _print_json(report.to_dict())
        return 2
    topology = build_topology(dataset)
    _print_json(topology.report())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paperfold",
        description="纸艺教学工作室：展开图校验、CCD 折叠求解、干涉/越界清单与灯幕影子轮廓复核",
    )
    parser.add_argument("--config", help="config/config.json 路径（默认使用项目内置配置）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="按固定整数种子生成全部样本与参考投影像素")

    validate = sub.add_parser("validate", help="只做需求1校验，输出带编号错误清单")
    validate.add_argument("--input", required=True)

    topology = sub.add_parser("topology", help="构建邻接图与关节链并输出祖先集合")
    topology.add_argument("--input", required=True)

    run = sub.add_parser("run", help="对单个样本执行完整求解与预览流程")
    run.add_argument("--input", required=True)
    run.add_argument("--out", help="输出目录（默认 output/<样本名>）")
    run.add_argument("--reference", help="可选参考掩码 PGM，用于像素比对")

    tune = sub.add_parser("tune", help="微调目标后局部重解 vs 全量重解对照")
    tune.add_argument("--reachable")
    tune.add_argument("--override")
    tune.add_argument("--base-solution")
    tune.add_argument("--out")

    sub.add_parser("check", help="生成样本并运行全部验收检查（退出码 0=全部通过）")
    sub.add_parser("all", help="等同 check：生成 + 全流程 + 验收")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["check"]
    args = parser.parse_args(argv)
    if args.command in {"check", "all"}:
        return cmd_check(args)
    if args.command == "generate":
        return cmd_generate(args)
    if args.command == "validate":
        return cmd_validate(args)
    if args.command == "topology":
        return cmd_topology(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "tune":
        return cmd_tune(args)
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

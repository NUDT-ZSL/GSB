from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import KernelConfig, ROOT
from .pipeline import generate_samples_only, run_all


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="packaging-studio",
        description="固定种子包装刀模：接缝 DP、折叠映射、对位诊断与增量核验内核",
    )
    parser.add_argument("--config", type=Path, default=None, help="配置 JSON 路径")
    parser.add_argument("--seed", type=int, default=None, help="覆盖固定种子")
    subparsers = parser.add_subparsers(dest="command", required=False)

    subparsers.add_parser("generate", help="只生成三类固定种子样本与基础数组")
    analyze = subparsers.add_parser("analyze", help="生成样本并运行完整内核、写出全部复核产物")
    analyze.add_argument("--no-incremental", action="store_true", help="保留参数兼容；增量核验默认始终运行")
    gui = subparsers.add_parser("gui", help="启动 tkinter 桌面复核视图")
    gui.add_argument("--case", type=str, default=None, help="启动时选择的 case_id")
    check = subparsers.add_parser("check", help="运行内置验收测试（pytest tests）")
    check.add_argument("-q", "--quiet", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    parser = build_parser()
    args = parser.parse_args(argv)
    config = KernelConfig.load(args.config, seed=args.seed)

    if args.command is None:
        result = run_all(config)
        aggregate = result["aggregate"]
        print(f"Seed={aggregate['seed']} output={aggregate['output_dir']}")
        print(f"Overall acceptance: {'PASS' if aggregate['overall_acceptance'] else 'FAIL'}")
        print("Use `python main.py gui` for the desktop review view.")
        return 0 if aggregate["overall_acceptance"] else 1

    if args.command == "generate":
        paths = generate_samples_only(config)
        print("Generated sample bundles:")
        for path in paths:
            print(f"  - {path}")
        return 0

    if args.command == "analyze":
        result = run_all(config)
        aggregate = result["aggregate"]
        print(f"Seed={aggregate['seed']} output={aggregate['output_dir']}")
        for case in aggregate["cases"]:
            print(
                f"[{case['case_id']}] acceptance={case['ground_truth_all_passed']} "
                f"seams={case['seam_all_successful']} mapping={case['mapping_all_within_tolerance']} "
                f"incremental={case['incremental_all_pass']} issues={case['issue_counts']}"
            )
            print(f"  report: {Path(case['directory']) / 'report.md'}")
        print(f"Summary: {config.output_dir / 'summary.md'}")
        return 0 if aggregate["overall_acceptance"] else 1

    if args.command == "gui":
        from .gui import launch_gui

        launch_gui(config, initial_case=getattr(args, "case", None))
        return 0

    if args.command == "check":
        import pytest

        test_root = ROOT / "tests"
        return int(pytest.main(["-q" if args.quiet else "-v", str(test_root)]))

    parser.error(f"Unknown command: {args.command}")
    return 2

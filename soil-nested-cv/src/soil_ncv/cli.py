"""Command line entry point for the nested soil-profile validation project."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate deterministic soil profiles and run nested outer-holdout "
            "validation for feature-subset and cluster-count selection."
        )
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Path to the local JSON configuration file.",
    )
    parser.add_argument(
        "--project-dir",
        default=None,
        help=(
            "Project directory used to resolve relative output paths. "
            "Defaults to the current working directory."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    project_dir = (
        Path(args.project_dir).resolve()
        if args.project_dir
        else Path.cwd()
    )
    result = run_pipeline(config, project_dir)

    adjudicated = result["adjudicated"]
    bias = result["bias"]
    print("嵌套验证完成。输出文件：")
    for name, path in sorted(result["paths"].items()):
        print(f"  - {name}: {path}")
    print("")
    print(
        "最终选择: "
        f"{adjudicated['selected_combo_key']} "
        f"(人工复核={adjudicated['requires_manual_review']})"
    )
    direct = bias["direct_winner"]
    print(
        "直接全量选优: "
        f"{direct['combo_key']}，内部成绩={direct['in_sample_score']:.6f}，"
        f"乐观偏差={direct['optimism']:.6f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

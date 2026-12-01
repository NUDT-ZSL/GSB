"""CLI wiring for preparation, judgment, evaluation and verification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .generator import prepare_samples
from .pipeline import build_result, load_samples, verify_twice, write_artifacts


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "浮标值班日志与同期传感器读数逐句一致性复核；无参数时依次生成样本、"
            "判决、评估并执行两次一致性校验。"
        )
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=("all", "prepare", "judge", "evaluate", "verify"),
        help="all=完整流程（默认），prepare=仅生成样本",
    )
    parser.add_argument("--seed", type=int, default=42, help="样本生成固定种子")
    parser.add_argument(
        "--sample-dir",
        type=Path,
        default=Path("samples"),
        help="样本目录",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts"),
        help="输出目录",
    )
    return parser


def _print_summary(payload: dict[str, object]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    sample_dir: Path = args.sample_dir
    output_dir: Path = args.output_dir
    seed: int = args.seed

    if args.command == "prepare":
        manifest = prepare_samples(sample_dir, seed)
        _print_summary(
            {
                "status": "prepared",
                "seed": seed,
                "sample_dir": str(sample_dir),
                "valid_sentences": manifest["valid_sentences"],
                "invalid_sentences": manifest["invalid_sentences"],
            }
        )
        return 0

    if args.command in {"all", "verify"}:
        prepare_samples(sample_dir, seed)

    logs, readings_doc, annotations = load_samples(sample_dir)

    if args.command in {"all", "verify"}:
        verification = verify_twice(
            logs, readings_doc, annotations, seed, output_dir
        )
        result = json.loads((output_dir / "run_1.json").read_text(encoding="utf-8"))
    elif args.command in {"judge", "evaluate"}:
        result = build_result(logs, readings_doc, annotations, seed)
        write_artifacts(result, output_dir)
        verification = None
    else:
        raise AssertionError(f"未处理命令: {args.command}")

    _print_summary(
        {
            "status": "ok",
            "seed": seed,
            "sample_dir": str(sample_dir),
            "output_dir": str(output_dir),
            "processed_sentences": result["summary"]["processed_sentences"],
            "isolated_errors": result["summary"]["isolated_errors"],
            "verdict_counts": result["summary"]["verdict_counts"],
            "evaluation_accuracy": result["evaluation"]["accuracy"],
            "annotation_mismatches": result["evaluation"]["mismatch_count"],
            "statement_truth_mismatches": result["summary"][
                "statement_truth_mismatches"
            ],
            "identical_reruns": (
                verification["identical"] if verification is not None else None
            ),
        }
    )
    if verification is not None and not verification["identical"]:
        return 1
    return 0

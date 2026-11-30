"""Command-line interface for the local fraud graph analyzer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .pipeline import DEFAULT_PARAMETERS, analyze, prepare_inputs


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "本地车险理赔反欺诈图分析组件：生成固定种子数据、构建案件-参与方异构图、"
            "传播风险、发现团伙并输出可解释 JSON 报告。"
        )
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["run", "prepare"],
        default="run",
        help="run=完整分析（默认）；prepare=只生成固定种子输入数据",
    )
    parser.add_argument(
        "--workdir",
        default=".",
        help="工作目录，输入和 JSON 输出均相对于该目录（默认当前目录）",
    )
    parser.add_argument(
        "--input-dir",
        default="data",
        help="输入 CSV 目录，相对于工作目录（默认 data）",
    )
    parser.add_argument(
        "--output-dir",
        default=".",
        help="JSON 输出目录，相对于工作目录（默认工作目录根）",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=int(DEFAULT_PARAMETERS["seed"]),
        help=f"固定随机种子（默认 {DEFAULT_PARAMETERS['seed']}）",
    )
    parser.add_argument(
        "--force-regenerate",
        action="store_true",
        help="即使输入文件存在也按固定种子重新生成",
    )
    parser.add_argument(
        "--no-generate",
        action="store_true",
        help="输入缺失时不要自动生成，直接报错",
    )
    parser.add_argument(
        "--restart-probability",
        type=float,
        default=float(DEFAULT_PARAMETERS["restart_probability"]),
    )
    parser.add_argument(
        "--damping",
        type=float,
        default=float(DEFAULT_PARAMETERS["propagation_damping"]),
    )
    parser.add_argument(
        "--hop-decay",
        type=float,
        default=float(DEFAULT_PARAMETERS["hop_decay"]),
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=float(DEFAULT_PARAMETERS["convergence_threshold"]),
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=int(DEFAULT_PARAMETERS["max_iterations"]),
    )
    parser.add_argument(
        "--top-k-paths",
        type=int,
        default=int(DEFAULT_PARAMETERS["top_k_paths"]),
    )
    parser.add_argument(
        "--max-path-hops",
        type=int,
        default=int(DEFAULT_PARAMETERS["max_explanation_hops"]),
    )
    parser.add_argument(
        "--community-multiplier",
        type=float,
        default=float(DEFAULT_PARAMETERS["community_mean_score_multiplier"]),
    )
    parser.add_argument(
        "--community-resolution",
        type=float,
        default=float(DEFAULT_PARAMETERS["community_resolution"]),
    )
    parser.add_argument(
        "--no-split-outputs",
        action="store_true",
        help="只写综合报告，不写四个分项 JSON",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    workdir = Path(args.workdir).resolve()
    input_dir = (workdir / args.input_dir).resolve()
    output_dir = (workdir / args.output_dir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        required = [
            input_dir / "cases.csv",
            input_dir / "participants.csv",
            input_dir / "relations.csv",
            input_dir / "fraud_labels.csv",
        ]
        if args.force_regenerate or any(not path.exists() for path in required):
            if args.no_generate:
                missing = [str(path) for path in required if not path.exists()]
                raise FileNotFoundError(f"输入文件缺失且已禁用生成: {', '.join(missing)}")
            manifest = prepare_inputs(input_dir, args.seed)
            print(
                json.dumps(
                    {
                        "event": "synthetic_data_prepared",
                        "input_dir": str(input_dir),
                        "cases": manifest["case_rows"],
                        "participants": manifest["participant_rows"],
                        "relations": manifest["relation_rows"],
                        "labels": manifest["label_rows"],
                        "seed": args.seed,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        if args.command == "prepare":
            return 0

        parameters = {
            "seed": args.seed,
            "restart_probability": args.restart_probability,
            "propagation_damping": args.damping,
            "hop_decay": args.hop_decay,
            "convergence_threshold": args.threshold,
            "max_iterations": args.max_iterations,
            "top_k_paths": args.top_k_paths,
            "max_explanation_hops": args.max_path_hops,
            "community_mean_score_multiplier": args.community_multiplier,
            "community_resolution": args.community_resolution,
        }
        report, exit_code = analyze(
            input_dir,
            output_dir,
            parameters=parameters,
            write_split_outputs=not args.no_split_outputs,
        )
        summary = {
            "event": "analysis_completed",
            "status": report["run"]["status"],
            "exit_code": exit_code,
            "output_dir": str(output_dir),
            "cases": report["case_accounting"]["analyzed_case_count"],
            "errors_skipped": report["errors"]["count"],
            "converged": report["propagation"]["converged"],
            "convergence_rounds": report["propagation"]["convergence_rounds"],
            "gangs": report["gangs"]["accepted_gang_count"],
            "comparison": report["evaluation"]["comparison_table"],
            "fallback_applied": report["evaluation"]["fallback_applied"],
        }
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
        return exit_code
    except FileNotFoundError as exc:
        print(f"fatal: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI must return an integer exit code
        print(f"fatal: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

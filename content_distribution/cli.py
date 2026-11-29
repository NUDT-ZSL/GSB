from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .generator import DEFAULT_SEED, generate_sample
from .models import InputError, load_dataset
from .pipeline import OUTPUT_FILES, run_pipeline


DEFAULT_DATA_DIR = Path("data/sample")
DEFAULT_OUTPUT_DIR = Path("artifacts/run")
DEFAULT_SNAPSHOT_DIR = Path("artifacts/snapshots")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="content-distribution",
        description=(
            "确定性数字出版内容分发协调器：状态机、补偿重试、幂等回执、"
            "增量续算、版本化快照与全量重放核对。"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="生成固定种子输入样本")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)

    run = subparsers.add_parser("run", help="读取输入并生成全部结果文件")
    run.add_argument(
        "--input",
        type=Path,
        default=None,
        help="输入目录或 dataset JSON；省略时使用 --data-dir",
    )
    run.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    run.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    run.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)

    all_cmd = subparsers.add_parser(
        "all",
        help="重新生成固定种子样本并完整运行（无参数时的默认行为）",
    )
    all_cmd.add_argument("--seed", type=int, default=DEFAULT_SEED)
    all_cmd.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    all_cmd.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    all_cmd.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)

    verify = subparsers.add_parser(
        "verify",
        help="核对已有结果文件的验收结论与摘要",
    )
    verify.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser


def _ensure_sample(data_dir: Path, seed: int) -> None:
    if not data_dir.exists():
        generate_sample(data_dir, seed)


def _run(
    *,
    input_path: Path,
    output_dir: Path,
    snapshot_dir: Path,
    source_description: str,
) -> int:
    try:
        dataset = load_dataset(input_path)
    except InputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if not dataset.channels or not dataset.publications:
        print(
            "input error: channels and publications must contain at least one record",
            file=sys.stderr,
        )
        return 2
    result = run_pipeline(
        dataset,
        output_dir=output_dir,
        snapshot_dir=snapshot_dir,
        source_description=source_description,
    )
    _print_summary(result)
    if dataset.errors:
        return 2
    return int(result["exit_code"])


def _print_summary(result: dict) -> None:
    counts = result["counts"]
    print(
        "run complete: "
        f"pairs={counts['coordination_pairs']} "
        f"transitions={counts['transitions']} "
        f"hung={counts['hung_tasks']} "
        f"acceptance={'PASS' if result['acceptance']['overall_passed'] else 'FAIL'}"
    )


def _verify(output_dir: Path) -> int:
    required = [
        "acceptance.json",
        "full_replay_comparison.json",
        "snapshot_recovery_report.json",
        "channel_reconciliation.json",
        "coverage_check.json",
        "run_manifest.json",
    ]
    missing = [name for name in required if not (output_dir / name).exists()]
    if missing:
        print(f"missing result files: {', '.join(missing)}", file=sys.stderr)
        return 2
    documents = {
        name: json.loads((output_dir / name).read_text(encoding="utf-8"))
        for name in required
    }
    acceptance = documents["acceptance.json"]
    checks = {
        "acceptance_overall": bool(acceptance.get("overall_passed")),
        "full_replay_consistent": bool(
            documents["full_replay_comparison.json"].get("consistent")
        ),
        "snapshot_recovery_consistent": bool(
            documents["snapshot_recovery_report.json"].get("consistent")
        ),
        "accounting_valid": bool(
            documents["channel_reconciliation.json"]
            .get("checks", {})
            .get("valid")
        ),
        "published_set_contained": bool(
            documents["coverage_check.json"].get(
                "all_published_contained_in_target"
            )
        ),
    }
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'} {name}")
    if all(checks.values()):
        print(
            f"verified {documents['run_manifest.json'].get('counts', {}).get('coordination_pairs', 0)} "
            "coordination pairs"
        )
        return 0
    return 5


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    if argv and argv[0].startswith("-") and argv[0] not in {"-h", "--help"}:
        argv = (["all"] if "--seed" in argv else ["run"]) + argv
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["all"])
    if args.command == "generate":
        result = generate_sample(args.data_dir, args.seed)
        print(
            f"generated {result['task_count']} tasks, "
            f"{result['response_count']} responses, "
            f"{result['adjustment_count']} adjustments in {args.data_dir}"
        )
        return 0
    if args.command == "run":
        input_path = args.input or args.data_dir
        if args.input is None:
            _ensure_sample(args.data_dir, DEFAULT_SEED)
        return _run(
            input_path=input_path,
            output_dir=args.output_dir,
            snapshot_dir=args.snapshot_dir,
            source_description=Path(input_path).name,
        )
    if args.command == "all":
        generate_sample(args.data_dir, args.seed)
        return _run(
            input_path=args.data_dir,
            output_dir=args.output_dir,
            snapshot_dir=args.snapshot_dir,
            source_description=Path(args.data_dir).name,
        )
    if args.command == "verify":
        return _verify(args.output_dir)
    parser.print_help()
    return 2

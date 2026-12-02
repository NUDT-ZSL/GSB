"""命令行入口：生成样例与执行裁决。"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any, Sequence

from .errors import CanopyReconcileError
from .generator import DEFAULT_SEED, generate_samples
from .kernel import ReconciliationEngine
from .output import write_all_outputs
from .parser import load_baseline, load_log_entries


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="canopy-reconciler",
        description="森林冠层多站点事务日志字段级裁决内核（仅使用 Python 标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    generate_parser = subparsers.add_parser("generate", help="生成确定性样例基线、日志与期望值")
    generate_parser.add_argument("--output-dir", "-o", default=None, help="样例输出目录，默认项目内 samples/")
    generate_parser.add_argument("--seed", "-s", type=int, default=DEFAULT_SEED, help="固定随机种子")

    reconcile_parser = subparsers.add_parser("reconcile", help="从基线快照重放日志并输出裁决结果")
    reconcile_parser.add_argument("--baseline", "-b", required=True, help="基线快照 JSON 文件")
    reconcile_parser.add_argument("--logs", "-l", required=True, help="站点事务日志 JSON/JSONL 文件")
    reconcile_parser.add_argument("--output-dir", "-o", required=True, help="结果输出目录")
    reconcile_parser.add_argument(
        "--order",
        choices=("input", "reverse", "shuffle"),
        default="input",
        help="日志重放顺序；shuffle 使用 --seed 固定打乱",
    )
    reconcile_parser.add_argument("--seed", "-s", type=int, default=DEFAULT_SEED, help="随机打乱种子")
    reconcile_parser.add_argument(
        "--db-name",
        default="canopy_reconciliation.db",
        help="SQLite 数据库文件名（写入输出目录）",
    )
    return parser


def _print_json(payload: dict[str, Any], *, stream: Any | None = None) -> None:
    output_stream = stream if stream is not None else sys.stdout
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str), file=output_stream)


def _run_generate(args: argparse.Namespace) -> int:
    paths = generate_samples(args.output_dir, seed=args.seed)
    _print_json(
        {
            "ok": True,
            "business_code": "OK",
            "command": "generate",
            "seed": args.seed,
            "paths": {name: str(path) for name, path in paths.items()},
        }
    )
    return 0


def _run_reconcile(args: argparse.Namespace) -> int:
    baseline_path = Path(args.baseline)
    logs_path = Path(args.logs)
    output_dir = Path(args.output_dir)

    baseline = load_baseline(baseline_path)
    raw_entries = load_log_entries(logs_path)

    ordered_entries = list(raw_entries)
    shuffle_seed: int | None = None
    if args.order == "reverse":
        ordered_entries.reverse()
    elif args.order == "shuffle":
        shuffle_seed = args.seed
        random.Random(shuffle_seed).shuffle(ordered_entries)

    engine = ReconciliationEngine(baseline)
    result = engine.replay(ordered_entries)
    unique_entries = engine.dedup.entries if engine.dedup is not None else []

    metadata = {
        "command": "reconcile",
        "order": args.order,
        "shuffle_seed": shuffle_seed,
        "baseline_path": str(baseline_path.resolve()),
        "logs_path": str(logs_path.resolve()),
        "baseline_sha256": sha256_file(baseline_path),
        "logs_sha256": sha256_file(logs_path),
        "db_name": args.db_name,
    }
    paths = write_all_outputs(
        output_dir,
        result,
        metadata=metadata,
        entries=unique_entries,
        db_filename=args.db_name,
    )

    summary = {
        "ok": True,
        "business_code": "OK",
        "command": "reconcile",
        "output_dir": str(output_dir.resolve()),
        "files": {name: str(path) for name, path in paths.items()},
        "counts": result["counts"],
        "manual_confirmation_count": len(result["manual_confirmations"]),
        "merged_statuses": {
            record["object_key"]: record["status"] for record in result["merged_records"]
        },
    }
    _print_json(summary)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _run_generate(args)
    if args.command == "reconcile":
        try:
            return _run_reconcile(args)
        except CanopyReconcileError as exc:
            _print_json(exc.to_dict(), stream=sys.stderr)
            return exc.exit_code
        except Exception as exc:  # noqa: BLE001 - CLI 需要保证任何失败都有业务码和非零退出
            error = CanopyReconcileError(
                f"裁决执行失败: {exc}",
                business_code="E_CANOPY_INTERNAL",
                exit_code=1,
                details={"error_type": type(exc).__name__},
            )
            _print_json(error.to_dict(), stream=sys.stderr)
            return error.exit_code
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

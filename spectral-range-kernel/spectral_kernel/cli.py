"""Command-line entry point for generation, range reading, reconciliation and audit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .acceptance import run_acceptance
from .compare import compare_read_report, write_comparison_json
from .errors import SpectralKernelError
from .generator import DEFAULT_SEED, generate_sample_bundle
from .kernel import build_run_report, deterministic_run_id
from .ledger import Ledger
from .repository import load_image_bundle, load_request_file


def _write_json(path: str | Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _add_read_arguments(parser: argparse.ArgumentParser, *, ledger_required: bool = True) -> None:
    parser.add_argument("--image-dir", help="块卷映像目录，包含布局、记录、清单与块文件")
    parser.add_argument("--requests", help="JSONL/JSON 请求文件")
    parser.add_argument("--ledger", help="SQLite 账目数据库路径", required=ledger_required)
    parser.add_argument("--output", help="完整读取结果 JSON 输出路径；省略时写入 stdout")
    parser.add_argument("--run-id", help="固定账目运行 ID；默认由映像与请求内容派生")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spectral-range-kernel",
        description="本地光谱历史波长档案的确定性范围读取内核",
    )
    _add_read_arguments(parser, ledger_required=False)
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="生成固定种子本地样本")
    generate_parser.add_argument("--output", required=True, help="样本输出根目录")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="确定性随机种子")
    generate_parser.add_argument(
        "--corruption-profile",
        choices=("demo", "none"),
        default="demo",
        help="demo 生成副本回退与无副本损坏；none 生成完全健康卷",
    )

    read_parser = subparsers.add_parser("read", help="执行区间读取并写入 SQLite 账目")
    _add_read_arguments(read_parser, ledger_required=True)

    compare_parser = subparsers.add_parser("compare", help="区间结果与同版本全量参考逐键对账")
    _add_read_arguments(compare_parser, ledger_required=False)

    acceptance_parser = subparsers.add_parser("acceptance", help="运行固定样本验收")
    acceptance_parser.add_argument("--image-dir", required=True)
    acceptance_parser.add_argument("--requests", required=True)
    acceptance_parser.add_argument("--ledger")
    acceptance_parser.add_argument("--output", help="验收报告 JSON 路径")
    acceptance_parser.add_argument("--comparison-output", help="对账报告 JSON 路径")

    query_parser = subparsers.add_parser("query-ledger", help="查询 SQLite 账目")
    query_parser.add_argument("--ledger", required=True)
    query_parser.add_argument("--request-id", help="查询指定请求的完整账目行")
    query_parser.add_argument(
        "--table",
        choices=(
            "runs",
            "request_accounts",
            "candidate_accounts",
            "block_accounts",
            "unreadable_intervals",
            "result_items",
            "comparison_runs",
            "comparison_diffs",
        ),
        help="按表查看最近账目行",
    )
    query_parser.add_argument("--limit", type=int, default=20)
    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    report = generate_sample_bundle(
        args.output,
        seed=args.seed,
        corruption_profile=args.corruption_profile,
    )
    _write_json(None, report)
    return 0


def _execute_read(args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    bundle = load_image_bundle(args.image_dir)
    request_file = load_request_file(args.requests)
    run_id = args.run_id or deterministic_run_id(bundle.root, request_file.path)
    report = build_run_report(bundle, request_file, run_id)
    return report, run_id


def _emit_request_errors(report: dict[str, Any]) -> None:
    for request in report["requests"]:
        if request.get("status") != "ERROR":
            continue
        error = request.get("error") or {}
        code = error.get("code", "E_REQUEST_FAILED")
        line = request.get("line_number")
        line_text = f" line={line}" if line is not None else ""
        print(
            f"{code}: request_id={request.get('request_id')}{line_text}: {error.get('message')}",
            file=sys.stderr,
        )


def cmd_read(args: argparse.Namespace) -> int:
    if not args.image_dir or not args.requests or not args.ledger:
        raise SpectralKernelError(
            "read 需要 --image-dir、--requests 和 --ledger", code="E_CLI_ARGUMENTS"
        )
    report, run_id = _execute_read(args)
    _write_json(args.output, report)

    with Ledger(args.ledger) as ledger:
        ledger.write_read_report(report, report["image_dir"], report["requests_path"])

    _emit_request_errors(report)
    summary = report["summary"]
    if args.output:
        print(
            f"READ_OK run_id={run_id} requests={summary['request_count']} "
            f"success={summary['success_count']} errors={summary['error_count']} "
            f"degraded={summary['degraded_count']} results={summary['result_count']} "
            f"unreadable_keys={summary['unreadable_key_count']} output={args.output} "
            f"ledger={args.ledger}",
            file=sys.stderr,
        )
    return 2 if summary["error_count"] > 0 else 0


def cmd_compare(args: argparse.Namespace) -> int:
    if not args.image_dir or not args.requests:
        raise SpectralKernelError(
            "compare 需要 --image-dir 和 --requests", code="E_CLI_ARGUMENTS"
        )
    report, run_id = _execute_read(args)
    comparison = compare_read_report(load_image_bundle(args.image_dir), report)

    if args.ledger:
        with Ledger(args.ledger) as ledger:
            ledger.write_read_report(report, report["image_dir"], report["requests_path"])
            ledger.write_comparison(comparison)

    if args.output:
        write_comparison_json(args.output, comparison)
        totals = comparison["totals"]
        print(
            f"COMPARE_OK run_id={run_id} compared={totals['compared_keys']} "
            f"matched={totals['matched_keys']} differences={totals['difference_count']} "
            f"coverage_observations={totals['coverage_observation_count']} output={args.output}",
            file=sys.stderr,
        )
    else:
        _write_json(None, comparison)
    _emit_request_errors(report)
    return 2 if report["summary"]["error_count"] > 0 else 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    acceptance_report = run_acceptance(
        args.image_dir,
        args.requests,
        ledger_path=args.ledger,
        comparison_output=args.comparison_output,
    )
    if args.output:
        _write_json(args.output, acceptance_report)
    else:
        _write_json(None, acceptance_report)
    print(
        f"ACCEPTANCE_OK checks={acceptance_report['check_count']} run_id={acceptance_report['run_id']}",
        file=sys.stderr,
    )
    return 0


def cmd_query_ledger(args: argparse.Namespace) -> int:
    with Ledger(args.ledger) as ledger:
        if args.request_id:
            rows = ledger.query(
                """
                SELECT run_id, request_id, ordinal, status, conclusion_code,
                       selected_version, result_count, unreadable_key_count,
                       decoded_block_count, decoded_bytes, error_code, error_message,
                       account_json
                FROM request_accounts
                WHERE request_id = ?
                ORDER BY run_id DESC
                """,
                (args.request_id,),
            )
        elif args.table:
            rows = ledger.query(
                f"SELECT * FROM {args.table} ORDER BY rowid DESC LIMIT ?",
                (args.limit,),
            )
        else:
            rows = ledger.query(
                """
                SELECT run_id, request_count, success_count, error_count, degraded_count,
                       result_count, unreadable_key_count, created_at
                FROM runs ORDER BY created_at DESC
                """
            )
    _write_json(None, {"rows": rows})
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return cmd_generate(args)
        if args.command == "read":
            return cmd_read(args)
        if args.command == "compare":
            return cmd_compare(args)
        if args.command == "acceptance":
            return cmd_acceptance(args)
        if args.command == "query-ledger":
            return cmd_query_ledger(args)
        if args.command is None:
            return cmd_read(args)
        parser.error(f"未知命令: {args.command}")
    except SpectralKernelError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return exc.exit_code
    except BrokenPipeError:
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary must emit a stable business code
        print(f"E_INTERNAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

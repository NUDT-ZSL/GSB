"""命令行入口：``generate`` 生成固定种子样本，``run`` 裁决并写出账目。

用法::

    python3 main.py generate --out data/sample --seed 20261206
    python3 main.py run --input data/sample --output output/sample
    python3 -m gsb_kernel run --input data/sample --output output/sample

``run`` 总会在输出目录写入 ``result.json``，其中 ``error_code`` 为整数
（0 成功；2 路径；3 解析；4 校验；5 写出；1 内部错误），进程退出码同值。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Any

from . import SCHEMA_VERSION, __version__
from .engine import run_pipeline
from .errors import ERR_INTERNAL, ERR_OUTPUT, KernelError
from .generator import SAMPLE_SEED, generate_sample
from .io_utils import ensure_dir, write_json
from .loader import load_scenario

ACCOUNT_FILES = {
    "matching": "matching.json",
    "rejections": "rejections.json",
    "urgency_ranking": "urgency_ranking.json",
    "delivery_batches": "delivery_batches.json",
    "confirmation_gaps": "confirmation_gaps.json",
    "duplicate_attribution": "duplicate_attribution.json",
    "subscription_changes": "subscription_changes.json",
    "audit_summary": "audit_summary.json",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
    prog="gsb_kernel",
    description="机场地面保障调度裁决内核（标准库实现）",
    )
    sub = parser.add_subparsers(dest="command")

    p_gen = sub.add_parser("generate", help="生成固定种子样本输入")
    p_gen.add_argument("--out", default="data/sample", help="样本输出目录")
    p_gen.add_argument("--seed", type=int, default=SAMPLE_SEED, help="随机种子")

    p_run = sub.add_parser("run", help="读取输入并输出全套账目")
    p_run.add_argument("--input", "-i", default=None, help="输入场景目录（约定文件名自动发现）")
    p_run.add_argument("--scenario", default=None, help="单一合并 scenario.json 路径")
    p_run.add_argument("--output", "-o", default="output/run", help="账目输出目录")
    p_run.add_argument("--events", default=None)
    p_run.add_argument("--subscriptions", default=None)
    p_run.add_argument("--catalog", default=None)
    p_run.add_argument("--teams", default=None)
    p_run.add_argument("--receipts", default=None)
    p_run.add_argument("--changes", default=None)
    p_run.add_argument("--config", default=None)
    p_run.add_argument("--quiet", action="store_true", help="只输出 result.json 摘要行")
    return parser


def _write_error_result(output_dir: str, error: KernelError | Exception) -> int:
    if isinstance(error, KernelError):
        payload = error.to_result()
        code = error.code
    else:
        payload = {
            "status": "error",
            "error_code": ERR_INTERNAL,
            "error_name": "INTERNAL_ERROR",
            "error": f"{type(error).__name__}: {error}",
            "details": {"traceback": traceback.format_exc(limit=5)},
        }
        code = ERR_INTERNAL
    try:
        ensure_dir(output_dir)
        write_json(os.path.join(output_dir, "result.json"), {"schema": "gsb-result/v1", **payload})
    except Exception:  # noqa: BLE001 - 错误结果写出失败时只能返回退出码
        pass
    return code


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_sample(args.out, seed=args.seed)
    print(
        f"[generate] seed={manifest['seed']} -> {manifest['out_dir']} "
        f"events={manifest['events']} receipts={manifest['receipts']} "
        f"rules={manifest['rules']} changes={manifest['changes']} teams={manifest['teams']}"
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    output_dir = os.path.abspath(args.output)
    ensure_dir(output_dir)

    overrides = {
        "events": args.events,
        "subscriptions": args.subscriptions,
        "catalog": args.catalog,
        "teams": args.teams,
        "receipts": args.receipts,
        "changes": args.changes,
        "config": args.config,
    }
    scenario = load_scenario(
        input_dir=os.path.abspath(args.input) if args.input else None,
        scenario_file=os.path.abspath(args.scenario) if args.scenario else None,
        overrides=overrides,
    )
    accounts = run_pipeline(scenario)

    for key, filename in ACCOUNT_FILES.items():
        write_json(os.path.join(output_dir, filename), accounts[key])

    counts = accounts["audit_summary"]["counts"]
    result: dict[str, Any] = {
        "schema": "gsb-result/v1",
        "kernel": "gsb_kernel",
        "kernel_version": __version__,
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "error_code": 0,
        "error_name": "OK",
        "error": None,
        "command": "run",
        "input_paths": scenario.input_paths,
        "output_dir": output_dir,
        "seed": scenario.config.seed,
        "accounts": dict(ACCOUNT_FILES),
        "summary_counts": counts,
    }
    write_json(os.path.join(output_dir, "result.json"), result)

    if not args.quiet:
        print(f"[run] 账目已写入 {output_dir}")
        print(
            f"[run] 事件 {counts['source_events']}（接受 {counts['accepted_events']} / "
            f"拒绝 {counts['rejected_events']}），canonical 投递 {counts['canonical_deliveries']}，"
            f"批次 {counts['batch_count']}，插队重排 {counts['preemption_records']}"
        )
        print(
            f"[run] 确认缺口(已投未确认) {counts['confirmation_gaps_delivered_unacked']}，"
            f"延后未投 {counts['deferred_undelivered_gaps']}，"
            f"重复归因对 {counts['duplicate_attribution_pairs']}（重叠实例 "
            f"{counts['overlap_duplicate_instances']} / 超时重发 {counts['timeout_resend_instances']}）"
        )
        print(f"[run] 不变量全部通过: {counts['all_invariants_ok']}；error_code=0")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # 便捷形式：python3 main.py --input DIR --output DIR 等价于 run
    if raw_argv and raw_argv[0] not in {"run", "generate", "-h", "--help"}:
        if any(token in {"--input", "-i", "--scenario"} for token in raw_argv):
            raw_argv = ["run", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if not args.command:
        parser.print_help()
        return 0
    output_dir = os.path.abspath(getattr(args, "output", "output/run") or "output/run")
    try:
        if args.command == "generate":
            return cmd_generate(args)
        if args.command == "run":
            return cmd_run(args)
        parser.error(f"未知命令 {args.command}")  # pragma: no cover
        return 2
    except KernelError as exc:
        code = _write_error_result(output_dir, exc) if args.command == "run" else exc.code
        print(f"[error] error_code={exc.code} {exc.error_name}: {exc.message}", file=sys.stderr)
        return code
    except (OSError, ValueError, KeyError, TypeError) as exc:
        code = _write_error_result(output_dir, exc) if args.command == "run" else ERR_INTERNAL
        print(f"[internal] error_code={code}: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc(limit=3)
        return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

#!/usr/bin/env python3
"""Run the deterministic offline donation content-coding preflight."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from donation_preflight.constants import CATEGORY_ORDER
from donation_preflight.generator import write_sample_bundle
from donation_preflight.pipeline import (
    canonical_json_bytes,
    run_from_files,
)


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def _summary_document(
    result: dict[str, Any],
    result_bytes: bytes,
    result_path: Path,
    reproducible: bool,
) -> dict[str, Any]:
    summary = result["run_summary"]
    return {
        "status": "ok",
        "seed": summary["seed"],
        "request_count": summary["request_count"],
        "result_file": _relative(result_path),
        "result_sha256": hashlib.sha256(result_bytes).hexdigest(),
        "result_bytes": len(result_bytes),
        "reproducibility": {
            "same_input_two_runs_byte_identical": reproducible,
            "runs": 2,
        },
        "baseline": {
            "category_counts": summary["baseline_category_counts"],
            "config_error_count": summary["baseline_config_error_count"],
            "ledger_conserved": summary["baseline_ledger_conserved"],
        },
        "adjusted": {
            "category_counts": summary["adjusted_category_counts"],
            "config_error_count": summary["adjusted_config_error_count"],
            "ledger_conserved": summary["adjusted_ledger_conserved"],
        },
        "incremental": {
            "affected_request_count": summary["affected_request_count"],
            "incremental_recomputed_count": summary[
                "incremental_recomputed_count"
            ],
            "full_recomputed_count": summary["full_recomputed_count"],
            "difference_count": summary["incremental_difference_count"],
            "consistent": summary["incremental_consistent"],
        },
        "codec_note": (
            "仅使用 Python 标准库；br 使用 BR01+bz2 可逆离线替身，"
            "因为标准库不含 Brotli 编解码器。"
        ),
    }


def _print_summary(result: dict[str, Any], summary_path: Path, digest: str) -> None:
    summary = result["run_summary"]
    print("公益捐赠压缩编码协商离线预演完成")
    print(f"固定种子: {summary['seed']}")
    print(f"请求总数: {summary['request_count']}")
    print(
        "基线五类账目: "
        + " / ".join(
            f"{category}={summary['baseline_category_counts'][category]}"
            for category in CATEGORY_ORDER
        )
    )
    print(
        "调整后五类账目: "
        + " / ".join(
            f"{category}={summary['adjusted_category_counts'][category]}"
            for category in CATEGORY_ORDER
        )
    )
    print(
        f"受影响请求数: {summary['affected_request_count']} "
        f"(增量重算 {summary['incremental_recomputed_count']}，"
        f"全量校验 {summary['full_recomputed_count']})"
    )
    print(
        "增量一致性: "
        + ("PASS" if summary["incremental_consistent"] else "FAIL")
        + f"，差异 {summary['incremental_difference_count']} 项"
    )
    print(
        "账目勾稽: "
        f"基线={'PASS' if summary['baseline_ledger_conserved'] else 'FAIL'}，"
        f"调整后={'PASS' if summary['adjusted_ledger_conserved'] else 'FAIL'}"
    )
    print(f"运行摘要: {_relative(summary_path)}")
    print(f"结果摘要 sha256: {digest}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="离线推演捐赠渠道编码协商、转投重协商与压缩解码校验"
    )
    parser.add_argument(
        "--samples",
        type=Path,
        default=ROOT / "data" / "samples.json",
        help="固定种子样本文件",
    )
    parser.add_argument(
        "--baseline-strategy",
        type=Path,
        default=ROOT / "data" / "strategy_baseline.json",
        help="基线策略文件",
    )
    parser.add_argument(
        "--adjusted-strategy",
        type=Path,
        default=ROOT / "data" / "strategy_adjusted.json",
        help="调整后策略文件（作为基线之上的增量补丁）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "results" / "simulation_result.json",
        help="结构化结果文件",
    )
    parser.add_argument(
        "--summary-output",
        type=Path,
        default=ROOT / "results" / "run_summary.json",
        help="运行摘要文件",
    )
    parser.add_argument(
        "--generate-if-missing",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="样本缺失时按固定种子自动生成，默认启用",
    )
    args = parser.parse_args()

    required = [
        args.samples,
        args.baseline_strategy,
        args.adjusted_strategy,
    ]
    if any(not path.exists() for path in required):
        if not args.generate_if_missing:
            missing = ", ".join(str(path) for path in required if not path.exists())
            print(f"缺少输入文件: {missing}", file=sys.stderr)
            return 2
        write_sample_bundle(ROOT / "data")

    first = run_from_files(
        args.samples, args.baseline_strategy, args.adjusted_strategy
    )
    first_bytes = canonical_json_bytes(first)
    second = run_from_files(
        args.samples, args.baseline_strategy, args.adjusted_strategy
    )
    second_bytes = canonical_json_bytes(second)
    reproducible = first_bytes == second_bytes
    if not reproducible:
        print("同输入重复运行结果不一致，拒绝写出结果", file=sys.stderr)
        return 3

    digest = hashlib.sha256(first_bytes).hexdigest()
    summary_doc = _summary_document(
        first, first_bytes, args.output, reproducible
    )
    summary_bytes = canonical_json_bytes(summary_doc)
    _write_bytes(args.output, first_bytes)
    _write_bytes(args.summary_output, summary_bytes)
    _print_summary(first, args.summary_output, digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

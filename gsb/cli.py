"""Command line interface for deterministic generation and roll inspection."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .analysis import (
    analyze_roll,
    compare_repeated_results,
    compute_truth_metrics,
    discover_roll_dirs,
    load_roll,
    write_result,
)
from .config import load_config
from .errors import AnalysisError, RunError
from .generator import generate_dataset, load_generator_config
from .io_utils import read_json, write_json


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb-inspect",
        description="离线灰度纬编布面卷检组件",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子的布面卷样本")
    generate.add_argument("--config", required=True, help="生成器配置 JSON 路径")
    generate.add_argument("--output", required=True, help="样本输出目录")

    analyze = subparsers.add_parser("analyze", help="处理一卷或多卷布面图像")
    analyze.add_argument("--roll-dir", required=True, help="单卷目录或包含多卷的父目录")
    analyze.add_argument("--config", required=True, help="分析配置 JSON 路径")
    analyze.add_argument("--output", required=True, help="结果输出目录")
    analyze.add_argument(
        "--repeat-check",
        action="store_true",
        help="在同一进程内重复处理并核对掩码、分级与复检清单",
    )

    lookup = subparsers.add_parser("lookup", help="按卷号与米标回查区域和参数快照")
    lookup.add_argument("--result-dir", required=True, help="包含 index.json 的结果目录")
    lookup.add_argument("--roll-id", required=True, help="卷号")
    lookup.add_argument("--meter", required=True, type=float, help="查询米标")
    return parser


def _run_generate(args: argparse.Namespace) -> int:
    config = load_generator_config(args.config)
    records = generate_dataset(config, args.output)
    for record in records:
        print(
            f"卷 {record['roll_id']} 已生成："
            f"{record['image_shape_hw'][0]}x{record['image_shape_hw'][1]}，"
            f"疵点 {record['defect_count']}"
        )
    return 0


def _run_analyze(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    roll_dirs = discover_roll_dirs(args.roll_dir)
    index_entries: list[dict[str, Any]] = []
    for roll_dir in roll_dirs:
        roll = load_roll(roll_dir)
        result = analyze_roll(roll, config)
        if args.repeat_check:
            repeated = analyze_roll(roll, config)
            if not compare_repeated_results(result, repeated):
                raise RunError(
                    "repeatability",
                    f"卷 {roll.roll_id} 重复处理的掩码、分级或复检清单不一致",
                )
        metrics = compute_truth_metrics(roll, result, config)
        entry = write_result(
            roll=roll,
            result=result,
            config=config,
            config_path=args.config,
            output_root=args.output,
            truth_metrics=metrics,
        )
        entry["metrics"] = metrics
        entry["metric_validation"] = (
            "not_available" if metrics is None else "available"
        )
        index_entries.append(entry)
        counts = entry["grade_counts"]
        message = (
            f"卷 {roll.roll_id} 处理完成：区域 {entry['region_count']}"
            f"（确认 {counts['确认']}，可疑 {counts['可疑']}，忽略 {counts['忽略']}）"
        )
        if metrics is not None:
            message += (
                f"，疵点召回 {metrics['defect_recall']:.2%}"
                f"，IoU {metrics['iou']:.2%}"
                f"，边缘误报面积占比 "
                f"{metrics['edge_band']['false_positive_fraction_of_image']:.4%}"
            )
        print(message)

    output_root = Path(args.output)
    write_json(
        output_root / "index.json",
        {
            "schema_version": "1.0",
            "roll_count": len(index_entries),
            "rolls": index_entries,
            "lookup": {
                entry["roll_id"]: entry["meter_lookup"] for entry in index_entries
            },
        },
    )
    return 0


def _run_lookup(args: argparse.Namespace) -> int:
    result_dir = Path(args.result_dir)
    index = read_json(result_dir / "index.json", field="result_index")
    if not isinstance(index, dict) or not isinstance(index.get("rolls"), list):
        raise RunError("result_index", "index.json 缺少 rolls 数组")
    matching_rolls = [
        entry for entry in index["rolls"] if entry.get("roll_id") == args.roll_id
    ]
    if not matching_rolls:
        raise RunError("roll_id", f"结果目录中不存在卷 {args.roll_id}")
    entry = matching_rolls[0]
    result_path = Path(entry["result_dir"])
    if not result_path.is_absolute():
        local_result = result_dir / args.roll_id
        result_path = local_result if local_result.exists() else Path.cwd() / result_path
    snapshot = read_json(result_path / "parameter_snapshot.json", field="parameter_snapshot")
    meter = float(args.meter)
    regions = [
        item
        for item in snapshot["meter_lookup"]["regions"]
        if float(item["meter_start"]) <= meter <= float(item["meter_end"])
    ]
    document = {
        "status": "ok",
        "roll_id": args.roll_id,
        "meter": meter,
        "config": snapshot["config"],
        "config_path": snapshot.get("config_path"),
        "processing_parameters": snapshot["processing_parameters"],
        "regions": regions,
        "inspection_list": [
            item for item in regions if item.get("grade_code") != "ignored"
        ],
    }
    print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] not in {
        "analyze",
        "generate",
        "lookup",
        "-h",
        "--help",
    }:
        raw_argv = ["analyze", *raw_argv]
    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    try:
        if args.command == "generate":
            return _run_generate(args)
        if args.command == "lookup":
            return _run_lookup(args)
        return _run_analyze(args)
    except AnalysisError as exc:
        print(
            json.dumps(
                {"status": "error", **exc.as_dict()},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        if exc.code in {"E_CONF", "E_PARA"}:
            return 2
        if exc.code == "E_EMPTY":
            return 3
        return 1
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        print(
            json.dumps(
                {
                    "status": "error",
                    "code": "E_RUN",
                    "field": "runtime",
                    "detail": str(exc),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Command-line interface for generation, analysis, querying and verification."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from .config import AnalyzerConfig, GeneratorConfig
from .generator import generate_dataset
from .pipeline import analyze_dataset
from .storage import AnalysisStore, query_frame
from .validation import verify_analysis


def _json_print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _apply_config_file(config: AnalyzerConfig, path: str | None) -> AnalyzerConfig:
    if not path:
        return config
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("配置文件顶层必须是对象")
    for section_name in ("loader", "segmentation", "stage"):
        if section_name not in data:
            continue
        section = getattr(config, section_name)
        for key, value in data[section_name].items():
            if not hasattr(section, key):
                raise ValueError(f"未知配置项 {section_name}.{key}")
            setattr(section, key, value)
    if "detector_version" in data:
        config.detector_version = str(data["detector_version"])
    return config


def _generate(args: argparse.Namespace) -> int:
    config = GeneratorConfig(
        seed=args.seed,
        frame_count=args.frames,
        interval_s=args.interval,
        width=args.width,
        height=args.height,
        batch_id=args.batch,
        environment_version=args.environment_version,
        inject_loader_anomalies=args.inject_loader_anomalies,
    )
    result = generate_dataset(args.out, config)
    _json_print(result)
    return 0


def _analyze(args: argparse.Namespace) -> int:
    config = _apply_config_file(AnalyzerConfig(), args.config)
    result = analyze_dataset(
        args.input,
        args.out,
        db_path=args.db,
        config=config,
        save_masks=not args.no_masks,
        batch_id=args.batch,
    )
    _json_print(
        {
            "analysis": str(Path(args.out).resolve() / "analysis.json"),
            "database": str(Path(args.db).resolve()) if args.db else None,
            "load_summary": result["load_summary"],
            "batches": result["batch_summaries"],
        }
    )
    return 0


def _query(args: argparse.Namespace) -> int:
    result = query_frame(
        args.db,
        args.batch,
        args.frame,
        grid_index=args.grid_index,
        run_id=args.run_id,
        current_environment_version=args.current_environment_version,
    )
    if result is None:
        print(
            f"未找到批次 {args.batch} 帧 {args.frame} 的判定记录",
            file=sys.stderr,
        )
        return 2
    _json_print(result)
    return 0


def _batches(args: argparse.Namespace) -> int:
    with AnalysisStore(args.db) as store:
        result = store.batches(args.current_environment_version)
    _json_print(result)
    return 0


def _verify(args: argparse.Namespace) -> int:
    result = verify_analysis(
        args.analysis,
        args.truth,
        baseline_analysis=args.baseline,
        transition_tolerance_s=args.transition_tolerance,
    )
    if args.out:
        Path(args.out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    _json_print(result)
    return 0 if result["passed"] else 1


def _selftest(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="proofing-selftest-") as temporary:
        root = Path(temporary)
        generator_config = GeneratorConfig(
            seed=args.seed,
            frame_count=args.frames,
            interval_s=args.interval,
            width=args.width,
            height=args.height,
        )
        first = generate_dataset(root / "run_a" / "data", generator_config)
        second = generate_dataset(root / "run_b" / "data", generator_config)
        analysis_a = analyze_dataset(
            root / "run_a" / "data" / "manifest.json",
            root / "run_a" / "analysis",
            db_path=root / "run_a" / "proofing.sqlite3",
        )
        analysis_b = analyze_dataset(
            root / "run_b" / "data" / "manifest.json",
            root / "run_b" / "analysis",
            db_path=root / "run_b" / "proofing.sqlite3",
        )
        verification = verify_analysis(
            root / "run_a" / "analysis" / "analysis.json",
            root / "run_a" / "data" / "truth.json",
            baseline_analysis=root / "run_b" / "analysis" / "analysis.json",
        )
        result = {
            "passed": bool(
                verification["passed"]
                and verification["determinism"]["identical"]
                and first["artifact_sha256"] == second["artifact_sha256"]
                and analysis_a["batch_summaries"] == analysis_b["batch_summaries"]
            ),
            "generator_sha256_run_a": first["artifact_sha256"],
            "generator_sha256_run_b": second["artifact_sha256"],
            "artifact_hash_identical": first["artifact_sha256"]
            == second["artifact_sha256"],
            "analysis_summaries_identical": analysis_a["batch_summaries"]
            == analysis_b["batch_summaries"],
            "verification": verification,
        }
        if args.out:
            Path(args.out).write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        _json_print(result)
        return 0 if result["passed"] else 1


def _add_generator_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--frames", type=int, default=140)
    parser.add_argument("--interval", type=float, default=20.0)
    parser.add_argument("--width", type=int, default=320)
    parser.add_argument("--height", type=int, default=240)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="proofing-analyzer",
        description="离线醒发图像序列阶段判定与本地 SQLite 复核工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成固定种子合成序列与真值")
    generate_parser.add_argument("--out", required=True, help="输出数据目录")
    _add_generator_options(generate_parser)
    generate_parser.add_argument("--batch", default="B001")
    generate_parser.add_argument("--environment-version", default="env-2026-12-08-v1")
    generate_parser.add_argument(
        "--inject-loader-anomalies",
        action="store_true",
        help="在 manifest 中注入缺帧、重复帧号与时间戳回退",
    )
    generate_parser.set_defaults(handler=_generate)

    analyze_parser = subparsers.add_parser("analyze", help="执行装载、检测、阶段判定与入库")
    analyze_parser.add_argument("--input", required=True, help="manifest.json 或数据目录")
    analyze_parser.add_argument("--out", required=True, help="分析输出目录")
    analyze_parser.add_argument("--db", help="SQLite 数据库路径")
    analyze_parser.add_argument("--batch", help="只分析指定批次")
    analyze_parser.add_argument("--config", help="分析阈值 JSON 配置文件")
    analyze_parser.add_argument("--no-masks", action="store_true", help="不保存逐帧掩码")
    analyze_parser.set_defaults(handler=_analyze)

    query_parser = subparsers.add_parser("query", help="按批次与帧回读判定依据")
    query_parser.add_argument("--db", required=True)
    query_parser.add_argument("--batch", required=True)
    query_parser.add_argument("--frame", type=int, required=True)
    query_parser.add_argument("--grid-index", type=int)
    query_parser.add_argument("--run-id", type=int)
    query_parser.add_argument(
        "--current-environment-version", help="用于检测温湿度记录版本是否已变化"
    )
    query_parser.set_defaults(handler=_query)

    batches_parser = subparsers.add_parser("batches", help="列出批次及温湿度版本一致性")
    batches_parser.add_argument("--db", required=True)
    batches_parser.add_argument("--current-environment-version")
    batches_parser.set_defaults(handler=_batches)

    verify_parser = subparsers.add_parser("verify", help="对照真值验收并可选重跑对比")
    verify_parser.add_argument("--analysis", required=True)
    verify_parser.add_argument("--truth", required=True)
    verify_parser.add_argument("--baseline", help="另一次固定种子分析的 analysis.json")
    verify_parser.add_argument("--transition-tolerance", type=float, default=40.0)
    verify_parser.add_argument("--out")
    verify_parser.set_defaults(handler=_verify)

    selftest_parser = subparsers.add_parser("selftest", help="固定种子全链路重跑验收")
    _add_generator_options(selftest_parser)
    selftest_parser.add_argument("--out")
    selftest_parser.set_defaults(handler=_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))

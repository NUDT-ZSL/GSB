"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from .analyzer import analyze_project, ANALYZER_VERSION
from .generator import generate_project
from .io import read_json
from .verify import compare_snapshots, compare_with_truth


def _merge_timestamp_fix(
    collection: dict[str, dict[str, float]],
    camera_id: str,
    field_name: str,
    value: float,
) -> None:
    current = collection.setdefault(camera_id, {})
    if field_name in {"both", "delta"}:
        current["video_delta_s"] = value
        current["audio_delta_s"] = value
    elif field_name in {"video", "video_delta", "video_delta_s"}:
        current["video_delta_s"] = value
    elif field_name in {"audio", "audio_delta", "audio_delta_s"}:
        current["audio_delta_s"] = value
    elif field_name in {"start", "start_timestamp", "start_timestamp_s"}:
        current["set_start_timestamp_s"] = value
    else:
        raise ValueError(f"未知时间戳修正字段: {field_name}")


def _parse_timestamp_fixes(values: list[str]) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    for raw in values:
        try:
            left, number = raw.split("=", 1)
            value = float(number)
        except ValueError as exc:
            raise ValueError(
                f"--timestamp-fix 格式应为 CAM=秒 或 CAM:VIDEO|AUDIO|START=值: {raw}"
            ) from exc
        if ":" in left:
            camera_id, field_name = left.split(":", 1)
        else:
            camera_id, field_name = left, "both"
        _merge_timestamp_fix(result, camera_id, field_name.strip().lower(), value)
    return result


def _parse_script_adjustments(values: list[str]) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    for raw in values:
        try:
            left, number = raw.split("=", 1)
            value = float(number)
        except ValueError as exc:
            raise ValueError(
                f"--script-adjust 格式应为 PHASE=秒 或 PHASE.START|END=秒: {raw}"
            ) from exc
        if "." in left:
            phase_id, field_name = left.rsplit(".", 1)
        else:
            phase_id, field_name = left, "both"
        field_name = field_name.strip().lower()
        current = result.setdefault(phase_id, {})
        if field_name in {"both", "delta"}:
            current["start_delta_s"] = value
            current["end_delta_s"] = value
        elif field_name in {"start", "start_delta_s"}:
            current["start_delta_s"] = value
        elif field_name in {"end", "end_delta_s"}:
            current["end_delta_s"] = value
        else:
            raise ValueError(f"未知脚本调整字段: {field_name}")
    return result


def _load_correction_file(
    path: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not path:
        return {}, {}
    raw = read_json(path)
    timestamp = (
        raw.get("timestamp_fixes")
        or raw.get("camera_timestamp_fixes")
        or raw.get("camera_timestamp_offsets_s")
        or raw.get("camera_start_timestamp_fixes")
        or {}
    )
    script = (
        raw.get("script_adjustments")
        or raw.get("script_offsets_s")
        or raw.get("phase_script_adjustments")
        or raw.get("script_expected_offsets_s")
        or {}
    )
    if not isinstance(timestamp, dict) or not isinstance(script, dict):
        raise ValueError("修正文件中的 timestamp_fixes 和 script_adjustments 必须是对象")
    return dict(timestamp), dict(script)


def _merge_nested(
    base: dict[str, Any], extra: dict[str, Any]
) -> dict[str, Any]:
    merged = {key: dict(value) if isinstance(value, dict) else value for key, value in base.items()}
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def _command_generate(args: argparse.Namespace) -> int:
    manifest = generate_project(args.output, seed=args.seed, force=args.force)
    print(
        json.dumps(
            {
                "status": "ok",
                "project_id": manifest["project_id"],
                "output": str(Path(args.output).resolve()),
                "seed": args.seed,
                "cameras": len(manifest["cameras"]),
                "next": (
                    f"python -m drill_timeline analyze {args.output} "
                    f"--out {Path(args.output) / 'analysis'}"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _command_analyze(args: argparse.Namespace) -> int:
    file_timestamp, file_script = _load_correction_file(args.corrections)
    try:
        cli_timestamp = _parse_timestamp_fixes(args.timestamp_fix)
        cli_script = _parse_script_adjustments(args.script_adjust)
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2
    timestamp_fixes = _merge_nested(file_timestamp, cli_timestamp)
    script_adjustments = _merge_nested(file_script, cli_script)
    output_dir = args.out
    if output_dir is None:
        project_path = Path(args.project)
        output_dir = str(
            (project_path if project_path.is_dir() else project_path.parent) / "analysis"
        )
    try:
        result = analyze_project(
            args.project,
            output_dir,
            timestamp_fixes=timestamp_fixes,
            script_adjustments=script_adjustments,
            previous_result=args.previous,
            full_recompute=args.full_recompute,
            tolerances=(
                read_json(args.tolerances) if args.tolerances else None
            ),
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"分析失败: {exc}", file=sys.stderr)
        return 2
    truth = result.get("truth_comparison", {})
    summary = {
        "status": "ok",
        "version": result["version"],
        "output": str(Path(output_dir).resolve()),
        "analysis_window": result["analysis_window"],
        "composite_segments": len(result["composite"]["segments"]),
        "full_coverage": result["composite"]["summary"]["full_coverage"],
        "coverage_ratio": result["composite"]["summary"]["coverage_ratio"],
        "phases": [
            {
                "id": phase["id"],
                "start_s": phase["start_s"],
                "end_s": phase["end_s"],
            }
            for phase in result["phase_timeline"]["phases"]
        ],
        "cue_mismatch_count": result["cue_alignment"]["summary"]["status_counts"].get(
            "mismatch", 0
        ),
        "truth_passed": truth.get("passed") if truth.get("available") else None,
        "recompute": {
            "previous_version": result["recompute"]["previous_version"],
            "reused_segments": len(
                result["recompute"]["reused_composite_segments"]
            ),
            "recomputed_segments": len(
                result["recompute"]["recomputed_composite_segments"]
            ),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.strict_truth and truth.get("available") and not truth.get("passed"):
        return 3
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    result_path = Path(args.result)
    if result_path.is_dir():
        result_path = result_path / "result.json"
    result = read_json(result_path)
    project_root = Path(args.project)
    truth_path = project_root / "ground_truth.json"
    if project_root.is_file():
        project_root = project_root.parent
        truth_path = project_root / "ground_truth.json"
    if not truth_path.exists():
        print(f"找不到真值文件: {truth_path}", file=sys.stderr)
        return 2
    report = compare_with_truth(result, read_json(truth_path))
    if args.against:
        against_path = Path(args.against)
        if against_path.is_dir():
            against_path = against_path / "result.json"
        comparison = compare_snapshots(result, read_json(against_path))
        print(
            json.dumps(
                {
                    "truth_comparison": report,
                    "snapshot_comparison": comparison,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if not comparison["passed"]:
            return 3
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 3


def _command_selftest(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(
        prefix="drill_timeline_selftest_",
        dir=args.workdir if args.workdir else None,
    ) as temp_dir:
        root = Path(temp_dir)
        sample = root / "project"
        generate_project(sample, seed=args.seed, force=False)
        baseline = analyze_project(sample, root / "baseline")
        timestamp_fixes = {"cam_assembly_fixed": {"video_delta_s": 0.04}}
        script_adjustments = {
            "assembly": {"start_delta_s": 0.08, "end_delta_s": 0.08}
        }
        incremental = analyze_project(
            sample,
            root / "incremental",
            timestamp_fixes=timestamp_fixes,
            script_adjustments=script_adjustments,
            previous_result=baseline,
        )
        full = analyze_project(
            sample,
            root / "full",
            timestamp_fixes=timestamp_fixes,
            script_adjustments=script_adjustments,
            previous_result=baseline,
            full_recompute=True,
        )
        snapshot_comparison = compare_snapshots(full, incremental)
        baseline_truth = baseline.get("truth_comparison", {})
        corrected_truth = incremental.get("truth_comparison", {})
        passed = bool(
            baseline_truth.get("available")
            and baseline_truth.get("passed")
            and snapshot_comparison.get("passed")
            and incremental["recompute"]["reused_composite_segments"]
            and incremental["recompute"]["recomputed_composite_segments"]
        )
        report = {
            "status": "passed" if passed else "failed",
            "analyzer_version": ANALYZER_VERSION,
            "sample_seed": args.seed,
            "baseline_truth_comparison": {
                "available": baseline_truth.get("available", False),
                "passed": baseline_truth.get("passed", False),
                "differences": baseline_truth.get("summary", {}).get(
                    "difference_count"
                ),
            },
            "corrected_truth_comparison": {
                "available": corrected_truth.get("available", False),
                "passed": corrected_truth.get("passed"),
                "note": "修正后结果与原始真值存在预期差异，只要求局部重算与全量重算一致。",
            },
            "incremental_vs_full": snapshot_comparison,
            "recompute": {
                "affected_cameras": incremental["recompute"]["affected_cameras"],
                "affected_phases": incremental["recompute"]["affected_phases"],
                "reused_segments": incremental["recompute"][
                    "reused_composite_segments"
                ],
                "recomputed_segments": incremental["recompute"][
                    "recomputed_composite_segments"
                ],
            },
            "baseline_version": baseline["version"],
            "incremental_version": incremental["version"],
            "full_version": full["version"],
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drill-timeline",
        description="多机位疏散演练时间线归并、阶段切分与真值核验",
    )
    parser.add_argument("--version", action="version", version=ANALYZER_VERSION)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子演练工程")
    generate.add_argument("output", help="输出工程目录")
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument("--force", action="store_true", help="覆盖非空目录")
    generate.set_defaults(func=_command_generate)

    analyze = subparsers.add_parser("analyze", help="分析演练工程")
    analyze.add_argument("project", help="工程目录或 project.json")
    analyze.add_argument(
        "--out",
        help="结果输出目录；默认是工程目录下的 analysis",
    )
    analyze.add_argument(
        "--timestamp-fix",
        action="append",
        default=[],
        metavar="CAM[:VIDEO|AUDIO|START]=SECONDS",
        help="单机位时间戳修正，可重复",
    )
    analyze.add_argument(
        "--script-adjust",
        action="append",
        default=[],
        metavar="PHASE[.START|.END]=SECONDS",
        help="阶段脚本预期时刻调整，可重复",
    )
    analyze.add_argument(
        "--corrections",
        help="JSON 修正文件，可同时包含 timestamp_fixes 与 script_adjustments",
    )
    analyze.add_argument(
        "--previous",
        help="上一版 result.json 或结果目录，用于局部复用",
    )
    analyze.add_argument(
        "--full-recompute",
        action="store_true",
        help="忽略 previous 的复用缓存，执行全量重算",
    )
    analyze.add_argument("--tolerances", help="真值比对容差 JSON")
    analyze.add_argument(
        "--strict-truth",
        action="store_true",
        help="真值比对失败时返回非零退出码",
    )
    analyze.set_defaults(func=_command_analyze)

    verify = subparsers.add_parser("verify", help="用独立真值核验结果")
    verify.add_argument("project", help="工程目录或 project.json")
    verify.add_argument("result", help="result.json 或结果目录")
    verify.add_argument("--against", help="与另一结果比较局部/全量一致性")
    verify.set_defaults(func=_command_verify)

    selftest = subparsers.add_parser("selftest", help="生成样本并执行端到端验收")
    selftest.add_argument("--workdir", help="自检临时目录的父目录")
    selftest.add_argument("--seed", type=int, default=20261130)
    selftest.set_defaults(func=_command_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


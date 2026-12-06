from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .analysis import (
    apply_observation_overrides,
    parse_observations,
)
from .constants import DEFAULT_SEED
from .generator import generate_samples
from .io_utils import read_json, write_json
from .pipeline import build_round_bundle
from .storage import (
    compare_rounds,
    list_rounds,
    load_round,
    save_round,
    verify_round,
)


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _seed_or_sample_seed(value: int | None, sample: dict[str, Any]) -> int:
    if value is not None:
        return int(value)
    return int(sample.get("seed", DEFAULT_SEED))


def _run_sample(
    sample_path: Path,
    rounds_dir: Path,
    *,
    seed: int | None,
    tide_level_m: float | None,
    wave_direction_deg: float | None,
    wave_energy: float | None,
    wave_period_s: float | None,
) -> dict[str, Any]:
    if not sample_path.is_file():
        raise FileNotFoundError(
            f"样本不存在: {sample_path}；请先运行 python3 main.py generate"
        )
    original_sample = read_json(sample_path)
    effective_seed = _seed_or_sample_seed(seed, original_sample)
    overrides = {
        "tide_level_m": tide_level_m,
        "wave_direction_deg": wave_direction_deg,
        "wave_energy": wave_energy,
        "wave_period_s": wave_period_s,
    }
    compact_overrides = {
        key: value for key, value in overrides.items() if value is not None
    }
    sample = apply_observation_overrides(original_sample, **overrides)
    truth_observations = (
        original_sample.get("truth", {}).get("observations")
        if isinstance(original_sample.get("truth"), dict)
        else None
    )
    base_observations = (
        None
        if truth_observations is not None
        else parse_observations(original_sample["observations"])
    )
    bundle = build_round_bundle(
        sample,
        seed=effective_seed,
        base_observations=base_observations,
        observation_overrides=compact_overrides,
    )
    path = save_round(
        bundle,
        rounds_dir,
        sample_path=str(sample_path),
        created_at=_now_utc(),
    )
    verification = verify_round(path)
    return {
        "round_path": str(path),
        "round_id": path.name,
        "sample": str(sample_path),
        "seed": effective_seed,
        "valid": verification["valid"],
        "errors": verification["errors"],
        "generated_segment_ids": verification["generated_segment_ids"],
        "conflict_count": verification["conflict_count"],
        "review_count": verification["review_count"],
        "changed_channels": bundle.conditions["changed_channels"],
        "affected_segment_ids": bundle.conditions["affected_segment_ids"],
        "truth_all_within_tolerance": (
            bundle.quality["truth_comparison"]["all_within_tolerance"]
            if bundle.quality["truth_comparison"] is not None
            else None
        ),
        "truth_applicable": (
            bundle.quality["truth_comparison"]["applicable"]
            if bundle.quality["truth_comparison"] is not None
            else None
        ),
        "truth_reason": (
            bundle.quality["truth_comparison"].get("reason")
            if bundle.quality["truth_comparison"] is not None
            else None
        ),
        "all_checks_passed": bundle.quality["all_checks_passed"],
    }


def _print_run_summary(summary: dict[str, Any]) -> None:
    print(f"轮次已落盘: {summary['round_path']}")
    print(
        f"完整性: {'通过' if summary['valid'] else '失败'} | "
        f"生成岸段: {', '.join(summary['generated_segment_ids'])}"
    )
    if summary["changed_channels"]:
        print(
            f"观测变化: {', '.join(summary['changed_channels'])} | "
            f"受影响岸段: {', '.join(summary['affected_segment_ids']) or '无'}"
        )
    print(
        f"冲突记录: {summary['conflict_count']} | "
        f"复核清单: {summary['review_count']}"
    )
    if summary["truth_applicable"] is False:
        print(f"内嵌真值核验: 不适用（{summary['truth_reason']}）")
    elif summary["truth_all_within_tolerance"] is not None:
        print(
            f"内嵌真值偏移核验: "
            f"{'全部在容差内' if summary['truth_all_within_tolerance'] else '存在超差岸段'}"
        )
    if summary["errors"]:
        for error in summary["errors"]:
            print(f"  - {error}", file=sys.stderr)


def _format_segments(round_data: dict[str, Any]) -> str:
    lines: list[str] = []
    for item in round_data["segments"].get("segments", []):
        if not item.get("generated"):
            reasons = ", ".join(item.get("invalid_reasons", []))
            lines.append(
                f"{item['segment_id']}: 未生成 ({reasons or '非生成区段'})"
            )
            continue
        lines.append(
            f"{item['segment_id']}: {item['class_label']} | "
            f"偏移 {item['offset_px']:+.2f}px ({item['offset_direction']}) | "
            f"{item['morphology_label']} | {item['start_vertex']}->{item['end_vertex']}"
        )
    return "\n".join(lines)


def _format_reviews(round_data: dict[str, Any]) -> str:
    items = round_data["review_list"].get("items", [])
    if not items:
        return "无冲突复核项"
    lines: list[str] = []
    for item in items:
        lines.append(
            f"{item['review_id']} <- {item['conflict_id']} | "
            f"{item['segment_id']} | {item['cause_label']} | "
            f"折点 {', '.join(item['key_vertex_ids'])} | "
            f"长度 {item['affected_length_px']:.2f}px"
        )
        lines.append(f"  建议: {item['suggested_action']}")
    return "\n".join(lines)


def _resolve_round(args: argparse.Namespace) -> Path:
    if getattr(args, "round_path", None):
        return Path(args.round_path)
    rounds = list_rounds(Path(args.rounds_dir))
    if not rounds:
        raise FileNotFoundError(f"目录中没有轮次: {args.rounds_dir}")
    return Path(rounds[-1]["path"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coastline-monitor",
        description="固定种子、离线运行的海岸线演变与地貌冲突复核工具。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate",
        aliases=["generate-samples"],
        help="生成固定种子的基准、冲突与无效几何样本。",
    )
    generate.add_argument("--out", default="samples", help="样本输出目录")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument(
        "--no-overwrite",
        action="store_true",
        help="样本已存在时拒绝覆盖",
    )

    run = subparsers.add_parser("run", help="运行一轮并整体原子落盘。")
    run.add_argument("--sample", default="samples/normal.json")
    run.add_argument("--rounds-dir", default="rounds")
    run.add_argument("--seed", type=int, default=None, help="默认使用样本内 seed")
    run.add_argument("--tide", type=float, default=None, dest="tide_level_m")
    run.add_argument("--wave", type=float, default=None, dest="wave_direction_deg")
    run.add_argument("--wave-energy", type=float, default=None)
    run.add_argument("--wave-period", type=float, default=None, dest="wave_period_s")
    run.add_argument("--json", action="store_true", help="以单行 JSON 输出摘要")

    verify = subparsers.add_parser("verify", help="回读并校验轮次完整性。")
    verify.add_argument(
        "--round",
        dest="round_path",
        default=None,
        help="轮次目录；省略时校验最新轮次",
    )
    verify.add_argument("--rounds-dir", default="rounds")
    verify.add_argument("--json", action="store_true")

    listing = subparsers.add_parser("list", help="列出本地轮次及完整性。")
    listing.add_argument("--rounds-dir", default="rounds")
    listing.add_argument("--json", action="store_true")

    compare = subparsers.add_parser("compare", help="比较两轮同岸段分类与偏移依据。")
    compare.add_argument("--earlier", default=None, help="较早轮次目录")
    compare.add_argument("--later", default=None, help="较晚轮次目录")
    compare.add_argument("--rounds-dir", default="rounds")
    compare.add_argument("--out", default=None, help="比较结果 JSON 输出路径")
    compare.add_argument("--json", action="store_true")

    report = subparsers.add_parser("report", help="显示指定轮次的岸段与复核清单。")
    report.add_argument("--round", dest="round_path", default=None)
    report.add_argument("--rounds-dir", default="rounds")
    report.add_argument("--json", action="store_true")

    gui = subparsers.add_parser("gui", help="启动本地 Tkinter 监测窗口。")
    gui.add_argument("--samples-dir", default="samples")
    gui.add_argument("--rounds-dir", default="rounds")

    demo = subparsers.add_parser("demo", help="生成样本并完成基准/冲突/变更观测演示。")
    demo.add_argument("--samples-dir", default="samples")
    demo.add_argument("--rounds-dir", default="rounds")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--json", action="store_true")
    demo.set_defaults(command="demo")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in {"generate", "generate-samples"}:
            paths = generate_samples(
                args.out,
                seed=args.seed,
                overwrite=not args.no_overwrite,
            )
            print(json.dumps(paths, ensure_ascii=False, indent=2))
            return 0

        if args.command == "run":
            summary = _run_sample(
                Path(args.sample),
                Path(args.rounds_dir),
                seed=args.seed,
                tide_level_m=args.tide_level_m,
                wave_direction_deg=args.wave_direction_deg,
                wave_energy=args.wave_energy,
                wave_period_s=args.wave_period_s,
            )
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
            else:
                _print_run_summary(summary)
            return (
                0
                if summary["valid"]
                and summary["errors"] == []
                and summary["all_checks_passed"]
                else 1
            )

        if args.command == "verify":
            path = _resolve_round(args)
            result = verify_round(path)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            else:
                print(
                    f"{path}: {'完整' if result['valid'] else '校验失败'}"
                    f" | 文件 {result['file_count']} 个"
                )
                for error in result["errors"]:
                    print(f"  - {error}", file=sys.stderr)
            return 0 if result["valid"] else 1

        if args.command == "list":
            rounds = list_rounds(args.rounds_dir)
            if args.json:
                print(json.dumps(rounds, ensure_ascii=False, sort_keys=True))
            else:
                if not rounds:
                    print(f"没有轮次: {args.rounds_dir}")
                for item in rounds:
                    print(
                        f"{item['round_id']}: "
                        f"{'完整' if item['integral'] else '不完整'}"
                        f" | {item.get('sample_name') or item.get('sample_id') or '未知样本'}"
                        f" | {item.get('observation', {}).get('tide_level_m', '?')}m"
                        f" | 浪向 {item.get('observation', {}).get('wave_direction_deg', '?')}°"
                    )
                    if item.get("error"):
                        print(f"  - {item['error']}", file=sys.stderr)
            return 0

        if args.command == "compare":
            rounds = list_rounds(args.rounds_dir)
            earlier = args.earlier
            later = args.later
            if earlier is None or later is None:
                if len(rounds) < 2:
                    raise ValueError("至少需要两轮才能比较；请先运行更多轮次")
                earlier = earlier or rounds[-2]["path"]
                later = later or rounds[-1]["path"]
            comparison = compare_rounds(earlier, later)
            if args.out:
                write_json(args.out, comparison)
            if args.json:
                print(json.dumps(comparison, ensure_ascii=False, sort_keys=True))
            else:
                print(
                    f"{comparison['earlier_round']} -> {comparison['later_round']} | "
                    f"变化通道: {', '.join(comparison['changed_channels']) or '无'}"
                )
                for item in comparison["segments"]:
                    if item["before_present"] and item["after_present"]:
                        print(
                            f"{item['segment_id']}: "
                            f"{item['before_class']} -> {item['after_class']} | "
                            f"偏移 {item['before_offset_px']} -> {item['after_offset_px']} "
                            f"(Δ {item['offset_delta_px']})"
                        )
                if args.out:
                    print(f"比较结果已写入: {args.out}")
            return 0

        if args.command == "report":
            path = _resolve_round(args)
            data = load_round(path)
            if args.json:
                print(
                    json.dumps(
                        {
                            "round": data["meta"],
                            "conditions": data["conditions"],
                            "segments": data["segments"],
                            "conflicts": data["conflicts"],
                            "review_list": data["review_list"],
                            "quality": data["quality"],
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            else:
                print(f"轮次: {data['meta']['round_id']}")
                print(f"条件: {json.dumps(data['conditions']['observations'], ensure_ascii=False)}")
                print("岸段:")
                print(_format_segments(data))
                print("复核清单:")
                print(_format_reviews(data))
            return 0

        if args.command == "gui":
            from .gui import launch_gui

            return launch_gui(args.samples_dir, args.rounds_dir)

        if args.command == "demo":
            paths = generate_samples(
                args.samples_dir, seed=args.seed, overwrite=True
            )
            summaries: list[dict[str, Any]] = []
            summaries.append(
                _run_sample(
                    Path(paths["normal"]),
                    Path(args.rounds_dir),
                    seed=args.seed,
                    tide_level_m=None,
                    wave_direction_deg=None,
                    wave_energy=None,
                    wave_period_s=None,
                )
            )
            summaries.append(
                _run_sample(
                    Path(paths["conflict"]),
                    Path(args.rounds_dir),
                    seed=args.seed,
                    tide_level_m=None,
                    wave_direction_deg=None,
                    wave_energy=None,
                    wave_period_s=None,
                )
            )
            summaries.append(
                _run_sample(
                    Path(paths["normal"]),
                    Path(args.rounds_dir),
                    seed=args.seed,
                    tide_level_m=None,
                    wave_direction_deg=250.0,
                    wave_energy=None,
                    wave_period_s=None,
                )
            )
            result = {
                "samples": paths,
                "runs": summaries,
                "all_verified": all(item["valid"] for item in summaries),
            }
            if args.json:
                print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            else:
                for summary in summaries:
                    _print_run_summary(summary)
                    print()
                print(f"演示完成: {'全部轮次完整' if result['all_verified'] else '存在失败轮次'}")
            return 0 if result["all_verified"] else 1
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    return 2

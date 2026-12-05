from __future__ import annotations

import argparse
import json
import sys
import types
from pathlib import Path
from typing import Sequence

from .acceptance import run_acceptance
from .config import load_config
from .errors import PipelineError
from .io_utils import read_json, write_csv, write_json
from .ledger import query_stroke_pixels
from .pipeline import run_analysis
from .report import write_report
from .sample import load_sample
from .synthetic import generate_sample


def _add_common_config(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default="config/sample_config.json", help="固定样本与分析配置 JSON")
    parser.add_argument("--root", default=None, help="仓库根目录；默认按配置文件位置推断")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="calligraphy-pipeline",
        description="碑帖临本扫描件确定性分层分离、笔顺核验、贡献账本与验收工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定配置离线生成样本")
    _add_common_config(generate)
    generate.add_argument("--sample-dir", default=None, help="覆盖配置中的样本目录")

    analyze = subparsers.add_parser("analyze", help="加载样本并运行全量分析与自检")
    _add_common_config(analyze)
    analyze.add_argument("--input", default=None, help="样本目录或 sample_bundle.npz")
    analyze.add_argument("--output-dir", default=None, help="结果目录，默认 results/latest")

    all_command = subparsers.add_parser("all", help="生成样本、分析、增量/重放自检并验收")
    _add_common_config(all_command)
    all_command.add_argument("--output-dir", default=None, help="结果目录，默认 results/latest")
    all_command.add_argument("--skip-acceptance", action="store_true")

    verify = subparsers.add_parser("verify", help="依据样本真值运行验收并刷新 HTML 报告")
    _add_common_config(verify)
    verify.add_argument("--sample-dir", default=None)
    verify.add_argument("--output-dir", default=None)

    ledger_command = subparsers.add_parser("ledger", help="按笔画反查受影响像素集合与贡献占比")
    _add_common_config(ledger_command)
    ledger_command.add_argument("--results-dir", default="results/latest")
    ledger_command.add_argument("--stroke-id", type=int, required=True)
    ledger_command.add_argument("--export", action="store_true", help="导出查询结果 CSV")

    return parser


def _resolve_paths(args: argparse.Namespace):
    config = load_config(args.config, root=args.root)
    sample_dir = Path(args.sample_dir) if getattr(args, "sample_dir", None) else config.sample_dir
    if not sample_dir.is_absolute():
        sample_dir = config.root / sample_dir
    output_dir = Path(args.output_dir) if getattr(args, "output_dir", None) else config.default_output_dir
    if not output_dir.is_absolute():
        output_dir = config.root / output_dir
    return config, sample_dir, output_dir


def _print_result_brief(result: dict) -> None:
    texture = result["texture"]
    print(f"纹理状态: {texture.get('status')}")
    if texture.get("period_px") is not None:
        print(f"  周期={texture['period_px']} px, 方向={texture['direction_deg']}°, 峰背比={texture['peak_to_background']}")
    else:
        print(f"  退化原因: {texture.get('reason')}")
    print(f"单调性: {result['monotone']['status']} " + (result["monotone"].get("message") or ""))
    print("法向偏移:")
    for row in result["offset_rows"]:
        print(
            f"  笔画 {row['stroke_id']}: 估计={row['estimated_offset_px']} "
            f"真值={row['truth_offset_px']} 误差={row['abs_error_px']} [{row['status']}]"
        )
    order = result["order"]
    print(f"笔顺状态: {order['status']}; 逆序笔画={order['reversed_stroke_ids']}; 逆序对={order['reversed_pairs']}")
    if result.get("incremental"):
        inc = result["incremental"]
        print(f"增量一致性: {inc['status']}; 影响域={inc['affected_region_pixels']} px")
    print(f"账本哈希: {result['ledger']['canonical_sha256']}")
    print(f"报告: {result.get('report_path')}")


def command_generate(args: argparse.Namespace) -> int:
    config, sample_dir, _ = _resolve_paths(args)
    if args.sample_dir:
        config.raw["paths"]["sample_name"] = Path(sample_dir).name
        config.raw["paths"]["data_dir"] = str(Path(sample_dir).parent)
    path = generate_sample(config)
    print(f"已生成确定性样本: {path}")
    print(f"真值文件: {path / 'ground_truth.json'}")
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    config, sample_dir, output_dir = _resolve_paths(args)
    input_path = Path(args.input) if args.input else sample_dir
    if not input_path.is_absolute():
        input_path = config.root / input_path
    bundle = load_sample(input_path)
    result = run_analysis(config, bundle, output_dir, write=True)
    _print_result_brief(result)
    return 0


def command_all(args: argparse.Namespace) -> int:
    config, sample_dir, output_dir = _resolve_paths(args)
    generate_sample(config)
    bundle = load_sample(sample_dir)
    result = run_analysis(config, bundle, output_dir, write=True)
    _print_result_brief(result)
    if args.skip_acceptance:
        return 0
    acceptance = run_acceptance(config, sample_dir, output_dir)
    context = dict(result["report_context"])
    context["acceptance"] = acceptance
    write_report(output_dir / "report.html", context)
    print("\n验收结果: " + acceptance["status"])
    for check in acceptance["checks"]:
        print(f"  [{check['status']}] {check['name']}: {check['detail']}")
    return 0 if acceptance["status"] == "PASS" else 1


def command_verify(args: argparse.Namespace) -> int:
    config, sample_dir, output_dir = _resolve_paths(args)
    acceptance = run_acceptance(config, sample_dir, output_dir)
    summary_path = output_dir / "analysis_summary.json"
    if summary_path.exists():
        context = read_json(summary_path)
        context["acceptance"] = acceptance
        write_report(output_dir / "report.html", context)
    print("验收结果: " + acceptance["status"])
    for check in acceptance["checks"]:
        print(f"  [{check['status']}] {check['name']}: {check['detail']}")
    return 0 if acceptance["status"] == "PASS" else 1


def command_ledger(args: argparse.Namespace) -> int:
    results_dir = Path(args.results_dir)
    if not results_dir.is_absolute():
        results_dir = Path.cwd() / results_dir
    ledger = read_json(results_dir / "ledger" / "ledger.json")
    row_index = next(
        index
        for index, row in enumerate(ledger["rows"])
        if int(row["stroke_id"]) == int(args.stroke_id)
    )
    with np_load(results_dir / "ledger" / "ledger_maps.npz") as archive:
        maps = types.SimpleNamespace(
            attribution=archive["attribution"],
            membership=archive["membership"],
            affected_mask=archive["affected_mask"],
            raw_ink_weight=archive["raw_ink_weight"],
        )
    pixels = query_stroke_pixels(maps, row_index)
    row = ledger["rows"][row_index]
    print(f"笔画 {args.stroke_id}: 受影响像素 {row['affected_pixel_count']}")
    print(f"全局贡献占比: {row['global_contribution_share']}")
    print(f"整图平均贡献占比: {row['average_contribution_share_over_image']}")
    print(f"墨迹贡献量: {row['ink_contribution_mass']}; 纹理抑制量: {row['texture_suppression_amount_gray_levels']}")
    print(f"像素集合 CSV: {results_dir / row['pixel_set_file']}")
    print("前 10 个像素:")
    for pixel in pixels[:10]:
        print(pixel)
    if args.export:
        export_path = results_dir / "ledger" / f"query_stroke_{args.stroke_id:02d}.csv"
        write_csv(export_path, pixels)
        print(f"已导出查询结果: {export_path}")
    return 0


def np_load(path: Path):
    import numpy as np

    return np.load(path, allow_pickle=False)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": command_generate,
        "analyze": command_analyze,
        "all": command_all,
        "verify": command_verify,
        "ledger": command_ledger,
    }
    try:
        return handlers[args.command](args)
    except PipelineError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        if exc.details:
            print("DETAILS " + json.dumps(exc.details, ensure_ascii=False, sort_keys=True, default=str), file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"ERROR E_FILE_NOT_FOUND: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

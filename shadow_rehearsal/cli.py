"""命令行入口：生成样本、运行全流程、渲染诊断视图、增量核对、结构校验。

用法（在仓库根目录）：
    python3 -m shadow_rehearsal generate
    python3 -m shadow_rehearsal run
    python3 -m shadow_rehearsal diagnose
    python3 -m shadow_rehearsal incremental --instruction NEG-002 --field impact --value 10.0
    python3 -m shadow_rehearsal check-schema --sample samples/shadow_sample_seed_20261206.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import DEFAULT_SAMPLE_PATH, OUTPUT_DIR
from .diagnose import render_diagnostic_view, write_diagnostic_report_md
from .errors import SchemaError
from .incremental import run_incremental_check
from .negotiation import adjudicate_all
from .posture import evaluate_posture
from .projection import (
    ScreenProjector,
    connectivity_diagnostics,
    diff_by_region,
    diff_masks,
    rasterize_contour,
)
from .reportio import read_json, write_json, write_reputation_csv
from .reputation import final_states, run_propagation
from .sample_gen import (
    DEFAULT_SEED,
    default_sample_path,
    generate_sample,
    load_sample,
    sample_sha256,
    write_sample,
)
from .schema import validate_sample


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_generate(args: argparse.Namespace) -> int:
    seed = int(args.seed)
    sample = generate_sample(seed)
    path = Path(args.out) if args.out else default_sample_path(seed)
    write_sample(sample, path)
    _print_json(
        {
            "business_code": "OK",
            "seed": seed,
            "sample_path": str(path),
            "joint_count": len(sample["joints"]),
            "circle_count": len(sample["circles"]),
            "edge_count": len(sample["edges"]),
            "instruction_count": len(sample["instructions"]),
            "sha256_canonical": sample_sha256(sample),
        }
    )
    return 0


def _enrich_posture(sample: dict[str, Any], posture: dict[str, Any], projector: ScreenProjector) -> dict[str, Any]:
    for joint_report in posture["joint_reports"]:
        x, y = joint_report["world_xy_clamped"]
        point = projector.project_xy(x, y)
        joint_report["pixel_xy"] = [round(point["px"], 3), round(point["py"], 3)]
        joint_report["region_id"] = projector.region_id_at_pixel(point["px"], point["py"])
    for item in posture["overflow_items"]:
        jid = item["joint_id"]
        clamped_xy = posture["clamped_positions"][jid]
        raw_xy = posture["raw_positions"][jid]
        clamped_point = projector.project_xy(float(clamped_xy[0]), float(clamped_xy[1]))
        raw_point = projector.project_xy(float(raw_xy[0]), float(raw_xy[1]))
        item["pixel_xy"] = [round(clamped_point["px"], 3), round(clamped_point["py"], 3)]
        item["unclamped_pixel_xy"] = [round(raw_point["px"], 3), round(raw_point["py"], 3)]
        item["region_id"] = projector.region_id_at_pixel(
            clamped_point["px"], clamped_point["py"]
        )
    return {
        "business_code": "OK",
        "seed": sample.get("seed"),
        "clamp_convention": (
            "angle_clamped=clip(angle_input,limit_min,limit_max); "
            "overflow_signed_deg=angle_input-angle_clamped"
        ),
        "joints": posture["joint_reports"],
        "overflow": posture["overflow_items"],
        "overflow_count": len(posture["overflow_items"]),
    }


def run_pipeline(
    sample: dict[str, Any],
    output_dir: str | Path = OUTPUT_DIR,
    *,
    render_diagnostic: bool = True,
) -> dict[str, Any]:
    """执行完整复核流程并落盘全部产物，返回运行摘要。"""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. 结构校验 + 骨骼摘要
    bone_summary = validate_sample(sample)
    write_json(output_dir / "bone_summary.json", bone_summary)

    # 7. 固定种子复现核对：同种子重新生成必须逐字段一致
    regenerated = generate_sample(int(sample["seed"]))
    seed_reproducible = regenerated == sample
    sample_hash = sample_sha256(sample)

    # 2. 姿态裁决 + 3. 投影栅格化
    projector = ScreenProjector(sample["screen"])
    posture = evaluate_posture(sample)
    posture_report = _enrich_posture(sample, posture, projector)
    write_json(output_dir / "posture_verdict.json", posture_report)

    by_joint = {joint["joint_id"]: joint for joint in posture_report["joints"]}
    segments = []
    disks = []
    for joint in posture_report["joints"]:
        disks.append({"xy": joint["world_xy_clamped"], "radius_units": joint["radius"]})
        if joint["parent_id"] is not None:
            parent = by_joint[joint["parent_id"]]
            segments.append(
                {
                    "p0_xy": parent["world_xy_clamped"],
                    "p1_xy": joint["world_xy_clamped"],
                    "width_units": joint["bone_width"],
                }
            )
    mask_clamped = rasterize_contour(projector, segments, disks)

    raw_segments = []
    raw_disks = []
    for joint_report in posture["joint_reports"]:
        jid = joint_report["joint_id"]
        raw_xy = posture["raw_positions"][jid]
        raw_disks.append({"xy": [float(raw_xy[0]), float(raw_xy[1])],
                          "radius_units": joint_report["radius"]})
        if joint_report["parent_id"] is not None:
            parent_raw = posture["raw_positions"][joint_report["parent_id"]]
            raw_segments.append(
                {
                    "p0_xy": [float(parent_raw[0]), float(parent_raw[1])],
                    "p1_xy": [float(raw_xy[0]), float(raw_xy[1])],
                    "width_units": joint_report["bone_width"],
                }
            )
    mask_unclamped = rasterize_contour(projector, raw_segments, raw_disks)

    contour_diagnostics = connectivity_diagnostics(mask_clamped)
    write_json(output_dir / "contour_diagnostics.json", contour_diagnostics)

    diff_report = diff_masks(mask_clamped, mask_unclamped)
    diff_regions = diff_by_region(projector, diff_report)
    diff_report["by_region"] = diff_regions
    write_json(output_dir / "contour_diff.json", diff_report)

    np.savez_compressed(
        output_dir / "shadow_mask.npz",
        mask_clamped=mask_clamped,
        mask_unclamped=mask_unclamped,
    )
    contour_png = output_dir / "shadow_contour.png"
    Image.fromarray(
        np.where(mask_clamped, 0, 255).astype(np.uint8), mode="L"
    ).save(contour_png)

    # 4. 声誉传播
    reputation_result = run_propagation(sample)
    rep_payload = dict(reputation_result)
    rep_payload["circle_meta"] = sample["circles"]
    write_json(output_dir / "reputation_series.json", rep_payload)
    write_reputation_csv(
        output_dir / "reputation_rounds.csv",
        {**reputation_result, "_circle_meta": sample["circles"]},
    )

    # 5. 档位裁决
    verdicts = adjudicate_all(sample, final_states(reputation_result))
    write_json(output_dir / "negotiation_verdicts.json", verdicts)

    # 6. 增量修改核对（使用样本内置的固定演示修改）
    incremental_report = run_incremental_check(sample, sample["incremental_demo"])
    write_json(output_dir / "incremental_report.json", incremental_report)

    # 8. 诊断视图
    diagnostic_png = None
    diagnostic_md = None
    if render_diagnostic:
        diagnostic_png = render_diagnostic_view(
            output_dir, sample, posture_report, reputation_result, contour_png,
            diff_report=diff_report,
            contour_diagnostics=contour_diagnostics,
        )
        diagnostic_md = write_diagnostic_report_md(
            output_dir,
            sample,
            bone_summary,
            posture_report,
            contour_diagnostics,
            diff_report,
            diff_regions,
            reputation_result,
            verdicts,
            incremental_report,
        )

    summary = {
        "business_code": "OK",
        "seed": int(sample["seed"]),
        "sample_sha256_canonical": sample_hash,
        "seed_regeneration_identical": seed_reproducible,
        "artifacts": {
            "bone_summary": str(output_dir / "bone_summary.json"),
            "posture_verdict": str(output_dir / "posture_verdict.json"),
            "contour_diagnostics": str(output_dir / "contour_diagnostics.json"),
            "contour_diff": str(output_dir / "contour_diff.json"),
            "shadow_mask": str(output_dir / "shadow_mask.npz"),
            "shadow_contour_png": str(contour_png),
            "reputation_series": str(output_dir / "reputation_series.json"),
            "reputation_csv": str(output_dir / "reputation_rounds.csv"),
            "negotiation_verdicts": str(output_dir / "negotiation_verdicts.json"),
            "incremental_report": str(output_dir / "incremental_report.json"),
            "diagnostic_view_png": str(diagnostic_png) if diagnostic_png else None,
            "diagnostic_report_md": str(diagnostic_md) if diagnostic_md else None,
        },
        "checks": {
            "joint_count": bone_summary["joint_count"],
            "overflow_count": posture_report["overflow_count"],
            "overflow_joint_ids": [item["joint_id"] for item in posture_report["overflow"]],
            "overflow_regions": {
                item["joint_id"]: item["region_id"] for item in posture_report["overflow"]
            },
            "foreground_pixel_count": contour_diagnostics["foreground_pixel_count"],
            "component_count": contour_diagnostics["component_count"],
            "closed_loop_count": contour_diagnostics["closed_loop_count"],
            "break_count": contour_diagnostics["break_count"],
            "diff_pixel_count": diff_report["changed_pixel_count"],
            "boundary_verdicts": [
                {"instruction_id": v["instruction_id"],
                 "verdict_code": v["verdict_code"],
                 "decision_score": v["decision_score"],
                 "boundary_hit": v["boundary_hit"]}
                for v in verdicts
                if v["boundary_hit"] is not None
            ],
            "incremental_consistent": incremental_report["comparison"]["consistent"],
            "incremental_first_diff": incremental_report["comparison"]["first_diff"],
            "affected_closure": incremental_report["dependency_closure"],
            "affected_instructions": incremental_report["affected_instructions"],
            "verdict_changes": [
                f"{change['instruction_id']}: {change['baseline_code']}->{change['modified_code']}"
                for change in incremental_report["verdict_changes_vs_baseline"]
            ],
        },
    }
    write_json(output_dir / "run_summary.json", summary)
    return summary


def cmd_run(args: argparse.Namespace) -> int:
    sample_path = Path(args.sample) if args.sample else DEFAULT_SAMPLE_PATH
    if not sample_path.exists():
        generated = generate_sample(DEFAULT_SEED)
        write_sample(generated, default_sample_path(DEFAULT_SEED))
        print(f"[info] 样本不存在，已用种子 {DEFAULT_SEED} 生成：{default_sample_path(DEFAULT_SEED)}")
        sample_path = default_sample_path(DEFAULT_SEED)
    sample = load_sample(sample_path)
    output_dir = Path(args.out) if args.out else OUTPUT_DIR
    try:
        summary = run_pipeline(sample, output_dir)
    except SchemaError as error:
        _print_json(error.to_dict())
        return 2
    checks = summary["checks"]
    print("=" * 72)
    print(f"皮影数字彩排复核完成（seed={summary['seed']}）")
    print(f"样本种子复现逐字段一致：{summary['seed_regeneration_identical']}")
    print(f"骨骼关节数：{checks['joint_count']}；越限关节："
          f"{checks['overflow_joint_ids']}")
    print(f"轮廓：前景 {checks['foreground_pixel_count']} px，"
          f"连通块 {checks['component_count']}，闭合环 {checks['closed_loop_count']}，"
          f"断裂 {checks['break_count']}，差异像素 {checks['diff_pixel_count']}")
    print(f"边界命中裁决：{checks['boundary_verdicts']}")
    print(f"增量闭包：{checks['affected_closure']}；受影响指令：{checks['affected_instructions']}")
    print(f"增量 vs 全量逐项一致：{checks['incremental_consistent']}；"
          f"首处差异：{checks['incremental_first_diff']}")
    print(f"修改引发档位变化：{checks['verdict_changes']}")
    print(f"产物目录：{output_dir}")
    print("诊断视图：output/diagnostic_view.png ；报告：output/diagnostic_report.md")
    print("=" * 72)
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    output_dir = Path(args.out) if args.out else OUTPUT_DIR
    sample_path = Path(args.sample) if args.sample else DEFAULT_SAMPLE_PATH
    sample = load_sample(sample_path)
    posture_report = read_json(output_dir / "posture_verdict.json")
    reputation_result = read_json(output_dir / "reputation_series.json")
    bone_summary = read_json(output_dir / "bone_summary.json")
    contour_diagnostics = read_json(output_dir / "contour_diagnostics.json")
    diff_report = read_json(output_dir / "contour_diff.json")
    verdicts = read_json(output_dir / "negotiation_verdicts.json")
    incremental_path = output_dir / "incremental_report.json"
    incremental_report = read_json(incremental_path) if incremental_path.exists() else None
    contour_png = output_dir / "shadow_contour.png"
    png_path = render_diagnostic_view(
        output_dir, sample, posture_report, reputation_result, contour_png,
        diff_report=diff_report,
        contour_diagnostics=contour_diagnostics,
    )
    md_path = write_diagnostic_report_md(
        output_dir, sample, bone_summary, posture_report,
        contour_diagnostics, diff_report, diff_report.get("by_region", {}),
        reputation_result, verdicts, incremental_report,
    )
    _print_json({"business_code": "OK", "diagnostic_png": str(png_path),
                 "diagnostic_md": str(md_path)})
    return 0


def cmd_incremental(args: argparse.Namespace) -> int:
    sample_path = Path(args.sample) if args.sample else DEFAULT_SAMPLE_PATH
    sample = load_sample(sample_path)
    modification = {
        "instruction_id": args.instruction,
        "field": args.field,
        "new_value": args.value,
        "description": f"命令行修改 {args.instruction}.{args.field} = {args.value}",
    }
    try:
        report = run_incremental_check(sample, modification)
    except KeyError as error:
        _print_json({"business_code": "E_SCHEMA", "message": str(error)})
        return 2
    out_path = Path(args.out) if args.out else OUTPUT_DIR / "incremental_report.json"
    write_json(out_path, report)
    comparison = report["comparison"]
    _print_json(
        {
            "business_code": "OK",
            "dependency_closure": report["dependency_closure"],
            "affected_instructions": report["affected_instructions"],
            "consistent": comparison["consistent"],
            "first_diff": comparison["first_diff"],
            "max_abs_diff": comparison["max_abs_diff"],
            "report_path": str(out_path),
            "verdict_changes": report["verdict_changes_vs_baseline"],
        }
    )
    return 0 if comparison["consistent"] else 3


def cmd_check_schema(args: argparse.Namespace) -> int:
    sample = load_sample(args.sample)
    try:
        summary = validate_sample(sample)
    except SchemaError as error:
        _print_json(error.to_dict())
        return 2
    _print_json(
        {
            "business_code": "OK",
            "sample": args.sample,
            "root_joint_id": summary["root_joint_id"],
            "joint_count": summary["joint_count"],
            "joints": [
                {"joint_id": j["joint_id"], "parent_id": j["parent_id"],
                 "depth": j["depth"], "limit_interval": j["limit_interval"]}
                for j in summary["joints"]
            ],
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shadow_rehearsal",
        description="皮影剧团数字彩排：姿态裁决/影子轮廓/声誉传播/交涉档位/增量核对",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="按固定种子生成样本文件")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--out", type=str, default=None)
    generate_parser.set_defaults(func=cmd_generate)

    run_parser = subparsers.add_parser("run", help="运行完整复核流程并生成全部产物")
    run_parser.add_argument("--sample", type=str, default=None)
    run_parser.add_argument("--out", type=str, default=None)
    run_parser.set_defaults(func=cmd_run)

    diagnose_parser = subparsers.add_parser("diagnose", help="读取产物渲染诊断视图")
    diagnose_parser.add_argument("--sample", type=str, default=None)
    diagnose_parser.add_argument("--out", type=str, default=None)
    diagnose_parser.set_defaults(func=cmd_diagnose)

    incremental_parser = subparsers.add_parser("incremental", help="修改指令并做增量/全量核对")
    incremental_parser.add_argument("--sample", type=str, default=None)
    incremental_parser.add_argument("--instruction", type=str, required=True)
    incremental_parser.add_argument("--field", type=str, default="impact")
    incremental_parser.add_argument("--value", type=float, required=True)
    incremental_parser.add_argument("--out", type=str, default=None)
    incremental_parser.set_defaults(func=cmd_incremental)

    schema_parser = subparsers.add_parser("check-schema", help="只做样本结构校验")
    schema_parser.add_argument("--sample", type=str, required=True)
    schema_parser.set_defaults(func=cmd_check_schema)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())

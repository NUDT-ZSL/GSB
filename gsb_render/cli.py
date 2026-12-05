from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .errors import VerificationError, write_diagnostic
from .io_utils import dump_json, load_json
from .pipeline import execute_verification
from .validation import validate_config, validate_scene_references


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="街区展陈渲染核验程序")
    parser.add_argument("--diagnostic", default="artifacts/last_diagnostic.json", help="失败时 JSON 诊断输出路径")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="生成并保存一版渲染核验记录")
    run.add_argument("--scene", default="generated/street_scene.json")
    run.add_argument("--config", default="generated/config_v001_balanced_mis_depth4.json")
    run.add_argument("--version", default=None)
    run.add_argument("--output-root", default=None)
    run.add_argument("--force", action="store_true", help="允许覆盖同名版本记录")
    run.add_argument("--no-reference", action="store_true")
    run.add_argument("--no-controlled", action="store_true")
    run.add_argument("--controlled-samples", type=int, default=64)

    replay = sub.add_parser("replay", help="按版本配置重放并逐像素比对辐照度/方差")
    replay.add_argument("--version", required=True)
    replay.add_argument("--output-root", default="records/versions")

    compare = sub.add_parser("compare", help="比较两个版本记录")
    compare.add_argument("--a", required=True)
    compare.add_argument("--b", required=True)
    compare.add_argument("--output-root", default="records/versions")

    validate = sub.add_parser("validate", help="只校验场景与配置")
    validate.add_argument("--scene", required=True)
    validate.add_argument("--config", required=True)
    return parser


def _load_and_validate(scene_path: str, config_path: str) -> tuple[dict[str, Any], dict[str, Any]]:
    scene_data = load_json(scene_path)
    raw_config = load_json(config_path)
    cfg = validate_config(raw_config)
    validate_scene_references(scene_data)
    return scene_data, cfg


def cmd_run(args: argparse.Namespace) -> int:
    _scene_data, cfg = _load_and_validate(args.scene, args.config)
    version = args.version or str(cfg.get("record_version", "v001"))
    output_root = Path(args.output_root or cfg.get("output_root", "records/versions"))
    output_root.mkdir(parents=True, exist_ok=True)
    final_dir = output_root / version
    if final_dir.exists() and not args.force:
        raise VerificationError(
            "RECORD_ALREADY_EXISTS",
            f"版本记录已存在: {final_dir}；使用 --force 可在成功渲染后原子替换",
            field="record_version",
            location=str(final_dir),
            exit_code=7,
        )

    staging_dir = output_root / f".staging-{version}-{os.getpid()}"
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    try:
        manifest = execute_verification(
            args.scene,
            args.config,
            staging_dir,
            run_reference=not args.no_reference,
            run_controlled=not args.no_controlled,
            controlled_samples=args.controlled_samples,
        )
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    if final_dir.exists():
        if not args.force:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise VerificationError(
                "RECORD_ALREADY_EXISTS",
                f"版本记录已存在: {final_dir}",
                field="record_version",
                location=str(final_dir),
                exit_code=7,
            )
        shutil.rmtree(final_dir)
    os.rename(staging_dir, final_dir)
    summary = {
        "ok": True,
        "command": "run",
        "record": str(final_dir),
        "version": version,
        "decision": manifest["conclusion"]["decision"],
        "usable_for_exhibition": manifest["conclusion"]["usable_for_exhibition"],
        "conclusion_path": str(final_dir / "conclusion.json"),
        "report_path": str(final_dir / "render_report.md"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    record_dir = Path(args.output_root) / args.version
    if not (record_dir / "render_record.json").exists():
        raise VerificationError(
            "RECORD_NOT_FOUND",
            f"找不到版本记录: {record_dir}",
            field="version",
            location=str(record_dir),
            exit_code=11,
        )
    manifest = load_json(record_dir / "render_record.json")
    replay_dir = Path("records/replay") / args.version
    if replay_dir.exists():
        shutil.rmtree(replay_dir)
    replay_manifest = execute_verification(
        record_dir / "scene_input.json",
        record_dir / "sampling_config.json",
        replay_dir,
        run_reference=False,
        run_controlled=False,
        logger=lambda _message: None,
    )
    checked: list[str] = []
    mismatches: list[dict[str, Any]] = []
    for view_index in range(int(manifest["view_count"])):
        for prefix in ("irradiance_view_", "variance_view_"):
            filename = f"{prefix}{view_index}.npy"
            original = np.load(record_dir / filename, allow_pickle=False)
            replayed = np.load(replay_dir / filename, allow_pickle=False)
            checked.append(filename)
            if original.shape != replayed.shape or not np.array_equal(original, replayed):
                mismatches.append({
                    "file": filename,
                    "shape_original": list(original.shape),
                    "shape_replay": list(replayed.shape),
                    "max_abs_diff": float(np.max(np.abs(original - replayed))) if original.shape == replayed.shape else None,
                })
    result = {
        "ok": not mismatches,
        "version": args.version,
        "checked_files": checked,
        "mismatches": mismatches,
        "replay_record": str(replay_dir),
        "replay_manifest_version": replay_manifest["record_version"],
    }
    dump_json(replay_dir / "replay_check.json", result)
    dump_json(record_dir / "replay_verification.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    if mismatches:
        raise VerificationError(
            "REPLAY_MISMATCH",
            f"版本 {args.version} 重放后有 {len(mismatches)} 个数组不一致",
            field="irradiance_map/variance_map",
            location=str(replay_dir),
            exit_code=8,
        )
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    root = Path(args.output_root)
    dir_a, dir_b = root / args.a, root / args.b
    manifest_a = load_json(dir_a / "render_record.json")
    manifest_b = load_json(dir_b / "render_record.json")
    view_count = min(int(manifest_a["view_count"]), int(manifest_b["view_count"]))
    view_diffs = []
    for i in range(view_count):
        irr_a = np.load(dir_a / f"irradiance_view_{i}.npy", allow_pickle=False)
        irr_b = np.load(dir_b / f"irradiance_view_{i}.npy", allow_pickle=False)
        var_a = np.load(dir_a / f"variance_view_{i}.npy", allow_pickle=False)
        var_b = np.load(dir_b / f"variance_view_{i}.npy", allow_pickle=False)
        view_diffs.append({
            "view_index": i,
            "irradiance_mae": float(np.mean(np.abs(irr_a - irr_b))),
            "irradiance_max_abs_diff": float(np.max(np.abs(irr_a - irr_b))),
            "variance_mean_abs_diff": float(np.mean(np.abs(var_a - var_b))),
            "variance_mean_a": float(np.mean(var_a)),
            "variance_mean_b": float(np.mean(var_b)),
        })
    config_a, config_b = manifest_a["config"], manifest_b["config"]
    payload = {
        "ok": True,
        "a": args.a,
        "b": args.b,
        "config_differences": {
            "strategy_ratios": {"a": config_a.get("strategy_ratios"), "b": config_b.get("strategy_ratios")},
            "max_depth": {"a": config_a.get("max_depth"), "b": config_b.get("max_depth")},
            "seed": {"a": config_a.get("seed"), "b": config_b.get("seed")},
            "samples_per_round": {"a": config_a.get("samples_per_round"), "b": config_b.get("samples_per_round")},
            "rounds": {"a": config_a.get("rounds"), "b": config_b.get("rounds")},
        },
        "conclusion_a": manifest_a.get("conclusion", {}),
        "conclusion_b": manifest_b.get("conclusion", {}),
        "view_diffs": view_diffs,
    }
    comparison_dir = Path("records/comparisons")
    comparison_dir.mkdir(parents=True, exist_ok=True)
    output_path = comparison_dir / f"compare_{args.a}__{args.b}.json"
    dump_json(output_path, payload)
    print(json.dumps({"ok": True, "comparison": str(output_path), "view_diffs": view_diffs}, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    _scene, cfg = _load_and_validate(args.scene, args.config)
    result = {"ok": True, "config_version": cfg["record_version"], "strategy_ratios": cfg["strategy_ratios"], "max_depth": cfg["max_depth"]}
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return cmd_run(args)
        if args.command == "replay":
            return cmd_replay(args)
        if args.command == "compare":
            return cmd_compare(args)
        if args.command == "validate":
            return cmd_validate(args)
        parser.error(f"未知命令: {args.command}")
        return 64
    except VerificationError as exc:
        write_diagnostic(args.diagnostic, exc)
        diagnostic = exc.to_diagnostic()
        print(json.dumps(diagnostic, ensure_ascii=False, indent=2, sort_keys=True), file=sys.stderr)
        return int(exc.exit_code or 64)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        error = VerificationError(
            "SCENE_SCHEMA_INVALID",
            f"输入读取或解析失败: {exc}",
            field="input",
            location="cli",
            exit_code=6,
        )
        write_diagnostic(args.diagnostic, error)
        print(json.dumps(error.to_diagnostic(), ensure_ascii=False, indent=2, sort_keys=True), file=sys.stderr)
        return 6

"""Command-line entry point for the virtual-studio seam pipeline."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

import numpy as np

from . import DEFAULT_SEED
from .geometry import load_json, resolve_asset, validate_geometry
from .generate_fixture import generate_fixture
from .io_utils import load_rgb_image, write_json
from .pipeline import run_pipeline
from .verification import (
    DEFAULT_DB_PATH,
    DEFAULT_OUTPUT_DIR,
    verify_determinism,
    verify_local_recompute,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DESCRIPTION = str(REPO_ROOT / "data" / "block_boundaries.json")
DEFAULT_DATA_DIR = REPO_ROOT / "data"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio-seam",
        description="虚拟拍摄棚暗角校正、分块色调映射与接缝归因处理链",
    )
    subparsers = parser.add_subparsers(dest="command")

    prepare = subparsers.add_parser("prepare", help="生成固定种子合成预览帧、增益场和边界描述")
    prepare.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    prepare.add_argument("--seed", type=int, default=DEFAULT_SEED)

    validate = subparsers.add_parser("validate", help="只校验帧、增益定义域和块/边界几何")
    validate.add_argument("--description", default=DEFAULT_DESCRIPTION)
    validate.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)

    run = subparsers.add_parser("run", help="读取本地文件并运行一次完整处理链")
    run.add_argument("--description", default=DEFAULT_DESCRIPTION)
    run.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument("--run-id", default="full-run")
    run.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    run.add_argument("--no-db", action="store_true", help="不写入 SQLite")
    run.add_argument("--fresh-db", action="store_true", help="运行前删除旧 SQLite")

    determinism = subparsers.add_parser("determinism", help="固定种子重跑两次并逐字段核对")
    determinism.add_argument("--seed", type=int, default=DEFAULT_SEED)
    determinism.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)

    local_check = subparsers.add_parser(
        "local-check", help="执行内置 B02 attenuation 参数调整的局部/全量比对"
    )
    local_check.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    local_check.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    local_check.add_argument("--block", default="B02")
    local_check.add_argument("--param", default="attenuation")
    local_check.add_argument("--value", type=float, default=0.14)

    recompute = subparsers.add_parser(
        "recompute", help="调整指定块曲线参数，执行局部重算并与全量重算比对"
    )
    recompute.add_argument("--block", required=True)
    recompute.add_argument("--param", required=True)
    recompute.add_argument("--value", type=float, required=True)
    recompute.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    recompute.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)

    subparsers.add_parser("all", help="准备数据并运行全部业务要求与验收核对")
    return parser


def cmd_prepare(args: argparse.Namespace) -> int:
    paths = generate_fixture(args.data_dir, args.seed)
    for label, path in paths.items():
        print(f"[prepare] {label}: {path}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    description_path = Path(args.description)
    description = load_json(description_path)
    frame_path = resolve_asset(description_path, description["frame"]["path"])
    gain_path = resolve_asset(description_path, description["gain_field"]["path"])
    raw = load_rgb_image(frame_path)
    gain = np.load(gain_path, allow_pickle=False)
    report = validate_geometry(
        description, (raw.shape[1], raw.shape[0]), tuple(gain.shape)
    )
    output_path = write_json(args.output_dir / "geometry_validation.json", report)
    summary = report["summary"]
    print(f"[validate] status={report['status']} report={output_path}")
    print(f"[validate] legal_blocks={summary['legal_block_count']} "
          f"invalid_blocks={summary['invalid_block_count']} "
          f"legal_boundaries={summary['legal_boundary_count']} "
          f"invalid_boundaries={summary['invalid_boundary_count']}")
    for block in report["invalid_blocks"]:
        print(f"[validate] invalid block {block['block_id']}: {'; '.join(block['reasons'])}")
    for boundary in report["invalid_boundaries"]:
        print(f"[validate] invalid boundary {boundary['boundary_id']}: "
              f"{'; '.join(boundary['reasons'])}")
    print(f"[validate] legal geometry: "
          f"{[block['block_id'] for block in report['legal_blocks']]}")
    return 0 if report["processing_allowed"] else 2


def cmd_run(args: argparse.Namespace) -> int:
    result = run_pipeline(
        args.description,
        args.output_dir,
        seed=args.seed,
        run_id=args.run_id,
        persist_db=not args.no_db,
        db_path=args.db_path,
        fresh_db=args.fresh_db,
    )
    _print_run_summary(result)
    print(f"[run] outputs: {result.output_dir}")
    if not args.no_db:
        print(f"[run] sqlite: {args.db_path}")
    return 0


def cmd_determinism(args: argparse.Namespace) -> int:
    report = verify_determinism(args.seed, args.output_dir)
    print(f"[determinism] consistent={report['consistent']} "
          f"report={args.output_dir / 'determinism_check.json'}")
    return 0 if report["consistent"] else 1


def _run_local_check(output_dir: Path, db_path: Path, block: str,
                     param: str, value: float, *, fresh_baseline_db: bool = True) -> dict:
    baseline = run_pipeline(
        DEFAULT_DESCRIPTION,
        output_dir,
        seed=DEFAULT_SEED,
        run_id="full-baseline",
        persist_db=True,
        db_path=db_path,
        fresh_db=fresh_baseline_db,
    )
    report = verify_local_recompute(
        baseline,
        output_dir=output_dir,
        db_path=db_path,
        target_block=block,
        parameter_name=param,
        new_value=value,
    )
    print(f"[local] consistent={report['consistent']} "
          f"first_divergent={report['boundary_comparison']['first_divergent_boundary_id']}")
    print(f"[local] report={output_dir / 'local_recompute_check.json'}")
    if "database" in report:
        for state in report["database"]["block_states"]:
            print(f"[local] block_state {state['block_id']} v{state['current_version']} "
                  f"{state['status']} hash={state['params_hash']}")
    return report


def cmd_local_check(args: argparse.Namespace) -> int:
    report = _run_local_check(
        Path(args.output_dir), Path(args.db_path),
        args.block, args.param, args.value,
    )
    return 0 if report["consistent"] else 1


def cmd_recompute(args: argparse.Namespace) -> int:
    report = _run_local_check(
        Path(args.output_dir), Path(args.db_path),
        args.block, args.param, args.value,
    )
    return 0 if report["consistent"] else 1


def cmd_all() -> int:
    output_dir = DEFAULT_OUTPUT_DIR
    db_path = DEFAULT_DB_PATH

    print("[all] 1/5 生成固定种子合成数据 ...")
    generate_fixture(DEFAULT_DATA_DIR, DEFAULT_SEED)

    print("[all] 2/5 运行暗角校正、分块映射与接缝归因 ...")
    baseline = run_pipeline(
        DEFAULT_DESCRIPTION,
        output_dir,
        seed=DEFAULT_SEED,
        run_id="full-baseline",
        persist_db=True,
        db_path=db_path,
        fresh_db=True,
    )
    _print_run_summary(baseline)

    print("[all] 3/5 固定整数种子重跑两次并核对 ...")
    determinism_report = verify_determinism(DEFAULT_SEED, output_dir)
    print(f"[all] determinism consistent={determinism_report['consistent']}")

    print("[all] 4/5 调整 B02 attenuation 并做局部/全量比对 ...")
    local_report = verify_local_recompute(
        baseline,
        output_dir=output_dir,
        db_path=db_path,
        target_block="B02",
        parameter_name="attenuation",
        new_value=0.14,
    )
    print(f"[all] local recompute consistent={local_report['consistent']} "
          f"first_divergent={local_report['boundary_comparison']['first_divergent_boundary_id']}")

    print("[all] 5/5 写入总体验收摘要 ...")
    flagged = [row for row in baseline.seam_records if row["flagged"]]
    summary = {
        "seed": DEFAULT_SEED,
        "data": {
            "preview": str(DEFAULT_DATA_DIR / "preview.png"),
            "gain": str(DEFAULT_DATA_DIR / "vignette_gain.npy"),
            "description": str(DEFAULT_DATA_DIR / "block_boundaries.json"),
        },
        "geometry": {
            "status": baseline.geometry["status"],
            "summary": baseline.geometry["summary"],
            "legal_block_ids": [block["block_id"] for block in baseline.geometry["legal_blocks"]],
            "invalid_blocks": baseline.geometry["invalid_blocks"],
            "invalid_boundaries": baseline.geometry["invalid_boundaries"],
            "topology_connected": baseline.geometry["topology_connected"],
        },
        "correction": baseline.correction_summary,
        "seams": {
            "total": len(baseline.seam_records),
            "flagged_boundary_ids": [row["boundary_id"] for row in flagged],
            "max_abs_delta": max(row["abs_mapped_delta"] for row in baseline.seam_records),
        },
        "attribution_truth": baseline.truth_score,
        "determinism": {
            "consistent": determinism_report["consistent"],
            "corrected_exact": determinism_report["corrected_luminance_exact"],
            "mapped_exact": determinism_report["mapped_luminance_exact"],
            "records_match": (
                determinism_report["boundary_seam_records_match"]
                and determinism_report["attribution_records_match"]
            ),
        },
        "local_recompute": {
            "consistent": local_report["consistent"],
            "target_block": local_report["target_block"],
            "parameter": local_report["parameter_name"],
            "old_value": local_report["old_value"],
            "new_value": local_report["new_value"],
            "recomputed_boundary_ids": local_report["recompute_scope"]["recomputed_boundary_ids"],
            "first_divergent_boundary_id": local_report["boundary_comparison"][
                "first_divergent_boundary_id"
            ],
        },
        "artifacts": {
            "output_dir": str(output_dir),
            "sqlite": str(db_path),
            "geometry_report": str(output_dir / "geometry_validation.json"),
            "corrected_frame": str(output_dir / "corrected_frame.png"),
            "boundary_seams": str(output_dir / "boundary_seams.csv"),
            "attribution_review": str(output_dir / "attribution_review.csv"),
            "determinism_report": str(output_dir / "determinism_check.json"),
            "local_recompute_report": str(output_dir / "local_recompute_check.json"),
        },
    }
    write_json(output_dir / "run_summary.json", summary)
    print(f"[all] summary: {output_dir / 'run_summary.json'}")

    success = (
        baseline.correction_summary["all_blocks_passed"]
        and baseline.truth_score["reviewed_misclassified"] == 0
        and determinism_report["consistent"]
        and local_report["consistent"]
    )
    print("[all] " + ("全部验收检查通过。" if success else "存在未通过检查，请查看报告。"))
    return 0 if success else 1


def _print_run_summary(result) -> None:
    print(f"[run] seed={result.seed} run_id={result.run_id}")
    print(f"[run] geometry={result.geometry['status']} "
          f"legal_blocks={result.geometry['summary']['legal_block_count']} "
          f"invalid_blocks={result.geometry['summary']['invalid_block_count']}")
    correction = result.correction_summary
    print(f"[run] correction all_passed={correction['all_blocks_passed']} "
          f"max_abs_deviation={correction['max_abs_block_center_deviation']:.6f} "
          f"tolerance={correction['tolerance']}")
    for seam in result.seam_records:
        flag = "FLAG" if seam["flagged"] else "ok"
        print(f"[run] {seam['boundary_id']}: delta={seam['mapped_delta_a_minus_b']:+.5f} "
              f"abs={seam['abs_mapped_delta']:.5f} threshold={seam['threshold']:.3f} {flag}")
    for review in result.attribution_records:
        print(f"[run] attribution {review['boundary_id']}: "
              f"initial={review['initial_cause']} reviewed={review['reviewed_cause']} "
              f"truth={review['ground_truth_cause']} match={review['review_truth_match']}")
    score = result.truth_score
    print(f"[run] truth score reviewed={score['reviewed_correct']}/{score['total_boundaries']} "
          f"misclassified={score['reviewed_misclassified']}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None or args.command == "all":
        return cmd_all()
    if args.command == "prepare":
        return cmd_prepare(args)
    if args.command == "validate":
        return cmd_validate(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "determinism":
        return cmd_determinism(args)
    if args.command == "local-check":
        return cmd_local_check(args)
    if args.command == "recompute":
        return cmd_recompute(args)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

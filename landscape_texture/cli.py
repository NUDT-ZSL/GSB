from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .errors import BusinessError, LandscapeTextureError
from .pipeline import generate_and_save_sample, run_full, run_incremental_comparison
from .schema import DEFAULT_COLOR_THRESHOLD, DEFAULT_DENSITY_THRESHOLD
from .storage import read_run, run_directory, verify_run


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _check_env(_args: argparse.Namespace) -> int:
    import PIL

    print(f"landscape_texture {__version__}")
    print(f"python {sys.version.split()[0]}")
    print(f"numpy {np.__version__}")
    print(f"Pillow {PIL.__version__}")
    print("offline dependencies OK")
    return 0


def _generate_sample(args: argparse.Namespace) -> int:
    sample = generate_and_save_sample(args.kind, args.output, seed=args.seed, scheme_id=args.scheme_id)
    payload = {
        "output": str(Path(args.output).resolve()),
        "scheme_id": sample["scheme_id"],
        "kind": sample["sample_kind"],
        "seed": sample["seed"],
        "block_grid": sample["block_grid"],
        "block_count": int(sample["block_grid"][0] * sample["block_grid"][1]),
        "vegetation_count": len(sample["vegetation"]),
        "camera_count": len(sample["cameras"]),
    }
    _print_json(payload)
    return 0


def _run(args: argparse.Namespace) -> int:
    result = run_full(
        args.sample,
        args.output,
        color_threshold=args.color_threshold,
        density_threshold=args.density_threshold,
        save=True,
        verify_after=args.verify,
    )
    report = result["report"]
    payload = {
        "run_dir": str(Path(args.output).resolve()),
        "scheme_id": result["sample"]["scheme_id"],
        "seed": result["sample"]["seed"],
        "block_count": result["condition_set"]["block_count"],
        "file_count": result["manifest"]["file_count"],
        "total_violations": report["total_violations"],
        "report_passed_thresholds": report["passed"],
        "views": [
            {
                "view_id": view["view_id"],
                "violation_count": view["violation_count"],
                "max_color_delta": view["max_color_delta"],
                "max_density_delta": view["max_density_delta"],
            }
            for view in report["views"]
        ],
    }
    if args.verify:
        payload["readback_verification"] = result.get("verification")
    _print_json(payload)
    return 0


def _incremental(args: argparse.Namespace) -> int:
    full_output = args.full_output or str(Path(args.output).with_name(Path(args.output).name + "_full"))
    outcome = run_incremental_comparison(
        args.base_run,
        args.modified_sample,
        args.output,
        full_output,
        color_threshold=args.color_threshold,
        density_threshold=args.density_threshold,
    )
    comparison = outcome["comparison"]
    payload = {
        "incremental_run": comparison["incremental_run"],
        "full_run": comparison["full_run"],
        "affected_block_ids": comparison["affected_block_ids"],
        "regenerated_block_count": comparison["regenerated_block_count"],
        "total_inconsistent_pixels": comparison["total_inconsistent_pixels"],
        "exact_match": comparison["exact_match"],
        "byte_identical_documents": comparison["byte_identical_documents"],
    }
    _print_json(payload)
    return 0 if comparison["exact_match"] else 4


def _readback(args: argparse.Namespace) -> int:
    run_dir = Path(args.run) if args.run else run_directory(args.runs_root, args.scheme_id, args.seed, args.run_name)
    bundle = read_run(run_dir, verify=False)
    verification = verify_run(run_dir, check_pixels=not args.manifest_only)
    payload = {
        "run_dir": str(run_dir.resolve()),
        "scheme_id": bundle["input_snapshot"].get("scheme_id"),
        "seed": bundle["input_snapshot"].get("seed"),
        "block_count": bundle["conditions"]["block_count"],
        "report_total_violations": bundle["consistency_report"].get("total_violations"),
        "verification": verification,
    }
    _print_json(payload)
    return 0 if verification["integrity_ok"] else 7


def _acceptance(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance

    report = run_acceptance(args.output)
    _print_json({"acceptance_report": str(Path(args.output) / "acceptance_report.json"), "passed": report["passed"]})
    return 0 if report["passed"] else 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="landscape-texture",
        description="离线园林纹理条件编码、潜变量生成、参数化解码与多视角重投影核验工具。",
    )
    parser.add_argument("--version", action="version", version=f"landscape-texture {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    sub = subparsers.add_parser("check-env", help="检查 Python、NumPy 与 Pillow 环境。")
    sub.set_defaults(func=_check_env)

    gen = subparsers.add_parser("generate-sample", help="生成固定种子园林场地样本。")
    gen.add_argument("--kind", choices=["regular", "occluder", "analytic"], default="regular")
    gen.add_argument("--output", required=True)
    gen.add_argument("--seed", type=int, default=20261208)
    gen.add_argument("--scheme-id", default=None)
    gen.set_defaults(func=_generate_sample)

    run = subparsers.add_parser("run", help="运行完整编码、生成、解码、重投影与审计。")
    run.add_argument("--sample", required=True)
    run.add_argument("--output", required=True)
    run.add_argument("--color-threshold", type=float, default=DEFAULT_COLOR_THRESHOLD)
    run.add_argument("--density-threshold", type=float, default=DEFAULT_DENSITY_THRESHOLD)
    run.add_argument("--verify", action=argparse.BooleanOptionalAction, default=True)
    run.set_defaults(func=_run)

    inc = subparsers.add_parser("incremental", help="局部植被修改后增量生成并与全量结果比对。")
    inc.add_argument("--base-run", required=True)
    inc.add_argument("--modified-sample", required=True)
    inc.add_argument("--output", required=True)
    inc.add_argument("--full-output", default=None)
    inc.add_argument("--color-threshold", type=float, default=DEFAULT_COLOR_THRESHOLD)
    inc.add_argument("--density-threshold", type=float, default=DEFAULT_DENSITY_THRESHOLD)
    inc.set_defaults(func=_incremental)

    read = subparsers.add_parser("readback", help="按运行目录或方案编号/种子回读并校验。")
    read.add_argument("--run", default=None)
    read.add_argument("--scheme-id", default=None)
    read.add_argument("--seed", type=int, default=None)
    read.add_argument("--runs-root", default="outputs/runs")
    read.add_argument("--run-name", default="base")
    read.add_argument("--manifest-only", action="store_true")
    read.set_defaults(func=_readback)

    acc = subparsers.add_parser("acceptance", help="运行完整验收脚本。")
    acc.add_argument("--output", default="outputs/acceptance")
    acc.set_defaults(func=_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as exc:
        print(f"业务错误 {exc.code}: {exc.message}", file=sys.stderr)
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2, sort_keys=True), file=sys.stderr)
        return 2
    except LandscapeTextureError as exc:
        print(f"管线错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

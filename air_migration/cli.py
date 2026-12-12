from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Paths
from .generator import generate_dataset
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="air-migration", description="多站空气监测分级迁移裁决管线")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成确定性多站 SQLite 数据集")
    generate_parser.add_argument("--root", default=".")
    generate_parser.add_argument("--data", default="data")
    generate_parser.add_argument("--seed", type=int, default=20261212)

    run_parser = subparsers.add_parser("run", help="加载数据并运行完整裁决与样本量估计")
    run_parser.add_argument("--root", default=".")
    run_parser.add_argument("--data", default="data")
    run_parser.add_argument("--out", default="artifacts/air_migration")
    run_parser.add_argument("--models", default=None)
    run_parser.add_argument("--registry", default=None)

    validate_parser = subparsers.add_parser("validate", help="校验产物与业务界限一致性")
    validate_parser.add_argument("--out", default="artifacts/air_migration")
    return parser


def paths_from_args(args: argparse.Namespace) -> Paths:
    root = Path(args.root).resolve()
    paths = Paths.from_root(root)
    data_path = Path(args.data)
    paths.data_dir = data_path if data_path.is_absolute() else root / data_path
    paths.db_path = paths.data_dir / "air_monitoring.sqlite3"
    output_path = Path(args.out)
    paths.output_dir = output_path if output_path.is_absolute() else root / output_path
    paths.model_dir = Path(args.models) if args.models else paths.output_dir / "models"
    if not paths.model_dir.is_absolute():
        paths.model_dir = root / paths.model_dir
    paths.prediction_dir = paths.output_dir / "predictions"
    paths.registry_path = Path(args.registry) if args.registry else paths.model_dir / "model_registry.sqlite3"
    if not paths.registry_path.is_absolute():
        paths.registry_path = root / paths.registry_path
    return paths


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        root = Path(args.root).resolve()
        data_dir = Path(args.data)
        if not data_dir.is_absolute():
            data_dir = root / data_dir
        manifest = generate_dataset(data_dir, seed=args.seed)
        print(json.dumps({"generated": True, "data_dir": str(data_dir), "targets": len(manifest["target_stations"])}, ensure_ascii=False))
        return 0

    if args.command == "run":
        paths = paths_from_args(args)
        summary = run_pipeline(paths)
        print(json.dumps({
            "summary": summary["output_files"]["summary"],
            "elapsed_seconds": summary["resource"]["elapsed_seconds"],
            "peak_rss_mib": summary["resource"]["peak_rss_mib"],
            "stations": [(item["station_id"], item["decision"]) for item in summary["stations"]],
        }, ensure_ascii=False, indent=2))
        return 0

    if args.command == "validate":
        from .acceptance import validate_output_dir

        result = validate_output_dir(Path(args.out))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("passed") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

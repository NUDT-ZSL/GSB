"""Command-line interface for the offline PQ retrieval kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .config import Config
from .errors import PQRetrievalError
from .evaluate import apply_thresholds
from .generator import generate_sample
from .io_utils import write_json
from .paths import REPO_ROOT
from .pipeline import run_pipeline, verify_determinism
from .store import compare_batches, load_batch


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str))


def _default_config_path() -> Path:
    return REPO_ROOT / "configs" / "default.json"


def _load_config(args: argparse.Namespace) -> Config:
    config_value = getattr(args, "config", None)
    config_path = Path(config_value) if config_value else _default_config_path()
    config = Config.from_json(config_path)
    if getattr(args, "batch_id", None):
        config.batch_id = args.batch_id
    if getattr(args, "recall_threshold", None) is not None:
        config.recall_threshold = float(args.recall_threshold)
    if getattr(args, "relative_error_threshold", None) is not None:
        config.relative_error_threshold = float(args.relative_error_threshold)
    return config.validate()


def _cmd_generate(args: argparse.Namespace) -> int:
    config = _load_config(args)
    sample = generate_sample(config)
    output_path = Path(args.out) if args.out else config.sample_path
    sample.save(output_path)
    _print_json(
        {
            "status": "ok",
            "sample_path": str(output_path),
            "manifest_path": str(output_path.with_suffix(".manifest.json")),
            "dimension": sample.dimension,
            "library_size": sample.library_size,
            "query_count": sample.query_count,
            "group_count": config.group_count,
            "generator_params": sample.generator_params,
            "truth_primary_ids": [
                sample.library_ids[int(index)] for index in sample.truth_primary_indices
            ],
        }
    )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    config = _load_config(args)
    result = run_pipeline(config, save=True)
    _print_json(
        {
            "status": "ok",
            "batch_dir": str(result.batch_dir),
            "sample": {
                "dimension": result.sample.dimension,
                "library_size": result.sample.library_size,
                "query_count": result.sample.query_count,
            },
            "quantization": {
                "segments": config.segments,
                "codebook_size": config.codebook_size,
                "segment_width": config.segment_width,
                "mean_reconstruction_error_sq": float(
                    result.quantization.reconstruction_errors_sq.mean()
                ),
                "max_reconstruction_error_sq": float(
                    result.quantization.reconstruction_errors_sq.max()
                ),
                "all_kmeans_converged": all(
                    segment.converged for segment in result.quantization.segment_codebooks
                ),
            },
            "index": result.index.statistics(),
            "conflict_audit": result.index.combo_conflict_audit(),
            "evaluation_summary": result.evaluation["summary"],
            "attribution_summary": result.attribution["summary"],
        }
    )
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    loaded = load_batch(args.batch, args.output_root or REPO_ROOT / "outputs")
    recall_threshold = (
        float(args.recall_threshold)
        if args.recall_threshold is not None
        else loaded.config.recall_threshold
    )
    error_threshold = (
        float(args.relative_error_threshold)
        if args.relative_error_threshold is not None
        else loaded.config.relative_error_threshold
    )
    before = {
        "recall_threshold": loaded.evaluation["thresholds"]["recall_threshold"],
        "relative_error_threshold": loaded.evaluation["thresholds"]["relative_error_threshold"],
        "over_tolerance_query_ids": loaded.evaluation["summary"]["over_tolerance_query_ids"],
    }
    recomputed = apply_thresholds(
        loaded.evaluation,
        recall_threshold=recall_threshold,
        relative_error_threshold=error_threshold,
    )
    output_path = loaded.batch_dir / "evaluation_threshold_recompute.json"
    write_json(
        output_path,
        {
            "batch_id": loaded.config.batch_id,
            "before_thresholds": before,
            "after_thresholds": {
                "recall_threshold": recall_threshold,
                "relative_error_threshold": error_threshold,
            },
            "recomputed_summary": recomputed["summary"],
            "over_tolerance_queries": recomputed["over_tolerance_queries"],
            "note": "仅从已持久化逐查询指标重算阈值判定，未重新生成样本、码本或编码。",
        },
    )
    _print_json(
        {
            "status": "ok",
            "output_path": str(output_path),
            "before": before,
            "after_summary": recomputed["summary"],
        }
    )
    return 0


def _cmd_load(args: argparse.Namespace) -> int:
    loaded = load_batch(args.batch, args.output_root or REPO_ROOT / "outputs")
    stats = loaded.index.statistics()
    audit = loaded.index.combo_conflict_audit()
    _print_json(
        {
            "status": "ok",
            "batch_id": loaded.config.batch_id,
            "batch_dir": str(loaded.batch_dir),
            "restored": {
                "codebooks_shape": list(loaded.quantization.codebooks.shape),
                "library_codes_shape": list(loaded.quantization.codes.shape),
                "query_codes_shape": list(loaded.query_quantization.codes.shape),
                "bucket_count": len(loaded.index.records),
                "bucket_statistics": stats,
                "combo_conflict_count": audit["conflict_count"],
            },
            "evaluation_summary": loaded.evaluation["summary"],
            "attribution_summary": loaded.attribution["summary"],
            "artifact_files": sorted(path.name for path in loaded.batch_dir.iterdir() if path.is_file()),
        }
    )
    return 0


def _cmd_compare_batches(args: argparse.Namespace) -> int:
    report = compare_batches(
        args.old,
        args.new,
        output_root=args.output_root or REPO_ROOT / "outputs",
        output_path=args.output,
    )
    _print_json(
        {
            "status": "ok",
            "output_path": report["output_path"],
            "old_batch_id": report["old_batch"]["batch_id"],
            "new_batch_id": report["new_batch"]["batch_id"],
            "sample_feature_identical": report["sample_feature_identical"],
            "common_item_count": report["common_item_count"],
            "code_id_changed_item_count": report["code_id_changed_item_count"],
            "group_changed_count": report["code_combo_or_bucket_group_changed_count"],
            "segment_code_change_counts": report["segment_code_change_counts"],
            "summary": report["summary"],
        }
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    config = _load_config(args)
    report = verify_determinism(config)
    _print_json({"status": report["status"], "report_path": report["report_path"], "checks": report["checks"], "summary": report["evaluation_summary"]})
    return 0 if report["status"] == "passed" else 3


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        help="JSON 配置路径，默认 configs/default.json",
        default=argparse.SUPPRESS,
    )

    parser = argparse.ArgumentParser(
        prog="run_retrieval.py",
        description="离线分段乘积量化倒排近似检索内核",
        parents=[common],
    )
    subparsers = parser.add_subparsers(dest="command", required=False)

    generate = subparsers.add_parser("generate", help="生成本地确定性样本", parents=[common])
    generate.add_argument("--out", help="样本 NPZ 输出路径")
    generate.set_defaults(func=_cmd_generate)

    run = subparsers.add_parser("run", help="生成样本并运行完整检索、评估、归因与持久化", parents=[common])
    run.add_argument("--batch-id", help="覆盖配置中的取件批次 ID")
    run.add_argument("--recall-threshold", type=float, help="覆盖召回阈值")
    run.add_argument("--relative-error-threshold", type=float, help="覆盖距离相对误差阈值")
    run.set_defaults(func=_cmd_run)

    compare = subparsers.add_parser("compare", help="基于已持久化指标重算阈值判定", parents=[common])
    compare.add_argument("--batch", required=True, help="批次 ID 或批次目录")
    compare.add_argument("--output-root", help="输出根目录，默认 outputs")
    compare.add_argument("--recall-threshold", type=float)
    compare.add_argument("--relative-error-threshold", type=float)
    compare.set_defaults(func=_cmd_compare)

    load = subparsers.add_parser("load", help="载入批次并还原码本与桶分布", parents=[common])
    load.add_argument("--batch", required=True)
    load.add_argument("--output-root", help="输出根目录，默认 outputs")
    load.set_defaults(func=_cmd_load)

    compare_batches_parser = subparsers.add_parser(
        "compare-batches",
        help="对比两个批次的码字与分组变化",
        parents=[common],
    )
    compare_batches_parser.add_argument("--old", required=True)
    compare_batches_parser.add_argument("--new", required=True)
    compare_batches_parser.add_argument("--output-root", help="输出根目录，默认 outputs")
    compare_batches_parser.add_argument("--output", help="对比报告输出路径")
    compare_batches_parser.set_defaults(func=_cmd_compare_batches)

    verify = subparsers.add_parser(
        "verify",
        help="固定种子重跑并核对确定性与重载一致性",
        parents=[common],
    )
    verify.set_defaults(func=_cmd_verify)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args.command = "run"
        return _cmd_run(args)
    try:
        return int(args.func(args))
    except PQRetrievalError as exc:
        _print_json({"status": "error", **exc.to_dict()})
        return 2
    except FileNotFoundError as exc:
        _print_json({"status": "error", "business_code": "E_FILE_NOT_FOUND", "message": str(exc)})
        return 2

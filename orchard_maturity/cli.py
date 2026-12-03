"""命令行入口：run / experiment / verify / query / list-runs / all。"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from typing import Any, Sequence

from . import __version__
from .acceptance import format_acceptance_report, run_acceptance
from .config import load_config
from .data import prepare_dataset
from .errors import BusinessError, UnknownPipelineError
from .experiment import format_matrix_table, run_experiment
from .pipeline import execute_pipeline, write_dataset_artifacts
from .storage import (
    ARTIFACT_FILES,
    ResultStore,
    load_artifact,
    make_run_id,
)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="自定义配置 JSON 路径（缺省使用 config.default.json）")
    parser.add_argument("--results-dir", help="结果根目录（覆盖 output.results_dir）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="果园果实分块成熟度半监督判定：图传播 + 伪标签 + 对照实验 + 可追溯结果",
    )
    parser.add_argument("--version", action="version", version=f"orchard-maturity {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="运行单次完整流程并写入结果目录")
    _add_common(p_run)
    p_run.add_argument("--seed-ratio", type=float, help="覆盖 seeds.ratio")
    p_run.add_argument("--prop-max-iter", type=int, help="覆盖 propagation.max_iter（传播轮次上限）")
    p_run.add_argument("--rounds", type=int, help="覆盖 pseudo.rounds（伪标签采纳轮次）")
    p_run.add_argument("--generator-seed", type=int, help="覆盖 generator.seed")

    p_exp = sub.add_parser("experiment", help="运行种子比例 × 传播轮次对照实验")
    _add_common(p_exp)

    p_verify = sub.add_parser("verify", help="用内嵌真值执行验收自检")
    _add_common(p_verify)

    p_query = sub.add_parser("query", help="按运行轮次/种子比例/运行 ID 回查结果")
    p_query.add_argument("--results-dir", help="结果根目录（缺省 results）")
    p_query.add_argument("--run-id", help="索引中的 run_id（业务运行或实验配置）")
    p_query.add_argument("--experiment-id", help="实验 ID")
    p_query.add_argument("--seed-ratio", type=float, help="种子比例，如 0.05")
    p_query.add_argument("--prop-rounds", type=int, help="传播最大轮次，如 60")
    p_query.add_argument("--round", type=int, help="采纳轮次（adoption_round_N）")
    p_query.add_argument(
        "--artifact",
        choices=sorted(ARTIFACT_FILES.keys()),
        default="adoption",
        help="回查的产物类型，默认 adoption 采纳/剔除清单",
    )

    p_list = sub.add_parser("list-runs", help="列出索引中的全部运行记录")
    p_list.add_argument("--results-dir", help="结果根目录")

    p_all = sub.add_parser("all", help="依次运行 run、experiment、verify（默认命令）")
    _add_common(p_all)

    return parser


def _config_from_args(args: argparse.Namespace) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    if getattr(args, "results_dir", None):
        overrides["output"] = {"results_dir": args.results_dir}
    if getattr(args, "seed_ratio", None) is not None:
        overrides.setdefault("seeds", {})["ratio"] = args.seed_ratio
    if getattr(args, "prop_max_iter", None) is not None:
        overrides.setdefault("propagation", {})["max_iter"] = args.prop_max_iter
    if getattr(args, "rounds", None) is not None:
        overrides.setdefault("pseudo", {})["rounds"] = args.rounds
    if getattr(args, "generator_seed", None) is not None:
        overrides.setdefault("generator", {})["seed"] = args.generator_seed
    return load_config(getattr(args, "config", None), overrides or None)


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    store = ResultStore(cfg["output"]["results_dir"])
    cleaned = prepare_dataset(cfg)
    write_dataset_artifacts(cleaned, cfg, store.data_dir)

    run_id = make_run_id("run")
    run_dir = store.runs_dir / run_id
    outcome = execute_pipeline(cleaned, cfg, artifact_dir=run_dir, run_id=run_id)

    store.add_index_record({
        "kind": "business_run",
        "run_id": run_id,
        "dir": str(run_dir),
        "seed_ratio": float(cfg["seeds"]["ratio"]),
        "prop_rounds": int(cfg["propagation"]["max_iter"]),
        "pseudo_rounds": int(cfg["pseudo"]["rounds"]),
        "generator_seed": int(cfg["generator"]["seed"]),
        "n_chunks_cleaned": cleaned.n_samples,
        "removed_illegal": len(cleaned.removed_rows),
        "seed_count": int(outcome.seed_idx.shape[0]),
        "accepted_pseudo_total": outcome.accepted_count,
        "converged": outcome.prop.converged,
        "convergence_round": outcome.prop.convergence_round,
        "review_total": len(outcome.review_items),
    })

    print(json.dumps({
        "ok": True,
        "command": "run",
        "run_id": run_id,
        "run_dir": str(run_dir.resolve()),
        "data_dir": str(store.data_dir.resolve()),
        "cleaned_chunks": cleaned.n_samples,
        "removed_illegal_rows": len(cleaned.removed_rows),
        "seed_count": int(outcome.seed_idx.shape[0]),
        "propagation": {
            "converged": outcome.prop.converged,
            "convergence_round": outcome.prop.convergence_round,
            "iterations_run": outcome.prop.iterations_run,
            "unconverged_chunks": len(outcome.prop.unconverged_chunk_ids),
        },
        "adoption": [
            {"round": rp["round"], **rp["round_summary"]} for rp in outcome.rounds
        ],
        "review_priority_top5": [
            {"rank": item["review_priority_rank"], "chunk_id": item["chunk_id"],
             "pred_class_cn": item["pred_class_cn"], "boundary_type_cn": item["boundary_type_cn"],
             "confidence": item["confidence"]}
            for item in outcome.review_items[:5]
        ],
        "summary": {
            "class_counts": [
                {"class_cn": c["class_cn"], "count": c["count"],
                 "ci": c["ci"]["ci_low"], "ci_high": c["ci"]["ci_high"],
                 "reliable": c["reliable"]}
                for c in outcome.summary["class_counts"]
            ],
            "review_total": outcome.summary["review_total"],
            "unreliable_classes": outcome.summary["unreliable_classes"],
        },
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_experiment(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    store = ResultStore(cfg["output"]["results_dir"])
    matrix = run_experiment(cfg, store)
    print(format_matrix_table(matrix))
    print()
    print(json.dumps({
        "ok": True,
        "command": "experiment",
        "experiment_id": matrix["experiment_id"],
        "matrix_path": str((store.experiments_dir / matrix["experiment_id"] / "experiment_matrix.json").resolve()),
        "config_count": len(matrix["configs"]),
        "hurt_config_count": matrix["hurt_config_count"],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    store = ResultStore(cfg["output"]["results_dir"])
    report = run_acceptance(cfg, store)
    print(format_acceptance_report(report))
    print()
    print(json.dumps({
        "ok": report["all_passed"],
        "command": "verify",
        "report_path": str((store.acceptance_dir / "acceptance_report.json").resolve()),
        "headline_metrics": report["headline_metrics"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["all_passed"] else 20


def cmd_query(args: argparse.Namespace) -> int:
    results_dir = None
    if getattr(args, "config", None):
        cfg = load_config(args.config)
        results_dir = cfg["output"]["results_dir"]
    results_dir = getattr(args, "results_dir", None) or results_dir
    store = ResultStore(results_dir or "results")

    record, run_dir = store.resolve_run_dir(
        run_id=args.run_id,
        seed_ratio=args.seed_ratio,
        prop_rounds=args.prop_rounds,
        experiment_id=args.experiment_id,
    )
    artifact = load_artifact(run_dir, args.artifact, round_no=args.round)
    payload = {
        "ok": True,
        "query": {
            "run_id": args.run_id or record.get("run_id"),
            "experiment_id": args.experiment_id or record.get("experiment_id"),
            "seed_ratio": args.seed_ratio if args.seed_ratio is not None else record.get("seed_ratio"),
            "prop_rounds": args.prop_rounds if args.prop_rounds is not None else record.get("prop_rounds"),
            "round": args.round,
            "artifact": args.artifact,
        },
        "matched_record": {
            "kind": record.get("kind"),
            "run_id": record.get("run_id"),
            "dir": record.get("dir"),
            "indexed_at": record.get("indexed_at"),
        },
        "data": artifact,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_list_runs(args: argparse.Namespace) -> int:
    store = ResultStore(getattr(args, "results_dir", None) or "results")
    records = store.records
    table = []
    for rec in records:
        table.append({
            "kind": rec.get("kind"),
            "run_id": rec.get("run_id"),
            "experiment_id": rec.get("experiment_id"),
            "seed_ratio": rec.get("seed_ratio"),
            "prop_rounds": rec.get("prop_rounds"),
            "accepted": rec.get("accepted_pseudo_total", rec.get("accepted_pseudo_total")),
            "gain": rec.get("accuracy_gain"),
            "hurt": rec.get("pseudo_hurts"),
            "indexed_at": rec.get("indexed_at"),
            "dir": rec.get("dir"),
        })
    print(json.dumps({"ok": True, "count": len(table), "records": table},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    rc_run = cmd_run(args)
    if rc_run != 0:
        return rc_run
    rc_exp = cmd_experiment(args)
    if rc_exp != 0:
        return rc_exp
    rc_verify = cmd_verify(args)
    return rc_verify


def emit_error(exc: BusinessError) -> int:
    print(json.dumps(exc.to_payload(), ensure_ascii=False, indent=2), file=sys.stderr)
    return exc.exit_code


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["all", *(argv or [])])
        args.command = "all"

    handlers = {
        "run": cmd_run,
        "experiment": cmd_experiment,
        "verify": cmd_verify,
        "query": cmd_query,
        "list-runs": cmd_list_runs,
        "all": cmd_all,
    }
    try:
        return handlers[args.command](args)
    except BusinessError as exc:
        return emit_error(exc)
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，保证 JSON 错误契约
        if __import__("os").environ.get("ORCHARD_DEBUG") == "1":
            traceback.print_exc()
        wrapped = UnknownPipelineError(
            f"流程内部错误: {type(exc).__name__}: {exc}",
            details={"error_type": type(exc).__name__},
        )
        return emit_error(wrapped)

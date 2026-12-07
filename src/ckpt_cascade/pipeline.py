"""端到端编排：配置 + 三版本块 -> 账目、证据、比对、调度、SQLite 与 JSON 报告。"""

from __future__ import annotations

import hashlib
import json
import platform
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .aggregate import (
    backfill_preservation_check,
    bitmap_byte_check,
    build_count_evidence,
    build_level_accounts,
    build_row_paths,
    sweep_invariance_check,
)
from .batching import run_batch_sweeps
from .cascade import run_cascade
from .generator import RawJob, generate_raw_job, write_job_bundle
from .predicates import build_registry, make_drop_backfill_predicate, order_chain
from .reference import compare_oracle_counts, compare_paths, recompute_row_by_row
from .schema_catalog import SchemaCatalog, load_raw_blocks
from .scheduler import InventoryItem, build_stage_plan, run_plan
from .storage import Storage, ensure_db_dir_writable


def repo_root() -> Path:
    """定位仓库根目录（含 schemas/ 与 configs/），兼容从任意 CWD 调用。"""
    env_root = Path(__file__).resolve().parents[2]
    candidates = [Path.cwd(), env_root, Path(__file__).resolve().parents[1]]
    for candidate in candidates:
        if (candidate / "schemas" / "table_v1.json").exists():
            return candidate
    return Path.cwd()


def resolve_path(value: str | Path | None, root: Path) -> Path:
    if value is None:
        return root
    path = Path(value)
    return path if path.is_absolute() else root / path


def load_config(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def config_sha256(config: dict[str, Any]) -> str:
    blob = json.dumps(config, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


@dataclass
class PipelineResult:
    report: dict[str, Any]
    run_id: str
    db_path: Path | None
    ok: bool
    raw_job: RawJob | None = None
    storage: Storage | None = None
    schedule_reports: list[Any] = field(default_factory=list)

    def close(self) -> None:
        if self.storage is not None:
            self.storage.close()


def _load_job_from_paths(blocks_path: Path, expectations_path: Path | None,
                         config: dict[str, Any], schema_dir: Path) -> RawJob:
    payload = load_raw_blocks(blocks_path)
    raw_blocks = payload["blocks"]
    seed = int(payload.get("seed", config.get("seed", 0)))
    if expectations_path is not None and expectations_path.exists():
        expectations = json.loads(expectations_path.read_text(encoding="utf-8"))
    else:
        rows = {block["block_id"]: block.get("expect", []) for block in raw_blocks}
        counts: dict[str, int] = {}
        for block in raw_blocks:
            key = f"{block['train_id']}|{block['stage']}"
            counts[key] = counts.get(key, 0) + sum(1 for item in block.get("expect", []) if item.get("abnormal"))
        from .scheduler import expected_schedule_oracle

        expectations = {
            "format": "gsb-expectations/1",
            "seed": seed,
            "counts_by_train_stage": counts,
            "rows": rows,
            "schedule": expected_schedule_oracle(config.get("scheduling", {})),
        }
    return RawJob(seed=seed, raw_blocks=raw_blocks, expectations=expectations)


def run_pipeline(
    config: dict[str, Any],
    *,
    root: str | Path | None = None,
    db_path: str | Path | None = None,
    report_path: str | Path | None = None,
    raw_job: RawJob | None = None,
    blocks_path: str | Path | None = None,
    expectations_path: str | Path | None = None,
    write_generated: bool = True,
    persist: bool = True,
    run_schedule: bool = True,
    run_id: str | None = None,
) -> PipelineResult:
    root = Path(root) if root else repo_root()
    job_id = str(config.get("job_id", "GSB-JOB"))
    seed = int(config.get("seed", 0))
    schema_dir = resolve_path(config.get("schema_dir", "schemas"), root)
    db_file = resolve_path(db_path or config.get("db_path", "data/gsb_ledger.db"), root)
    report_file = resolve_path(
        report_path or config.get("report_path", "reports/latest_report.json"), root
    )
    batch_sizes = config.get("batch_sizes", [64])
    item_ranges = config.get("item_ranges", {})
    started_at = datetime.now(timezone.utc)
    run_id = run_id or f"{job_id}-{started_at.strftime('%Y%m%dT%H%M%S')}"
    cfg_sha = config_sha256(config)

    if raw_job is None:
        if blocks_path is not None:
            raw_job = _load_job_from_paths(
                resolve_path(blocks_path, root),
                resolve_path(expectations_path, root) if expectations_path else None,
                config,
                schema_dir,
            )
        else:
            raw_job = generate_raw_job(config, schema_dir, seed=seed)
            if write_generated:
                generated_dir = resolve_path(config.get("generated_dir", f"data/{job_id}"), root)
                write_job_bundle(raw_job, generated_dir)

    catalog = SchemaCatalog.load(schema_dir)
    blocks = catalog.normalize_all(raw_job.raw_blocks)
    schema_diff = catalog.schema_diff_records()
    provenance = catalog.field_provenance(raw_job.raw_blocks)

    registry = build_registry(item_ranges)
    chain = order_chain(config.get("predicates", []), registry)
    ordered_level_ids = [predicate.id for predicate in chain]
    est_by_id = {
        entry["id"]: entry for entry in config.get("predicates", []) if "id" in entry
    }

    cascades = {block.block_id: run_cascade(block, chain) for block in blocks}
    predicates_by_id = {predicate.id: predicate for predicate in chain}
    level_accounts = build_level_accounts(blocks, cascades, chain, est_by_id, predicates_by_id)
    sweeps = run_batch_sweeps(blocks, batch_sizes, chain, job_id=job_id)
    all_batches = [batch.to_dict() for sweep in sweeps for batch in sweep.batches]

    reference = recompute_row_by_row(
        blocks, ordered_level_ids, item_ranges, raw_job.expectations.get("counts_by_train_stage", {})
    )
    row_paths = build_row_paths(blocks, cascades)
    count_rows, vector_counts = build_count_evidence(
        blocks, cascades, sweeps, reference, raw_job.expectations, row_paths
    )
    comparison = compare_paths(
        blocks=blocks,
        sweeps=sweeps,
        reference=reference,
        ordered_level_ids=ordered_level_ids,
        vector_counts=vector_counts,
    )
    oracle_diffs = compare_oracle_counts(vector_counts, raw_job.expectations)
    bf_check = backfill_preservation_check(blocks, row_paths, raw_job.expectations)
    invariance = sweep_invariance_check(sweeps, blocks, cascades)
    byte_check = bitmap_byte_check(cascades)

    empirical_selectivity = []
    for predicate in chain:
        true_total = false_total = unknown_total = n_total = 0
        for block in blocks:
            true_count, false_count, unknown_count = predicate.standalone_matches(block)
            true_total += true_count
            false_total += false_count
            unknown_total += unknown_count
            n_total += block.n
        empirical_selectivity.append(
            {
                "level_id": predicate.id,
                "label": predicate.label,
                "estimated_selectivity": predicate.estimated_selectivity(),
                "estimated_ref_rows": predicate.estimated_ref_rows,
                "estimated_match_rows": predicate.estimated_match_rows,
                "empirical_true": true_total,
                "empirical_false": false_total,
                "empirical_unknown": unknown_total,
                "empirical_selectivity": round(true_total / n_total, 6) if n_total else 0.0,
            }
        )

    schedule_reports: list[Any] = []
    storage: Storage | None = None
    db_writable = False
    if persist:
        ensure_db_dir_writable(db_file)
        db_writable = True
        storage = Storage(db_file)
        storage.start_run(run_id, job_id, seed, cfg_sha)
        storage.insert_schema_maps(run_id, job_id, provenance)
        storage.insert_schema_diff(run_id, schema_diff)
        storage.insert_level_accounts(run_id, job_id, level_accounts)
        storage.insert_batches(run_id, job_id, all_batches)
        storage.insert_count_evidence(run_id, job_id, count_rows)
        storage.insert_row_paths(run_id, job_id, row_paths)
        diff_records = list(comparison.count_diffs) + list(comparison.bitmap_diffs)
        storage.insert_comparison(run_id, job_id, diff_records)

    if run_schedule:
        scheduling_config = config.get("scheduling", {})
        inventory = [InventoryItem.from_block(block) for block in blocks]
        block_count_map = {
            block.block_id: int(cascades[block.block_id].final_sel.sum()) for block in blocks
        }
        for plan_seq, p_value in enumerate(scheduling_config.get("partition_counts", [8])):
            plan = build_stage_plan(job_id, inventory, int(p_value))
            if storage is not None:
                storage.record_plan(
                    run_id=run_id, job_id=job_id, partition_count=int(p_value),
                    plan_seq=plan_seq, plan_dict=plan.to_dict(),
                )
            shard_summary: dict[tuple[int, str], dict[str, Any]] = {}
            for shard in plan.shards:
                shard_count = sum(block_count_map[block_id] for block_id in shard.block_ids)
                for stage_name in ("normalize", "cascade", "aggregate"):
                    shard_summary[(shard.partition, stage_name)] = {
                        "block_ids": shard.block_ids,
                        "row_count": shard.row_count,
                        "anomaly_count": shard_count,
                    }
            report = run_plan(
                plan,
                scheduling_config.get("failure_events", []),
                max_retries=int(scheduling_config.get("max_retries", 3)),
                ledger=storage,
                run_id=run_id,
                resume=False,
                shard_summary=shard_summary,
            )
            schedule_reports.append(report)

    schedule_ok = all(report.final_status == "success" for report in schedule_reports)
    ok = (
        comparison.matched
        and not oracle_diffs
        and bf_check["ok"]
        and invariance["ok"]
        and byte_check["ok"]
        and schedule_ok
    )

    finished_at = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "run_id": run_id,
        "job_id": job_id,
        "tool_version": __version__,
        "seed": seed,
        "config_sha256": cfg_sha,
        "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "finished_at": finished_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(),
            "db_path": str(db_file),
            "db_dir_writable": db_writable if persist else None,
        },
        "schema_versions": [row["schema_version"] for row in catalog.versions.values()],
        "schema_diff": schema_diff,
        "field_provenance_count": len(provenance),
        "field_provenance": provenance,
        "blocks": [
            {
                "block_id": block.block_id,
                "train_id": block.train_id,
                "stage": block.stage,
                "stage_label": block.stage_label,
                "schema_version": block.schema_version,
                "row_count": block.n,
                "segments": block.segments,
            }
            for block in blocks
        ],
        "selectivity_order": empirical_selectivity,
        "level_accounts": level_accounts,
        "batch_sweeps": [
            {
                "batch_size": sweep.batch_size,
                "status_counts": sweep.status_counts(),
                "batches": [batch.to_dict() for batch in sweep.batches],
            }
            for sweep in sweeps
        ],
        "counts": count_rows,
        "row_paths": row_paths,
        "comparison": comparison.to_dict(),
        "oracle_diffs": oracle_diffs,
        "backfill_preservation": bf_check,
        "sweep_invariance": invariance,
        "bitmap_byte_check": byte_check,
        "schedule": [report.to_dict() for report in schedule_reports],
        "expectations_schedule": raw_job.expectations.get("schedule"),
        "overall_ok": ok,
    }

    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if storage is not None:
        storage.finish_run(run_id, "success" if ok else "mismatch", report)

    return PipelineResult(
        report=report,
        run_id=run_id,
        db_path=db_file if persist else None,
        ok=ok,
        raw_job=raw_job,
        storage=storage,
        schedule_reports=schedule_reports,
    )


def run_mutation_drill(config: dict[str, Any], *, root: str | Path | None = None,
                       raw_job: RawJob | None = None) -> dict[str, Any]:
    """故障注入演练：在 L_SOURCE 级强制清除补传行位，验证差异定位能力。"""
    root = Path(root) if root else repo_root()
    schema_dir = resolve_path(config.get("schema_dir", "schemas"), root)
    if raw_job is None:
        raw_job = generate_raw_job(config, schema_dir, seed=int(config.get("seed", 0)))
    catalog = SchemaCatalog.load(schema_dir)
    blocks = catalog.normalize_all(raw_job.raw_blocks)
    registry = build_registry(config.get("item_ranges", {}))
    chain = order_chain(config.get("predicates", []), registry)
    mutated_chain = [
        make_drop_backfill_predicate(predicate) if predicate.id == "L_SOURCE" else predicate
        for predicate in chain
    ]
    sweeps_bug = run_batch_sweeps(blocks, config.get("batch_sizes", [64]), mutated_chain,
                                  job_id=f"{config.get('job_id','GSB')}-MUT")
    bug_counts: dict[tuple[str, str], int] = {}
    hit_map_all: dict[str, list[int]] = {}
    for sweep in sweeps_bug:
        for block_id, ids in sweep.hit_ids_by_block().items():
            hit_map_all.setdefault(block_id, ids)
    block_by_id = {block.block_id: block for block in blocks}
    for block_id, ids in hit_map_all.items():
        block = block_by_id[block_id]
        bug_counts[block.key()] = bug_counts.get(block.key(), 0) + len(ids)

    reference = recompute_row_by_row(
        blocks, [predicate.id for predicate in chain], config.get("item_ranges", {}),
        raw_job.expectations.get("counts_by_train_stage", {}),
    )
    diff = compare_paths(
        blocks=blocks,
        sweeps=sweeps_bug,
        reference=reference,
        ordered_level_ids=[predicate.id for predicate in chain],
        vector_counts=bug_counts,
    )
    first = diff.first_mismatch or {}
    injected_rows_are_backfill = True
    if first:
        block = block_by_id[first["block_id"]]
        start = first["row_start"]
        for local_row in first.get("vector_only_local_rows", []) + first.get("reference_only_local_rows", []):
            global_row = start + local_row
            if global_row < block.n and not bool(block.cols["is_backfill"][global_row]):
                injected_rows_are_backfill = False
    return {
        "injected_level": "L_SOURCE",
        "matched": diff.matched,
        "diff_count": len(diff.count_diffs) + len(diff.bitmap_diffs),
        "first_mismatch": first,
        "first_level_id": first.get("level_id"),
        "first_batch_id": first.get("batch_id"),
        "mismatch_rows_are_backfill": injected_rows_are_backfill if first else None,
        "buggy_counts": {f"{train}|{stage}": count for (train, stage), count in sorted(bug_counts.items())},
        "reference_counts": {f"{train}|{stage}": count for (train, stage), count in sorted(reference.counts.items())},
    }

"""管线编排：生成 -> 校验 -> 装箱 -> 位置/掩码 -> 前向比对 -> 落盘/快照。"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import errors as ec
from .config import Config
from .forward import features_for_sample, tiny_forward
from .mask import build_block_diagonal_mask, check_block_mask
from .packing import PackingResult, pack_samples
from .positions import (
    build_global_indices,
    build_reset_position_ids,
    check_position_sequence,
)
from .reference import (
    SegmentComparison,
    build_all_references,
    compare_packed_batches,
)
from .samples import (
    Manifest,
    ValidationResult,
    generate_manifest,
    illegal_probe_entries,
    validate_budgets,
    validate_entries,
)
from .snapshot import BatchArrayData, write_snapshot


def canonical_dumps(payload: Any) -> str:
    return json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


@dataclass
class PipelineBundle:
    config: Config
    packing: PackingResult
    validation: ValidationResult | None
    manifest: Manifest | None
    batch_arrays: dict[str, BatchArrayData]
    batch_outputs: dict[str, np.ndarray]
    comparisons: list[SegmentComparison]
    consistency_summary: dict[str, Any]
    report: dict[str, Any]
    budget_problems: list[dict[str, Any]] = field(default_factory=list)


def execute_pipeline(
    config: Config,
    samples: list,
    budgets: list,
    *,
    validation: ValidationResult | None = None,
    manifest: Manifest | None = None,
    budget_problems: list[dict[str, Any]] | None = None,
) -> PipelineBundle:
    """纯计算管线：相同输入必然得到相同结果（无时间/随机副作用）。"""
    config.validate()
    packing = pack_samples(samples, budgets, config)
    references = build_all_references(samples, config)

    batch_arrays: dict[str, BatchArrayData] = {}
    batch_positions: dict[str, np.ndarray] = {}
    batch_masks: dict[str, np.ndarray] = {}
    batch_outputs: dict[str, np.ndarray] = {}
    position_checks: dict[str, dict[str, Any]] = {}
    mask_checks: dict[str, dict[str, Any]] = {}

    for batch in packing.batches:
        batch_id = batch.budget.batch_id
        lengths = [segment.length for segment in batch.segments]
        position_ids = build_reset_position_ids(lengths)
        global_indices = build_global_indices(int(position_ids.shape[0]))
        mask = build_block_diagonal_mask(lengths)
        position_check = check_position_sequence(lengths, position_ids)
        mask_check = check_block_mask(lengths, mask)
        position_checks[batch_id] = position_check
        mask_checks[batch_id] = mask_check

        if batch.segments:
            features = np.concatenate(
                [
                    features_for_sample(packing.samples_by_id[seg.sample_id], config)
                    for seg in batch.segments
                ],
                axis=0,
            )
            output, _ = tiny_forward(features, position_ids, mask)
        else:
            output = np.zeros((0, config.model_dim), dtype=np.float64)

        batch_arrays[batch_id] = BatchArrayData(
            batch_id=batch_id,
            position_ids=position_ids,
            global_indices=global_indices,
            mask=mask,
            position_check=position_check,
            mask_check=mask_check,
        )
        batch_positions[batch_id] = position_ids
        batch_masks[batch_id] = mask
        batch_outputs[batch_id] = output

    comparisons, consistency_summary = compare_packed_batches(
        packing,
        batch_positions,
        batch_masks,
        batch_outputs,
        references,
        config,
    )

    position_struct_ok = all(
        check["all_reset_contiguous"] for check in position_checks.values()
    )
    mask_struct_ok = all(
        check["all_blocks_lower_triangular"]
        and check["all_off_block_invisible"]
        and check["full_matrix_matches_truth"]
        for check in mask_checks.values()
    )
    structural_ok = position_struct_ok and mask_struct_ok
    coverage = packing.coverage_check()

    if not consistency_summary["all_match"]:
        first = consistency_summary["first_divergence"] or {}
        outcome_code = int(first.get("code", ec.E_DIFF))
        outcome_name = first.get("code_name", ec.code_name(ec.E_DIFF))
    elif not structural_ok:
        outcome_code = ec.E_DIFF_MASK
        outcome_name = ec.code_name(ec.E_DIFF_MASK)
    elif not coverage["covers_all_valid"] or not coverage["lists_disjoint"]:
        outcome_code = ec.E_DIFF_METADATA
        outcome_name = ec.code_name(ec.E_DIFF_METADATA)
    else:
        outcome_code = ec.OK
        outcome_name = ec.code_name(ec.OK)

    ratio_overview = _ratio_overview(packing, config)
    report = {
        "schema": "loanpack.run_report/v1",
        "version_id": config.version_id,
        "config_digest": config.digest(),
        "seed": config.seed,
        "outcome_code": outcome_code,
        "outcome_name": outcome_name,
        "structural_checks_ok": structural_ok,
        "ratio_overview": ratio_overview,
        "config": config.to_dict(),
        "input_validation": validation.to_report_dict() if validation else None,
        "budget_validation": budget_problems or [],
        "packing": packing.to_report_dict(config),
        "position_checks": position_checks,
        "mask_checks": mask_checks,
        "consistency": {
            **consistency_summary,
            "records": [record.to_dict() for record in comparisons],
        },
    }

    return PipelineBundle(
        config=config,
        packing=packing,
        validation=validation,
        manifest=manifest,
        batch_arrays=batch_arrays,
        batch_outputs=batch_outputs,
        comparisons=comparisons,
        consistency_summary=consistency_summary,
        report=report,
        budget_problems=budget_problems or [],
    )


def _ratio_overview(packing: PackingResult, config: Config) -> dict[str, Any]:
    count_totals = {tt: 0 for tt in config.task_types}
    token_totals = {tt: 0 for tt in config.task_types}
    for batch in packing.batches:
        for seg in batch.segments:
            count_totals[seg.task_type] = count_totals.get(seg.task_type, 0) + 1
            token_totals[seg.task_type] = token_totals.get(seg.task_type, 0) + seg.length
    total_segments = sum(count_totals.values()) or 1
    total_tokens = sum(token_totals.values()) or 1
    return {
        "target_ratio": dict(config.target_ratio),
        "placed_segment_count_by_type": count_totals,
        "placed_token_by_type": token_totals,
        "achieved_count_ratio": {
            tt: round(count_totals.get(tt, 0) / total_segments, 6)
            for tt in config.task_types
        },
        "achieved_token_ratio": {
            tt: round(token_totals.get(tt, 0) / total_tokens, 6)
            for tt in config.task_types
        },
    }


def run_to_disk(
    config: Config,
    out_dir: str | Path,
    db_path: str | Path | None = None,
    *,
    write_sqlite: bool = True,
) -> PipelineBundle:
    """生成确定性输入、执行全管线并写出全部 JSON/掩码/SQLite 产物。"""
    out = Path(out_dir)
    masks_dir = out / "masks"
    masks_dir.mkdir(parents=True, exist_ok=True)

    manifest = generate_manifest(config)
    raw_entries = manifest.samples_as_raw_entries()
    if config.include_illegal_probes:
        raw_entries = raw_entries + illegal_probe_entries()
    validation = validate_entries(raw_entries, config)
    budget_problems = validate_budgets(manifest.budgets)

    bundle = execute_pipeline(
        config,
        validation.samples,
        manifest.budgets,
        validation=validation,
        manifest=manifest,
        budget_problems=budget_problems,
    )

    write_json(out / "config.resolved.json", config.to_dict())
    write_json(out / "samples_manifest.json", manifest.to_manifest_dict())
    write_json(out / "samples_raw_input.json", {"entries": raw_entries})
    write_json(out / "run_report.json", bundle.report)
    write_json(
        out / "consistency_report.json",
        {
            "version_id": config.version_id,
            "config_digest": config.digest(),
            "summary": bundle.consistency_summary,
            "records": [record.to_dict() for record in bundle.comparisons],
        },
    )
    write_json(
        out / "unpacked_lists.json",
        {
            "version_id": config.version_id,
            "dropped_terminal": [r.to_dict() for r in bundle.packing.dropped],
            "deferred_pending": [r.to_dict() for r in bundle.packing.deferred],
            "attempt_events": [e.to_dict() for e in bundle.packing.events],
            "capacity_events": [e.to_dict() for e in bundle.packing.capacity_events],
            "coverage": bundle.packing.coverage_check(),
        },
    )
    write_json(
        out / "positions.json",
        {
            "version_id": config.version_id,
            "batches": [
                {
                    "batch_id": batch_id,
                    "sequence_length": int(data.position_ids.shape[0]),
                    "position_ids": data.position_ids.tolist(),
                    "global_indices": data.global_indices.tolist(),
                    "position_check": data.position_check,
                }
                for batch_id, data in bundle.batch_arrays.items()
            ],
        },
    )
    write_json(
        out / "mask_checks.json",
        {
            "version_id": config.version_id,
            "batches": {
                batch_id: data.mask_check for batch_id, data in bundle.batch_arrays.items()
            },
        },
    )

    for batch_id, data in bundle.batch_arrays.items():
        np.save(masks_dir / f"{batch_id}.npy", data.mask)

    if write_sqlite:
        db = Path(db_path) if db_path is not None else out / "loanpack_snapshot.db"
        version_id = write_snapshot(
            db,
            config=config,
            manifest=manifest,
            validation=validation,
            packing=bundle.packing,
            comparisons=bundle.comparisons,
            consistency_summary=bundle.consistency_summary,
            batch_arrays=bundle.batch_arrays,
            created_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            run_id=uuid.uuid4().hex,
            extra_meta={
                "out_dir": str(out.resolve()),
                "mask_artifact_dir": str((out / "masks").resolve()),
            },
        )
        bundle.report["snapshot"] = {
            "db_path": str(db.resolve()),
            "version_id": version_id,
        }
        write_json(out / "run_report.json", bundle.report)

    return bundle

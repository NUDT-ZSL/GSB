"""单档批次流水线：解析 → 去重打包 → 窗口批算 → 参照对齐 → 裁决落盘。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import FORMATS
from .bundle import load_bundle
from .compare import AlignmentReport, compare_alignment
from .model import SequenceOutput, TorchDiscriminator
from .outputs import write_all_outputs
from .packing import PackingPlan, pack_batch, requery_tickets
from .reference import load_reference, reference_results_for_records
from .schema import apply_input_order, load_sequences


@dataclass
class BatchResult:
    config: dict[str, Any]
    plan: PackingPlan
    outputs: dict[str, SequenceOutput]
    report: AlignmentReport
    verdict: dict[str, Any]
    out_dir: Path | None = None
    written: list[str] = field(default_factory=list)
    reference_source: str = "internal_numpy_oracle"


def discriminate_plan(
    plan: PackingPlan, bundle, pad_value: float, threads: int = 4
) -> tuple[dict[str, SequenceOutput], dict[str, dict]]:
    """对所有归属窗口做 Torch 掩码批算；延后序列单独计算但不计入窗口账目。

    返回 ``(sequence_id -> 输出, window_id -> 填充审计)``。
    """
    discriminator = TorchDiscriminator(bundle, threads=threads)
    outputs: dict[str, SequenceOutput] = {}
    padding_audits: dict[str, dict] = {}
    for window in plan.windows:
        window_outputs, audit = discriminator.discriminate(
            window.records, pad_value=pad_value
        )
        outputs.update(window_outputs)
        padding_audits[window.window_id] = audit
    deferred_records = [
        record for record in plan.unique_records
        if plan.assignments[record.sequence_id].status == "DEFERRED_REWINDOW"
    ]
    if deferred_records:
        deferred_outputs, deferred_audit = discriminator.discriminate(
            deferred_records, pad_value=pad_value
        )
        outputs.update(deferred_outputs)
        padding_audits["__deferred_group__"] = deferred_audit
    return outputs, padding_audits


def build_verdict(
    config: dict[str, Any],
    plan: PackingPlan,
    report: AlignmentReport,
    tickets: list[dict[str, Any]],
    reference_source: str,
) -> dict[str, Any]:
    checks = dict(report.gates)
    blockers: list[dict[str, Any]] = []
    gate_name_zh = {
        "class_alignment": "逐序列株型类别与逐条参照一致率/不一致条数",
        "probability_alignment": "逐序列判别概率相对偏差 ≤ 2%",
        "position_weight_alignment": "逐有效位置计权中间量相对偏差 ≤ 1e-3",
        "window_weight_totals": "逐窗口有效位置计权总数与参照相等",
        "assignment_unique_complete": "唯一归属表与输入标识清单一一相等",
        "padding_not_weighted": "填充分量不参与判别与计权",
        "every_sequence_scored": "每条唯一序列均产出判别结果",
    }
    for gate, passed in checks.items():
        if not passed:
            blockers.append(
                {"gate": gate, "requirement": gate_name_zh.get(gate, gate)}
            )
    for assignment in plan.deferred:
        blockers.append(
            {
                "gate": "packing_deferred",
                "sequence_id": assignment.sequence_id,
                "box_id": assignment.box_id,
                "reason_code": assignment.reason_code,
                "reason": assignment.reason,
            }
        )

    decision = "ARCHIVE" if not blockers else "REWINDOW"
    rewindow_items = [
        {
            "sequence_id": assignment.sequence_id,
            "box_id": assignment.box_id,
            "window_id": assignment.window_id or "__PENDING_REWINDOW__",
            "reason_code": assignment.reason_code,
            "reason": assignment.reason,
            "suggested_action": assignment.suggested_action,
        }
        for assignment in plan.deferred
    ]
    unlocatable = [
        item for item in rewindow_items + tickets
        if not item.get("sequence_id") or not item.get("box_id") or not item.get("reason")
    ]

    verdict = {
        "format": FORMATS["verdict"],
        "batch_id": config.get("batch_id", "BATCH-DAILY"),
        "batch_date": config.get("batch_date", ""),
        "decision": decision,
        "archive_ready": decision == "ARCHIVE",
        "two_tier_answer": {
            "archive_decision": "可入档" if decision == "ARCHIVE" else "需重新归窗",
            "rewindow_item_count": len(rewindow_items),
            "requery_ticket_count": len(tickets),
            "unlocatable_item_count": len(unlocatable),
        },
        "config": config,
        "counts": {
            "raw_report_rows": len(plan.raw_records),
            "unique_sequence_ids": len(plan.unique_records),
            "duplicate_report_occurrences": len(plan.raw_records) - len(plan.unique_records),
            "window_count": len(plan.windows),
            "in_window_sequence_count": len(plan.in_window),
            "deferred_sequence_count": len(plan.deferred),
            "zero_valid_sequence_count": sum(
                1 for record in plan.unique_records if record.valid_count == 0
            ),
            "single_observation_sequence_count": sum(
                1 for record in plan.unique_records if record.valid_count == 1
            ),
            "oversize_window_count": sum(1 for window in plan.windows if window.oversize),
        },
        "alignment": {
            "reference_source": reference_source,
            "agreement": report.agreement,
            "class_mismatch_count": len(report.class_mismatches),
            "class_match_count": report.class_matches,
            "max_prob_rel_err": report.max_prob_rel_err,
            "max_position_rel_err": report.max_position_rel_err,
            "max_window_weight_rel_err": max(
                (row["rel_error"] for row in report.window_rows), default=0.0
            ),
            "assignment_audit": report.assignment_audit,
            "padding_audit": report.padding_audit,
            "gates": checks,
        },
        "blockers": blockers,
        "rewindow_manifest": rewindow_items,
        "requery_tickets": tickets,
        "unlocatable_items": unlocatable,
    }
    return verdict


def run_batch(
    *,
    sequences_path: str | Path,
    bundle_path: str | Path,
    reference_path: str | Path | None = None,
    out_dir: str | Path | None = None,
    budget: int = 192,
    max_windows: int = 0,
    pad_value: float = 0.0,
    input_order: str = "source",
    order_seed: int = 20261211,
    batch_id: str = "BATCH-DAILY",
    batch_date: str = "2026-12-10",
    threads: int = 4,
    write: bool = True,
) -> BatchResult:
    raw_records = load_sequences(sequences_path)
    raw_records = apply_input_order(raw_records, input_order, order_seed)
    plan = pack_batch(
        raw_records, budget=budget, max_windows=max_windows, pack_order="canonical"
    )
    bundle = load_bundle(bundle_path)
    outputs, padding_audits = discriminate_plan(plan, bundle, pad_value, threads=threads)

    reference_source = "internal_numpy_oracle"
    if reference_path is not None:
        reference = load_reference(reference_path)
        reference_source = f"external:{reference_path}"
    else:
        reference = reference_results_for_records(plan.unique_records, bundle)

    report = compare_alignment(plan, outputs, reference, padding_audits=padding_audits)
    tickets = requery_tickets(plan)
    config = {
        "sequences_path": str(sequences_path),
        "bundle_path": str(bundle_path),
        "reference_path": str(reference_path) if reference_path is not None else None,
        "length_budget_positions": budget,
        "max_windows": max_windows,
        "pad_value": pad_value,
        "input_order": input_order,
        "order_seed": order_seed,
        "batch_id": batch_id,
        "batch_date": batch_date,
        "torch_threads": threads,
    }
    verdict = build_verdict(config, plan, report, tickets, reference_source)

    result = BatchResult(
        config=config,
        plan=plan,
        outputs=outputs,
        report=report,
        verdict=verdict,
        out_dir=Path(out_dir) if out_dir else None,
        reference_source=reference_source,
    )
    if write and out_dir is not None:
        result.written = write_all_outputs(out_dir, plan, outputs, report, verdict)
    return result

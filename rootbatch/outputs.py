"""把内核结果写成可审计的 CSV/JSONL/JSON 交付物。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable

from .compare import AlignmentReport
from .model import SequenceOutput
from .packing import PackingPlan, disposition_rows, requery_tickets


def write_csv(path: str | Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def write_predictions_csv(
    path: str | Path, plan: PackingPlan, outputs: dict[str, SequenceOutput]
) -> Path:
    rows: list[dict[str, Any]] = []
    class_count = max((len(output.probs) for output in outputs.values()), default=4)
    for record in plan.unique_records:
        sid = record.sequence_id
        output = outputs[sid]
        assignment = plan.assignments[sid]
        row: dict[str, Any] = {
            "sequence_id": sid,
            "box_id": record.box_id,
            "plant_id": record.plant_id,
            "class_code": output.class_code,
            "class_name": plan_bundle_class_name(output.class_code),
            "predicted_probability": output.confidence,
            "confidence": output.confidence,
            "valid_positions": output.valid_count,
            "position_weight_sum": output.weight_sum,
            "window_id": assignment.window_id or "__PENDING_REWINDOW__",
            "assignment_status": assignment.status,
            "raw_report_count": assignment.raw_report_count,
        }
        for index in range(class_count):
            row[f"prob_class_{index}"] = float(output.probs[index]) if index < len(output.probs) else ""
        rows.append(row)
    rows.sort(key=lambda row: row["sequence_id"])
    fields = [
        "sequence_id", "box_id", "plant_id", "class_code", "class_name",
        "predicted_probability", "confidence", "valid_positions", "position_weight_sum",
        "window_id", "assignment_status", "raw_report_count",
    ] + [f"prob_class_{index}" for index in range(class_count)]
    return write_csv(path, rows, fields)


def write_position_weights_csv(
    path: str | Path, plan: PackingPlan, outputs: dict[str, SequenceOutput]
) -> Path:
    rows: list[dict[str, Any]] = []
    for record in plan.unique_records:
        output = outputs[record.sequence_id]
        for valid_index, observation in enumerate(record.valid_observations):
            if valid_index >= len(output.weight):
                break
            rows.append(
                {
                    "sequence_id": record.sequence_id,
                    "box_id": record.box_id,
                    "valid_position": valid_index,
                    "obs_index": observation.obs_index,
                    "logit_score": float(output.score[valid_index]),
                    "position_weight": float(output.weight[valid_index]),
                    "attention_weight": float(output.attention[valid_index]),
                }
            )
    return write_csv(
        path,
        rows,
        [
            "sequence_id", "box_id", "valid_position", "obs_index", "logit_score",
            "position_weight", "attention_weight",
        ],
    )


def write_assignments_csv(path: str | Path, plan: PackingPlan) -> Path:
    rows = [assignment.as_row() for assignment in plan.assignments.values()]
    rows.sort(
        key=lambda row: (
            0 if row["assignment_status"] == "IN_WINDOW" else 1,
            row["window_index"],
            row["order_in_window"],
            row["sequence_id"],
        )
    )
    return write_csv(
        path,
        rows,
        [
            "sequence_id", "box_id", "plant_id", "window_id", "window_index",
            "order_in_window", "valid_positions", "raw_report_count",
            "assignment_status", "reason_code", "reason", "suggested_action",
        ],
    )


def write_dedup_ledger_csv(path: str | Path, plan: PackingPlan) -> Path:
    return write_csv(
        path,
        [row.as_row() for row in plan.ledger],
        [
            "raw_line", "report_id", "sequence_id", "box_id", "received_at",
            "role", "duplicate_group_size", "box_conflict",
        ],
    )


def write_window_accounting_csv(path: str | Path, report: AlignmentReport) -> Path:
    rows = []
    for row in report.window_rows:
        rows.append(
            {
                "window_id": row["window_id"],
                "window_index": row["window_index"],
                "budget": row["budget"],
                "oversize": str(row["oversize"]).lower(),
                "sequence_count": row["sequence_count"],
                "valid_position_total": row["valid_position_total"],
                "pad_positions": row["pad_positions"],
                "weight_sum_kernel": f"{row['weight_sum_kernel']:.12f}",
                "weight_sum_reference": f"{row['weight_sum_reference']:.12f}",
                "abs_error": f"{row['abs_error']:.3e}",
                "rel_error": f"{row['rel_error']:.3e}",
                "matches_reference": str(row["rel_error"] <= 1e-3 and not row["missing_outputs"]).lower(),
            }
        )
    return write_csv(
        path,
        rows,
        [
            "window_id", "window_index", "budget", "oversize", "sequence_count",
            "valid_position_total", "pad_positions", "weight_sum_kernel",
            "weight_sum_reference", "abs_error", "rel_error", "matches_reference",
        ],
    )


def write_dispositions_csv(path: str | Path, plan: PackingPlan) -> Path:
    return write_csv(
        path,
        disposition_rows(plan),
        [
            "sequence_id", "box_id", "plant_id", "disposition", "assignment_status",
            "window_id", "reason_code", "reason", "suggested_action",
            "valid_positions", "invalid_positions", "raw_report_count",
        ],
    )


def write_rewindow_manifest_csv(path: str | Path, plan: PackingPlan) -> Path:
    rows = []
    for assignment in plan.deferred:
        rows.append(
            {
                "sequence_id": assignment.sequence_id,
                "box_id": assignment.box_id,
                "window_id": assignment.window_id or "__PENDING_REWINDOW__",
                "reason_code": assignment.reason_code,
                "reason": assignment.reason,
                "suggested_action": assignment.suggested_action,
                "valid_positions": assignment.valid_count,
            }
        )
    return write_csv(
        path,
        rows,
        ["sequence_id", "box_id", "window_id", "reason_code", "reason",
         "suggested_action", "valid_positions"],
    )


def write_requery_by_box_csv(path: str | Path, plan: PackingPlan) -> Path:
    tickets = requery_tickets(plan)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for ticket in tickets:
        grouped.setdefault(ticket["box_id"], []).append(ticket)
    rows = []
    for box_id in sorted(grouped):
        box_tickets = grouped[box_id]
        rows.append(
            {
                "box_id": box_id,
                "ticket_count": len(box_tickets),
                "sequence_ids": "|".join(item["sequence_id"] for item in box_tickets),
                "ticket_types": "|".join(sorted({item["ticket_type"] for item in box_tickets})),
                "reason_codes": "|".join(sorted({item["reason_code"] for item in box_tickets})),
            }
        )
    return write_csv(
        path, rows, ["box_id", "ticket_count", "sequence_ids", "ticket_types", "reason_codes"]
    )


def write_alignment_diffs_csv(path: str | Path, report: AlignmentReport) -> Path:
    rows: list[dict[str, Any]] = []
    for mismatch in report.class_mismatches:
        rows.append(
            {
                "diff_type": "class",
                "sequence_id": mismatch["sequence_id"],
                "box_id": mismatch["box_id"],
                "valid_position": "",
                "obs_index": "",
                "reference_value": mismatch["ref_class_code"],
                "kernel_value": mismatch["kernel_class_code"],
                "abs_error": "",
                "rel_error": "",
                "threshold": 0,
            }
        )
    for violation in report.prob_violations:
        rows.append(
            {
                "diff_type": f"prob_class_{violation['class_index']}",
                "sequence_id": violation["sequence_id"],
                "box_id": violation["box_id"],
                "valid_position": "",
                "obs_index": "",
                "reference_value": f"{violation['reference_prob']:.12f}",
                "kernel_value": f"{violation['kernel_prob']:.12f}",
                "abs_error": f"{violation['abs_error']:.3e}",
                "rel_error": f"{violation['rel_error']:.3e}",
                "threshold": 0.02,
            }
        )
    for violation in report.position_violations:
        rows.append(
            {
                "diff_type": "position_weight",
                "sequence_id": violation["sequence_id"],
                "box_id": violation["box_id"],
                "valid_position": violation["valid_position"],
                "obs_index": violation["obs_index"],
                "reference_value": f"{violation['reference_value']:.12f}",
                "kernel_value": f"{violation['kernel_value']:.12f}",
                "abs_error": f"{violation['abs_error']:.3e}",
                "rel_error": f"{violation['rel_error']:.3e}",
                "threshold": violation.get("threshold", 1e-3),
            }
        )
    # 全量逐位置中间量也落一份，便于复核 1e-3 口径（不只是越界项）。
    for row in report.position_diff_rows:
        if row["rel_error"] > 1e-9:
            rows.append(
                {
                    "diff_type": "position_weight_detail",
                    "sequence_id": row["sequence_id"],
                    "box_id": row["box_id"],
                    "valid_position": row["valid_position"],
                    "obs_index": row["obs_index"],
                    "reference_value": f"{row['reference_weight']:.12f}",
                    "kernel_value": f"{row['kernel_weight']:.12f}",
                    "abs_error": f"{row['abs_error']:.3e}",
                    "rel_error": f"{row['rel_error']:.3e}",
                    "threshold": 1e-3,
                }
            )
    return write_csv(
        path,
        rows,
        [
            "diff_type", "sequence_id", "box_id", "valid_position", "obs_index",
            "reference_value", "kernel_value", "abs_error", "rel_error", "threshold",
        ],
    )


def write_position_alignment_csv(path: str | Path, report: AlignmentReport) -> Path:
    """全量逐有效位置计权中间量对照（不限于越界项），供 1e-3 口径逐行复核。"""
    rows = [
        {
            "sequence_id": row["sequence_id"],
            "box_id": row["box_id"],
            "valid_position": row["valid_position"],
            "obs_index": row["obs_index"],
            "reference_weight": f"{row['reference_weight']:.12f}",
            "kernel_weight": f"{row['kernel_weight']:.12f}",
            "abs_error": f"{row['abs_error']:.3e}",
            "rel_error": f"{row['rel_error']:.6e}",
            "within_1e-3": str(row["rel_error"] <= 1e-3).lower(),
        }
        for row in report.position_diff_rows
    ]
    return write_csv(
        path,
        rows,
        [
            "sequence_id", "box_id", "valid_position", "obs_index",
            "reference_weight", "kernel_weight", "abs_error", "rel_error", "within_1e-3",
        ],
    )


def plan_bundle_class_name(class_code: int) -> str:
    from .bundle import CLASS_ZH

    return CLASS_ZH[class_code] if 0 <= class_code < len(CLASS_ZH) else f"TYPE_{class_code}"


def write_all_outputs(
    out_dir: str | Path,
    plan: PackingPlan,
    outputs: dict[str, SequenceOutput],
    report: AlignmentReport,
    verdict: dict[str, Any],
) -> list[str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = [
        write_predictions_csv(out / "sequence_predictions.csv", plan, outputs),
        write_position_weights_csv(out / "position_weights.csv", plan, outputs),
        write_assignments_csv(out / "assignments.csv", plan),
        write_dedup_ledger_csv(out / "dedup_ledger.csv", plan),
        write_window_accounting_csv(out / "window_accounting.csv", report),
        write_dispositions_csv(out / "dispositions.csv", plan),
        write_rewindow_manifest_csv(out / "rewindow_manifest.csv", plan),
        write_requery_by_box_csv(out / "requery_by_box.csv", plan),
        write_alignment_diffs_csv(out / "alignment_diffs.csv", report),
        write_position_alignment_csv(out / "position_alignment.csv", report),
        write_json(out / "verdict.json", verdict),
        write_json(out / "alignment_report.json", report.to_dict()),
    ]
    return [str(path) for path in written]

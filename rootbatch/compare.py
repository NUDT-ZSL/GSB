"""打包内核输出与逐条独立参照的对齐比较。

所有阈值集中在这里；越界条目保留 ``sequence_id`` + ``valid_position``
（以及原始 ``obs_index``），可直接写入差异报告定位。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .model import SequenceOutput
from .packing import STATUS_DEFERRED, PackingPlan
from .reference import SequenceReference

CLASS_AGREEMENT_MIN = 0.995
CLASS_MISMATCH_MAX = 3
PROB_REL_TOL = 0.02
POSITION_REL_TOL = 1e-3
WINDOW_WEIGHT_REL_TOL = 1e-3
ORDER_WINDOW_DRIFT_TOL = 1e-5
REL_FLOOR = 1e-12


@dataclass
class AlignmentReport:
    total_unique: int = 0
    total_raw: int = 0
    class_matches: int = 0
    class_mismatches: list[dict[str, Any]] = field(default_factory=list)
    agreement: float = 0.0
    max_prob_abs_err: float = 0.0
    max_prob_rel_err: float = 0.0
    prob_violations: list[dict[str, Any]] = field(default_factory=list)
    max_position_rel_err: float = 0.0
    position_diff_rows: list[dict[str, Any]] = field(default_factory=list)
    position_violations: list[dict[str, Any]] = field(default_factory=list)
    window_rows: list[dict[str, Any]] = field(default_factory=list)
    window_violations: list[dict[str, Any]] = field(default_factory=list)
    assignment_audit: dict[str, Any] = field(default_factory=dict)
    padding_audit: dict[str, Any] = field(default_factory=dict)
    missing_predictions: list[str] = field(default_factory=list)
    missing_references: list[str] = field(default_factory=list)
    gates: dict[str, bool] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return bool(self.gates) and all(self.gates.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_unique": self.total_unique,
            "total_raw": self.total_raw,
            "class_matches": self.class_matches,
            "class_mismatch_count": len(self.class_mismatches),
            "class_mismatches": self.class_mismatches,
            "agreement": self.agreement,
            "class_gate": self.gates.get("class_alignment", False),
            "max_prob_abs_err": self.max_prob_abs_err,
            "max_prob_rel_err": self.max_prob_rel_err,
            "prob_violation_count": len(self.prob_violations),
            "prob_violations": self.prob_violations,
            "prob_gate": self.gates.get("probability_alignment", False),
            "max_position_rel_err": self.max_position_rel_err,
            "position_violation_count": len(self.position_violations),
            "position_violations": self.position_violations,
            "position_gate": self.gates.get("position_weight_alignment", False),
            "window_rows": self.window_rows,
            "window_violation_count": len(self.window_violations),
            "window_gate": self.gates.get("window_weight_totals", False),
            "assignment_audit": self.assignment_audit,
            "assignment_gate": self.gates.get("assignment_unique_complete", False),
            "padding_audit": self.padding_audit,
            "padding_gate": self.gates.get("padding_not_weighted", False),
            "missing_predictions": self.missing_predictions,
            "missing_references": self.missing_references,
            "every_sequence_scored": self.gates.get("every_sequence_scored", False),
            "gates": self.gates,
            "passed": self.passed,
        }


def _rel_error(reference: float, kernel: float) -> float:
    return abs(kernel - reference) / max(abs(reference), REL_FLOOR)


def audit_assignments(plan: PackingPlan) -> dict[str, Any]:
    unique_ids = [record.sequence_id for record in plan.unique_records]
    assignment_ids = list(plan.assignments.keys())
    window_member_ids: list[str] = []
    box_mismatches: list[dict[str, str]] = []
    for window in plan.windows:
        for record in window.records:
            assignment = plan.assignments[record.sequence_id]
            window_member_ids.append(record.sequence_id)
            if assignment.box_id != record.box_id:
                box_mismatches.append(
                    {
                        "sequence_id": record.sequence_id,
                        "record_box_id": record.box_id,
                        "assignment_box_id": assignment.box_id,
                        "window_id": window.window_id,
                    }
                )
            if assignment.window_id != window.window_id:
                box_mismatches.append(
                    {
                        "sequence_id": record.sequence_id,
                        "record_box_id": record.box_id,
                        "assignment_box_id": assignment.box_id,
                        "window_id": window.window_id,
                    }
                )

    counts_per_id = {sid: assignment_ids.count(sid) for sid in set(assignment_ids)}
    duplicate_assignment_ids = [sid for sid, count in counts_per_id.items() if count != 1]
    missing_ids = sorted(set(unique_ids) - set(assignment_ids))
    extra_ids = sorted(set(assignment_ids) - set(unique_ids))
    duplicate_membership = sorted(
        sid for sid in set(window_member_ids) if window_member_ids.count(sid) > 1
    )
    deferred_ids = [item.sequence_id for item in plan.deferred]
    ledger_unique_ids = {row.sequence_id for row in plan.ledger}
    combined_membership = window_member_ids + deferred_ids
    combined_duplicate_ids = sorted(
        sid for sid in set(combined_membership) if combined_membership.count(sid) > 1
    )

    audit = {
        "raw_report_rows": len(plan.raw_records),
        "unique_sequence_ids": len(unique_ids),
        "duplicate_report_occurrences": len(plan.raw_records) - len(unique_ids),
        "assignment_rows": len(assignment_ids),
        "input_manifest_unique_ids": len(ledger_unique_ids),
        "missing_assignment_count": len(missing_ids),
        "extra_assignment_count": len(extra_ids),
        "duplicate_assignment_count": len(duplicate_assignment_ids),
        "duplicate_window_membership_count": len(duplicate_membership),
        "duplicate_combined_membership_count": len(combined_duplicate_ids),
        "combined_duplicate_ids": combined_duplicate_ids,
        "wrong_box_count": len(box_mismatches),
        "box_mismatches": box_mismatches,
        "deferred_count": len(deferred_ids),
        "deferred_ids": deferred_ids,
        "box_conflict_count": len(plan.box_conflicts),
        "box_conflicts": plan.box_conflicts,
        "one_row_per_unique_id": (
            len(assignment_ids) == len(unique_ids)
            and set(assignment_ids) == set(unique_ids)
            and not duplicate_assignment_ids
        ),
        "every_id_in_exactly_one_window_or_deferred": (
            sorted(combined_membership) == sorted(unique_ids)
            and not combined_duplicate_ids
        ),
        "ledger_covers_all_ids": ledger_unique_ids == set(unique_ids),
    }
    return audit


def compare_alignment(
    plan: PackingPlan,
    outputs: dict[str, SequenceOutput],
    reference: dict[str, SequenceReference],
    padding_audits: dict[str, dict[str, Any]] | None = None,
) -> AlignmentReport:
    report = AlignmentReport()
    report.total_raw = len(plan.raw_records)
    report.total_unique = len(plan.unique_records)
    report.assignment_audit = audit_assignments(plan)

    for record in plan.unique_records:
        sid = record.sequence_id
        kernel = outputs.get(sid)
        ref = reference.get(sid)
        if kernel is None:
            report.missing_predictions.append(sid)
            continue
        if ref is None:
            report.missing_references.append(sid)
            continue

        if kernel.class_code == ref.class_code:
            report.class_matches += 1
        else:
            report.class_mismatches.append(
                {
                    "sequence_id": sid,
                    "box_id": record.box_id,
                    "ref_class_code": ref.class_code,
                    "ref_class_name": ref.class_name,
                    "kernel_class_code": kernel.class_code,
                    "kernel_class_name": plan_bundle_class_name(kernel.class_code),
                    "ref_confidence": ref.confidence,
                    "kernel_confidence": kernel.confidence,
                }
            )

        prob_len = min(len(kernel.probs), len(ref.probs))
        for class_index in range(prob_len):
            reference_prob = float(ref.probs[class_index])
            kernel_prob = float(kernel.probs[class_index])
            abs_err = abs(kernel_prob - reference_prob)
            rel_err = _rel_error(reference_prob, kernel_prob)
            report.max_prob_abs_err = max(report.max_prob_abs_err, abs_err)
            report.max_prob_rel_err = max(report.max_prob_rel_err, rel_err)
            if rel_err > PROB_REL_TOL:
                report.prob_violations.append(
                    {
                        "sequence_id": sid,
                        "box_id": record.box_id,
                        "class_index": class_index,
                        "reference_prob": reference_prob,
                        "kernel_prob": kernel_prob,
                        "abs_error": abs_err,
                        "rel_error": rel_err,
                    }
                )

        ref_positions = ref.positions
        kernel_weights = kernel.weight
        if len(ref_positions) != len(kernel_weights):
            report.position_violations.append(
                {
                    "sequence_id": sid,
                    "box_id": record.box_id,
                    "valid_position": -1,
                    "obs_index": -1,
                    "reference_value": float(len(ref_positions)),
                    "kernel_value": float(len(kernel_weights)),
                    "abs_error": abs(len(ref_positions) - len(kernel_weights)),
                    "rel_error": 1.0,
                    "kind": "position_count_mismatch",
                }
            )
        for valid_position, position_tuple in enumerate(ref_positions):
            _ref_valid_position, obs_index, _reference_weight, _ref_score, _ref_attn = position_tuple
            if valid_position >= len(kernel_weights):
                break
            kernel_weight = float(kernel_weights[valid_position])
            reference_weight = float(ref_positions[valid_position][2])
            abs_err = abs(kernel_weight - reference_weight)
            rel_err = _rel_error(reference_weight, kernel_weight)
            report.max_position_rel_err = max(report.max_position_rel_err, rel_err)
            row = {
                "sequence_id": sid,
                "box_id": record.box_id,
                "valid_position": valid_position,
                "obs_index": obs_index,
                "reference_weight": reference_weight,
                "kernel_weight": kernel_weight,
                "abs_error": abs_err,
                "rel_error": rel_err,
                "reference_score": float(ref_positions[valid_position][3]),
                "kernel_score": float(kernel.score[valid_position])
                if valid_position < len(kernel.score)
                else 0.0,
            }
            report.position_diff_rows.append(row)
            if rel_err > POSITION_REL_TOL:
                violation = dict(row)
                violation["threshold"] = POSITION_REL_TOL
                report.position_violations.append(violation)

    compared = report.class_matches + len(report.class_mismatches)
    report.agreement = report.class_matches / compared if compared else 0.0

    # 逐窗口计权总数：用逐条参照的每序列 weight_sum 按归属聚合。
    for window in plan.windows:
        kernel_total = 0.0
        reference_total = 0.0
        valid_positions = 0
        missing = []
        for record in window.records:
            sid = record.sequence_id
            kernel_output = outputs.get(sid)
            ref_output = reference.get(sid)
            valid_positions += record.valid_count
            if kernel_output is not None:
                kernel_total += kernel_output.weight_sum
            else:
                missing.append(sid)
            if ref_output is not None:
                reference_total += ref_output.weight_sum
            else:
                missing.append(f"ref:{sid}")
        rel_err = _rel_error(reference_total, kernel_total)
        row = {
            "window_id": window.window_id,
            "window_index": window.index,
            "budget": window.budget,
            "oversize": window.oversize,
            "sequence_count": len(window.records),
            "valid_position_total": valid_positions,
            "pad_positions": window.padded_slots,
            "weight_sum_kernel": kernel_total,
            "weight_sum_reference": reference_total,
            "abs_error": abs(kernel_total - reference_total),
            "rel_error": rel_err,
            "missing_outputs": "|".join(missing),
        }
        report.window_rows.append(row)
        if rel_err > WINDOW_WEIGHT_REL_TOL or missing:
            report.window_violations.append(
                {
                    "window_id": window.window_id,
                    "rel_error": rel_err,
                    "missing_outputs": "|".join(missing),
                    "threshold": WINDOW_WEIGHT_REL_TOL,
                }
            )
    # 填充审计：只统计归属窗口内序列的有效位置重量；延后序列不属于任何窗口，
    # 其判别结果仍单独对齐但不进入窗口计权账目。
    window_member_ids = [
        record.sequence_id for window in plan.windows for record in window.records
    ]
    kernel_valid_weight_global = sum(
        outputs[sid].weight_sum for sid in window_member_ids if sid in outputs
    )
    window_kernel_weight_global = sum(row["weight_sum_kernel"] for row in report.window_rows)
    audits = padding_audits or {}
    measured_pad_weight_used = sum(
        float(audit.get("pad_used_weight", 0.0))
        for window in plan.windows
        if (audit := audits.get(window.window_id)) is not None
    )
    measured_pad_weighted_positions = sum(
        int(audit.get("pad_weighted_positions", 0))
        for window in plan.windows
        if (audit := audits.get(window.window_id)) is not None
    )
    measured_pad_slots = sum(
        int(audit.get("pad_slots", window.padded_slots))
        for window in plan.windows
        if (audit := audits.get(window.window_id)) is not None
    )
    report.padding_audit = {
        "total_pad_slots": measured_pad_slots,
        "pad_weight_used": measured_pad_weight_used,
        "pad_weighted_positions": measured_pad_weighted_positions,
        "kernel_weight_global": kernel_valid_weight_global,
        "window_kernel_weight_global": window_kernel_weight_global,
        "window_weight_matches_all_outputs": bool(
            abs(kernel_valid_weight_global - window_kernel_weight_global)
            <= 1e-10 * max(1.0, abs(kernel_valid_weight_global))
        ),
        "misweighted_padding_position_count": measured_pad_weighted_positions,
        "misweighted_padding_sequence_count": sum(
            1
            for window in plan.windows
            if (audit := audits.get(window.window_id)) is not None
            and int(audit.get("pad_weighted_positions", 0)) > 0
        ),
        "rule": "填充槽在编码器前乘以有效掩码，softplus 计权后再次乘掩码，填充不产生重量",
    }

    assignment_audit = report.assignment_audit
    report.gates = {
        "class_alignment": (
            report.agreement >= CLASS_AGREEMENT_MIN
            and len(report.class_mismatches) <= CLASS_MISMATCH_MAX
            and compared == report.total_unique
        ),
        "probability_alignment": (
            report.max_prob_rel_err <= PROB_REL_TOL and not report.prob_violations
        ),
        "position_weight_alignment": (
            report.max_position_rel_err <= POSITION_REL_TOL
            and not report.position_violations
        ),
        "window_weight_totals": (
            not report.window_violations
            and all(row["rel_error"] <= WINDOW_WEIGHT_REL_TOL for row in report.window_rows)
        ),
        "assignment_unique_complete": (
            assignment_audit["one_row_per_unique_id"]
            and assignment_audit["every_id_in_exactly_one_window_or_deferred"]
            and assignment_audit["ledger_covers_all_ids"]
            and assignment_audit["missing_assignment_count"] == 0
            and assignment_audit["duplicate_assignment_count"] == 0
            and assignment_audit["duplicate_window_membership_count"] == 0
            and assignment_audit["wrong_box_count"] == 0
        ),
        "padding_not_weighted": (
            report.padding_audit["misweighted_padding_sequence_count"] == 0
            and report.padding_audit["pad_weighted_positions"] == 0
            and report.padding_audit["pad_weight_used"] == 0.0
            and report.padding_audit["window_weight_matches_all_outputs"]
        ),
        "every_sequence_scored": (
            not report.missing_predictions
            and len(outputs) >= report.total_unique
        ),
    }
    return report


def plan_bundle_class_name(class_code: int) -> str:
    from .bundle import CLASS_ZH

    return CLASS_ZH[class_code] if 0 <= class_code < len(CLASS_ZH) else f"TYPE_{class_code}"


def compare_run_artifacts(
    baseline: "BatchResultLike", candidate: "BatchResultLike"
) -> dict[str, Any]:
    """比较两次运行（如不同填充分量/入场顺序）的逐序列与逐窗口中间量漂移。"""
    base_outputs = baseline.outputs
    cand_outputs = candidate.outputs
    class_mismatches = 0
    max_prob_abs = 0.0
    max_position_rel = 0.0
    common_ids = sorted(set(base_outputs) & set(cand_outputs))
    for sid in common_ids:
        base = base_outputs[sid]
        cand = cand_outputs[sid]
        if base.class_code != cand.class_code:
            class_mismatches += 1
        max_prob_abs = max(
            max_prob_abs,
            float(np.max(np.abs(base.probs - cand.probs)))
            if len(base.probs) == len(cand.probs)
            else 1.0,
        )
        if len(base.weight) == len(cand.weight):
            for ref_w, ker_w in zip(base.weight, cand.weight):
                max_position_rel = max(max_position_rel, _rel_error(float(ref_w), float(ker_w)))
    base_windows = {row["window_id"]: row for row in baseline.report.window_rows}
    cand_windows = {row["window_id"]: row for row in candidate.report.window_rows}
    window_drift = 0.0
    for wid in sorted(set(base_windows) & set(cand_windows)):
        base_total = base_windows[wid]["weight_sum_kernel"]
        cand_total = cand_windows[wid]["weight_sum_kernel"]
        window_drift = max(window_drift, _rel_error(base_total, cand_total))
    return {
        "common_sequence_count": len(common_ids),
        "class_mismatch_count": class_mismatches,
        "max_prob_abs_diff": max_prob_abs,
        "max_position_rel_drift": max_position_rel,
        "window_intermediate_rel_drift": window_drift,
        "order_drift_tol": ORDER_WINDOW_DRIFT_TOL,
        "window_drift_within_tol": window_drift <= ORDER_WINDOW_DRIFT_TOL,
        "identical": (
            class_mismatches == 0
            and max_prob_abs == 0.0
            and max_position_rel == 0.0
            and window_drift == 0.0
        ),
    }


class BatchResultLike:  # 仅用于类型提示的轻量协议
    outputs: dict[str, SequenceOutput]
    report: AlignmentReport

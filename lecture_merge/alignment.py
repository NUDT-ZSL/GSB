"""Step-sequence alignment and paragraph-pair comparison."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .data import ParagraphRecord, StepRecord
from .text import (
    extract_numbers,
    has_conclusion_cue,
    jaccard,
    lexical_similarity,
    longest_increasing_ratio,
    method_tokens,
)


@dataclass
class StepMatch:
    left_index: int
    right_index: int
    score: float
    text_score: float
    formula_score: float
    alignment_type: str
    formula_variant: bool = False


@dataclass
class StepAlignment:
    matches: list[StepMatch]
    unmatched_left: list[int]
    unmatched_right: list[int]
    matched_score: float
    coverage_score: float
    order_score: float
    sequence_score: float
    anomalies: list[dict[str, Any]] = field(default_factory=list)
    conflict_reasons: list[dict[str, Any]] = field(default_factory=list)
    formula_variant: bool = False
    reordered: bool = False


@dataclass
class PairComparison:
    left: ParagraphRecord
    right: ParagraphRecord
    score: float
    lexical_score: float
    signature_score: float
    step_score: float
    order_score: float
    components: dict[str, float]
    step_alignment: StepAlignment
    conflict_reasons: list[dict[str, Any]]
    variant_hint: str
    reasons: list[str]

    @property
    def conflict(self) -> bool:
        return bool(self.conflict_reasons)


def _step_formula_similarity(left: StepRecord, right: StepRecord) -> tuple[float, bool, bool]:
    left_signatures = left.signatures
    right_signatures = right.signatures
    if not left_signatures and not right_signatures:
        return 0.0, False, False
    if not left_signatures or not right_signatures:
        return 0.25, False, False
    if left_signatures == right_signatures:
        equivalent_sources = {
            formula.result.normalized for formula in left.formulas
        } == {
            formula.result.normalized for formula in right.formulas
        }
        return 1.0, not equivalent_sources, False
    set_score = jaccard(left_signatures, right_signatures)
    shape_score = jaccard(left.shape_signatures, right.shape_signatures)
    return max(set_score, 0.45 * shape_score), False, shape_score >= 0.75


def _step_score(left: StepRecord, right: StepRecord) -> tuple[float, float, float, bool, bool]:
    text_score, _ = lexical_similarity(left.tokens, right.tokens)
    formula_score, formula_variant, shape_variant = _step_formula_similarity(left, right)
    if left.signatures or right.signatures:
        score = 0.58 * text_score + 0.42 * formula_score
    else:
        score = text_score
    return score, text_score, formula_score, formula_variant, shape_variant


def _max_weight_assignment(weights: list[list[float]]) -> list[tuple[int, int]]:
    rows = len(weights)
    cols = len(weights[0]) if rows else 0
    if not rows or not cols:
        return []
    if rows <= cols and cols <= 18:
        dp: dict[int, tuple[float, list[tuple[int, int]]]] = {0: (0.0, [])}
        for row in range(rows):
            next_dp: dict[int, tuple[float, list[tuple[int, int]]]] = {}
            for mask, (total, pairs) in dp.items():
                for col in range(cols):
                    if mask & (1 << col):
                        continue
                    candidate = (total + weights[row][col], pairs + [(row, col)])
                    new_mask = mask | (1 << col)
                    if new_mask not in next_dp or candidate[0] > next_dp[new_mask][0]:
                        next_dp[new_mask] = candidate
            dp = next_dp
        best = max(dp.values(), key=lambda item: item[0])
        return best[1]
    if cols <= rows and rows <= 18:
        transposed = [[weights[row][col] for row in range(rows)] for col in range(cols)]
        return [(row, col) for col, row in _max_weight_assignment(transposed)]
    pairs: list[tuple[int, int]] = []
    available_cols = set(range(cols))
    for row in sorted(range(rows), key=lambda index: max(weights[index]), reverse=True):
        if not available_cols:
            break
        col = max(available_cols, key=lambda index: weights[row][index])
        pairs.append((row, col))
        available_cols.remove(col)
    return pairs


def align_steps(left: ParagraphRecord, right: ParagraphRecord) -> StepAlignment:
    left_steps = left.steps
    right_steps = right.steps
    if not left_steps or not right_steps:
        anomalies = [
            {
                "type": "unalignable_step_sequence",
                "left": left.paragraph_id,
                "right": right.paragraph_id,
                "detail": "one paragraph has no steps",
            }
        ]
        return StepAlignment([], [], [], 0.0, 0.0, 1.0, 0.0, anomalies, [])

    weights: list[list[float]] = []
    details: dict[tuple[int, int], tuple[float, float, float, bool, bool]] = {}
    for left_index, left_step in enumerate(left_steps):
        row = []
        for right_index, right_step in enumerate(right_steps):
            values = _step_score(left_step, right_step)
            details[(left_index, right_index)] = values
            row.append(values[0])
        weights.append(row)

    assignments = _max_weight_assignment(weights)
    matches: list[StepMatch] = []
    matched_left: set[int] = set()
    matched_right: set[int] = set()
    conflict_reasons: list[dict[str, Any]] = []
    formula_variant = False
    for left_index, right_index in assignments:
        score, text_score, formula_score, source_variant, shape_variant = details[
            (left_index, right_index)
        ]
        if score < 0.22:
            continue
        matched_left.add(left_index)
        matched_right.add(right_index)
        formula_variant = formula_variant or source_variant
        left_step = left_steps[left_index]
        right_step = right_steps[right_index]
        alignment_type = "text"
        if left_step.formulas or right_step.formulas:
            alignment_type = "text+formula"
        if source_variant and not shape_variant:
            alignment_type = "formula_variant"
        matches.append(StepMatch(
            left_index=left_index,
            right_index=right_index,
            score=score,
            text_score=text_score,
            formula_score=formula_score,
            alignment_type=alignment_type,
            formula_variant=source_variant,
        ))

    matched_score = sum(match.score for match in matches)
    coverage_score = matched_score / max(len(left_steps), len(right_steps))
    pairs = sorted(
        ((match.left_index, match.right_index) for match in matches),
        key=lambda pair: pair[0],
    )
    order_score = longest_increasing_ratio(
        [pair[0] for pair in pairs], [pair[1] for pair in pairs]
    )
    reordered = bool(pairs) and order_score < 0.999
    sequence_score = coverage_score * (0.88 + 0.12 * order_score)

    unmatched_left = sorted(set(range(len(left_steps))) - matched_left)
    unmatched_right = sorted(set(range(len(right_steps))) - matched_right)
    anomalies: list[dict[str, Any]] = []
    for index in unmatched_left:
        if left_steps[index].tokens or left_steps[index].formulas:
            anomalies.append({
                "type": "unaligned_step",
                "side": "left",
                "step_index": index + 1,
                "paragraph_id": left.paragraph_id,
                "text": left_steps[index].text,
            })
    for index in unmatched_right:
        if right_steps[index].tokens or right_steps[index].formulas:
            anomalies.append({
                "type": "unaligned_step",
                "side": "right",
                "step_index": index + 1,
                "paragraph_id": right.paragraph_id,
                "text": right_steps[index].text,
            })

    return StepAlignment(
        matches=matches,
        unmatched_left=unmatched_left,
        unmatched_right=unmatched_right,
        matched_score=round(matched_score, 6),
        coverage_score=round(coverage_score, 6),
        order_score=round(order_score, 6),
        sequence_score=round(sequence_score, 6),
        anomalies=anomalies,
        conflict_reasons=conflict_reasons,
        formula_variant=formula_variant,
        reordered=reordered,
    )


def compare_paragraphs(left: ParagraphRecord, right: ParagraphRecord) -> PairComparison:
    lexical_score, lexical_parts = lexical_similarity(left.tokens, right.tokens)
    alignment = align_steps(left, right)
    left_signatures = left.signature_values
    right_signatures = right.signature_values
    if left_signatures and right_signatures:
        signature_score = jaccard(left_signatures, right_signatures)
        shape_score = jaccard(
            {formula.result.shape_signature for formula in left.formulas},
            {formula.result.shape_signature for formula in right.formulas},
        )
        signature_score = max(signature_score, 0.5 * shape_score)
    elif left.formulas or right.formulas:
        signature_score = 0.15
        shape_score = 0.0
    else:
        signature_score = 0.5
        shape_score = 0.5
    formula_count_penalty = abs(len(left_signatures) - len(right_signatures))
    signature_score = max(0.0, signature_score - 0.03 * formula_count_penalty)

    conflict_reasons: list[dict[str, Any]] = []
    left_signatures = left.signature_values
    right_signatures = right.signature_values
    left_shapes = {
        formula.result.shape_signature for formula in left.formulas
        if formula.result.parse_status != "empty"
    }
    right_shapes = {
        formula.result.shape_signature for formula in right.formulas
        if formula.result.parse_status != "empty"
    }
    exact_common = left_signatures & right_signatures
    left_only = left_signatures - right_signatures
    right_only = right_signatures - left_signatures
    if left_only and right_only and lexical_score >= 0.40:
        left_only_shapes = {
            formula.result.shape_signature for formula in left.formulas
            if formula.result.signature in left_only
        }
        right_only_shapes = {
            formula.result.shape_signature for formula in right.formulas
            if formula.result.signature in right_only
        }
        if left_only_shapes == right_only_shapes or (
            left_only_shapes & right_only_shapes and
            left_only_shapes <= right_only_shapes and
            right_only_shapes <= left_only_shapes
        ):
            left_values = sorted({
                value for formula in left.formulas
                if formula.result.signature in left_only
                for value in formula.result.literal_values
            })
            right_values = sorted({
                value for formula in right.formulas
                if formula.result.signature in right_only
                for value in formula.result.literal_values
            })
            if left_values != right_values:
                conflict_reasons.append({
                    "code": "numeric_value_changed",
                    "left_values": left_values,
                    "right_values": right_values,
                    "left_normalized": sorted(
                        formula.result.normalized for formula in left.formulas
                        if formula.result.signature in left_only
                    ),
                    "right_normalized": sorted(
                        formula.result.normalized for formula in right.formulas
                        if formula.result.signature in right_only
                    ),
                })
    if (
        left_signatures
        and right_signatures
        and not exact_common
        and lexical_score >= 0.58
        and bool(left_shapes & right_shapes)
        and not conflict_reasons
    ):
        conflict_reasons.append({
            "code": "formula_structure_changed",
            "left_normalized": sorted(
                formula.result.normalized for formula in left.formulas
            ),
            "right_normalized": sorted(
                formula.result.normalized for formula in right.formulas
            ),
        })
    for match in alignment.matches:
        left_step = left.steps[match.left_index]
        right_step = right.steps[match.right_index]
        left_methods = method_tokens(left_step.tokens)
        right_methods = method_tokens(right_step.tokens)
        if (
            lexical_score >= 0.55
            and left_methods
            and right_methods
            and left_methods != right_methods
            and match.formula_score < 0.55
        ):
            conflict_reasons.append({
                "code": "step_basis_mismatch",
                "left_step": match.left_index + 1,
                "right_step": match.right_index + 1,
                "left_basis": sorted(left_methods),
                "right_basis": sorted(right_methods),
            })
    left_numbers = extract_numbers(left.text) + [
        value for formula in left.formulas for value in formula.result.literal_values
    ]
    right_numbers = extract_numbers(right.text) + [
        value for formula in right.formulas for value in formula.result.literal_values
    ]
    conclusion_pair = (
        has_conclusion_cue(left.tokens) or has_conclusion_cue(right.tokens)
    )
    if (
        conclusion_pair
        and lexical_score >= 0.58
        and left_numbers
        and right_numbers
    ):
        conclusion_values_left = sorted(set(left_numbers))
        conclusion_values_right = sorted(set(right_numbers))
        if conclusion_values_left != conclusion_values_right:
            conflict_reasons.append({
                "code": "conclusion_value_changed",
                "left_values": conclusion_values_left,
                "right_values": conclusion_values_right,
            })

    raw_score = (
        0.42 * lexical_score
        + 0.31 * signature_score
        + 0.27 * alignment.sequence_score
    )
    score = raw_score
    if conflict_reasons:
        score *= 0.55
    if left.anomalies or right.anomalies:
        score *= 0.92
    score = max(0.0, min(1.0, score))

    variant_hint = "candidate"
    if conflict_reasons:
        variant_hint = "conflict"
    elif alignment.reordered and (
        alignment.formula_variant
        or not left.signature_values
        or not right.signature_values
    ):
        variant_hint = "reorder"
    elif (
        left_signatures
        and right_signatures
        and alignment.formula_variant
        and signature_score >= 0.95
    ):
        variant_hint = "replacement"
    elif alignment.coverage_score >= 0.75 and (
        alignment.unmatched_left or alignment.unmatched_right
    ):
        variant_hint = "addition"
    elif lexical_score >= 0.72 and (
        not left.formulas and not right.formulas or signature_score >= 0.95
    ):
        variant_hint = "duplicate"

    reasons: list[str] = []
    if alignment.formula_variant:
        reasons.append("formula_signature_equal_but_source_written_differently")
    if alignment.reordered:
        reasons.append("steps_aligned_with_reordered_positions")
    if conflict_reasons:
        reasons.append("semantic_conflict_gate_blocks_merge")
    if alignment.unmatched_left or alignment.unmatched_right:
        reasons.append("step_sequence_has_unmatched_positions")

    return PairComparison(
        left=left,
        right=right,
        score=round(score, 6),
        lexical_score=round(lexical_score, 6),
        signature_score=round(signature_score, 6),
        step_score=alignment.sequence_score,
        order_score=alignment.order_score,
        components={
            "lexical": round(lexical_score, 6),
            "signature": round(signature_score, 6),
            "step_sequence": alignment.sequence_score,
            "token_jaccard": lexical_parts["token_jaccard"],
            "sequence_ratio": lexical_parts["sequence_ratio"],
            "shape_signature": round(shape_score, 6),
            "raw_score": round(raw_score, 6),
            "exact_signature_overlap": len(exact_common),
        },
        step_alignment=alignment,
        conflict_reasons=conflict_reasons,
        variant_hint=variant_hint,
        reasons=reasons,
    )

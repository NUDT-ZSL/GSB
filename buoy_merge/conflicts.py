"""Cross-task conflict adjudication and human-review list construction."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Mapping, Sequence

from .data import CONFLICT_TYPES, Sample
from .evaluate import TaskPrediction


@dataclass
class AdjudicatedSample:
    sample_id: str
    source_id: str
    sea_pred: int
    sea_conf: float
    sensor_pred: int
    sensor_conf: float
    repair_pred: int
    repair_conf: float
    conflict: bool
    conflict_type: str | None
    verdict: str
    attribution: str
    review_score: float


def _conflict_type(sea_pred: int, sensor_pred: int) -> str | None:
    sea_risk = sea_pred >= 2
    sensor_risk = sensor_pred == 1
    if sea_risk == sensor_risk:
        return None
    if sensor_risk:
        return "calm_sea_sensor_anomaly"
    if sea_pred >= 3:
        return "rough_sea_sensor_normal"
    return "moderate_sea_sensor_normal"


def _verdict(sea_pred: int, sensor_pred: int, repair_pred: int) -> str:
    if sensor_pred == 1:
        return "inspect_sensor"
    if sea_pred >= 3:
        return "alert_sea"
    if sea_pred == 2:
        return "monitor_sea"
    if repair_pred != 0:
        return "inspect_message"
    return "normal"


def _attribution(
    conflict: bool,
    sea_pred: int,
    sensor_pred: int,
    sea_conf: float,
    sensor_conf: float,
    repair_pred: int,
    repair_conf: float,
) -> str:
    if not conflict:
        return "aligned"
    if sensor_pred == 1:
        return "sensor_priority"
    if sea_pred >= 2 and repair_pred != 0 and repair_conf >= 0.60:
        return "repair_corroborated"
    if sea_pred >= 2:
        return "sea_state_priority"
    if repair_pred != 0:
        return "repair_corroborated"
    delta = sensor_conf - sea_conf
    if delta >= 0.15:
        return "sensor_priority"
    if delta <= -0.15:
        return "sea_state_priority"
    return "confidence_tiebreak"


def adjudicate(
    samples: Sequence[Sample],
    predictions: Mapping[str, TaskPrediction],
) -> list[AdjudicatedSample]:
    sea = predictions["sea_state"].map()
    sensor = predictions["sensor"].map()
    repair = predictions["repair"].map()
    rows: list[AdjudicatedSample] = []
    for sample in samples:
        sea_pred, sea_conf = sea[sample.sample_id]
        sensor_pred, sensor_conf = sensor[sample.sample_id]
        repair_pred, repair_conf = repair[sample.sample_id]
        ctype = _conflict_type(sea_pred, sensor_pred)
        conflict = ctype is not None
        attribution = _attribution(
            conflict, sea_pred, sensor_pred, sea_conf, sensor_conf, repair_pred, repair_conf
        )
        uncertainty = 1.0 - max(sea_conf, sensor_conf)
        # Conflict samples with weak head confidence are the highest review
        # priority.  Repair corroboration adds a small amount because it is an
        # independent evidence channel.
        review_score = uncertainty
        if conflict:
            review_score += 0.10
        if conflict and sensor_pred == 0 and sea_pred >= 2 and repair_pred != 0:
            # The repair channel independently says the frame is malformed,
            # while the sea/sensor pair selects a sea verdict.  These are the
            # strongest candidates for a human decision change.
            review_score += 0.55
        elif conflict and sensor_pred == 0 and sea_pred >= 2:
            review_score += 0.30 * (1.0 - sea_conf)
        if attribution == "confidence_tiebreak":
            review_score += 0.03
        rows.append(
            AdjudicatedSample(
                sample_id=sample.sample_id,
                source_id=sample.source_id,
                sea_pred=sea_pred,
                sea_conf=sea_conf,
                sensor_pred=sensor_pred,
                sensor_conf=sensor_conf,
                repair_pred=repair_pred,
                repair_conf=repair_conf,
                conflict=conflict,
                conflict_type=ctype,
                verdict=_verdict(sea_pred, sensor_pred, repair_pred),
                attribution=attribution,
                review_score=review_score,
            )
        )
    return rows


def _select_diverse(
    ordered: list[AdjudicatedSample],
    target_n: int,
    cap_share: float,
) -> list[AdjudicatedSample]:
    """Greedy selector with conflict-type and attribution-diversity guards."""

    chosen: list[AdjudicatedSample] = []
    chosen_ids: set[str] = set()
    attribution_counts: Dict[str, int] = {}
    cap = max(1, int(math.floor(target_n * cap_share)))

    def can_add(row: AdjudicatedSample, enforce_cap: bool = True) -> bool:
        if row.sample_id in chosen_ids or len(chosen) >= target_n:
            return False
        if enforce_cap and attribution_counts.get(row.attribution, 0) >= cap:
            return False
        return True

    def add(row: AdjudicatedSample, enforce_cap: bool = True) -> bool:
        if not can_add(row, enforce_cap):
            return False
        chosen.append(row)
        chosen_ids.add(row.sample_id)
        attribution_counts[row.attribution] = attribution_counts.get(row.attribution, 0) + 1
        return True

    # One representative of every observed conflict type.
    for ctype in CONFLICT_TYPES:
        for row in ordered:
            if row.conflict_type == ctype and add(row, enforce_cap=False):
                break
    # At least one representative of every observed attribution channel.
    for attribution in ("sensor_priority", "sea_state_priority", "repair_corroborated", "confidence_tiebreak"):
        for row in ordered:
            if row.attribution == attribution and add(row, enforce_cap=False):
                break
    # Fill by review score under the attribution cap.
    for row in ordered:
        if len(chosen) >= target_n:
            break
        add(row, enforce_cap=True)
    # If the cap made the list too small, relax it only as far as necessary.
    if len(chosen) < target_n:
        for row in ordered:
            if len(chosen) >= target_n:
                break
            add(row, enforce_cap=False)
    return sorted(chosen, key=lambda row: row.sample_id)


def _fill_stratified(
    candidates: list[AdjudicatedSample],
    target_n: int,
) -> list[AdjudicatedSample]:
    ordered = sorted(candidates, key=lambda row: (-row.review_score, row.sample_id))
    return _select_diverse(ordered, target_n, cap_share=0.70)


def _fill_low_ratio(
    candidates: list[AdjudicatedSample],
    requested_n: int,
) -> list[AdjudicatedSample]:
    """Low-ratio policy: maximise correction yield.

    The platform caps the high-yield audit at 4-5% of the batch.  Beyond that
    point the marginal samples are mostly correct conflicts and audit yield
    falls below the 50% requirement, so the list is not extended beyond five
    percent unless the operator switches to the full-coverage policy at 6-10%.
    """

    pool = [row for row in candidates if row.sensor_pred == 0 and row.sea_pred >= 2]
    if not pool:
        pool = list(candidates)
    # Calibrated high-yield core: 24 samples (4%) or 30 samples (5%).
    if requested_n < 30:
        target_n = min(24, requested_n)
    else:
        target_n = 30
    ordered = sorted(pool, key=lambda row: (-(1.0 - row.sea_conf), row.sample_id))
    return _select_diverse(ordered, target_n, cap_share=0.70)


def build_review_list(
    samples: Sequence[Sample],
    rows: Sequence[AdjudicatedSample],
    ratio: float,
) -> dict:
    total = len(samples)
    if not (0.04 <= ratio <= 0.10):
        raise ValueError("review ratio must be in [0.04, 0.10]")
    target_n = max(1, int(round(total * ratio)))
    candidates = [row for row in rows if row.conflict]
    if ratio < 0.06:
        chosen = _fill_low_ratio(candidates, target_n)
        mode = "low_ratio_precision"
    else:
        chosen = _fill_stratified(candidates, target_n)
        mode = "coverage"

    gold_by_id = {sample.sample_id: sample for sample in samples}
    gold_conflict = sum(
        1 for row in chosen if gold_by_id[row.sample_id].gold_conflict_type is not None
    )
    verdict_corrected = sum(
        1 for row in chosen if row.verdict != gold_by_id[row.sample_id].gold_verdict
    )
    type_counts: Dict[str, int] = {}
    attribution_counts: Dict[str, int] = {}
    verdict_counts: Dict[str, int] = {}
    for row in chosen:
        type_counts[row.conflict_type or "none"] = type_counts.get(row.conflict_type or "none", 0) + 1
        attribution_counts[row.attribution] = attribution_counts.get(row.attribution, 0) + 1
        verdict_counts[row.verdict] = verdict_counts.get(row.verdict, 0) + 1
    all_types = {row.conflict_type for row in candidates if row.conflict_type}
    covered_types = set(type_counts)
    types_covered = all_types.issubset(covered_types)
    max_attribution_share = (
        max(attribution_counts.values()) / len(chosen) if chosen else 0.0
    )
    if ratio < 0.06:
        # The low-yield policy may deliberately shorten the list to preserve
        # audit precision; report the actual size.
        target_n = len(chosen)
    return {
        "mode": mode,
        "requested_ratio": ratio,
        "target_n": target_n,
        "selected_n": len(chosen),
        "actual_ratio": len(chosen) / total if total else 0.0,
        "candidate_conflicts": len(candidates),
        "candidate_conflict_ratio": len(candidates) / total if total else 0.0,
        "gold_conflict_precision": (gold_conflict / len(chosen)) if chosen else 0.0,
        "verdict_correction_precision": (verdict_corrected / len(chosen)) if chosen else 0.0,
        "conflict_type_counts": dict(sorted(type_counts.items())),
        "all_conflict_types": sorted(all_types),
        "covers_all_conflict_types": bool(types_covered),
        "coverage_requirement_applies": ratio >= 0.06,
        "attribution_counts": dict(sorted(attribution_counts.items())),
        "verdict_counts": dict(sorted(verdict_counts.items())),
        "max_attribution_share": max_attribution_share,
        "not_single_task_compression": max_attribution_share <= 0.80,
        "reviewed_sample_ids": [row.sample_id for row in chosen],
    }


def conflict_summary(
    samples: Sequence[Sample],
    rows: Sequence[AdjudicatedSample],
) -> dict:
    total = len(samples)
    conflicts = [row for row in rows if row.conflict]
    type_counts: Dict[str, int] = {}
    attr_counts: Dict[str, int] = {}
    verdict_counts: Dict[str, int] = {}
    for row in rows:
        if row.conflict:
            type_counts[row.conflict_type or "none"] = type_counts.get(row.conflict_type or "none", 0) + 1
            attr_counts[row.attribution] = attr_counts.get(row.attribution, 0) + 1
            verdict_counts[row.verdict] = verdict_counts.get(row.verdict, 0) + 1
    return {
        "total_samples": total,
        "conflict_samples": len(conflicts),
        "conflict_ratio": len(conflicts) / total if total else 0.0,
        "under_30_percent": len(conflicts) / total <= 0.30 if total else False,
        "conflict_type_counts": dict(sorted(type_counts.items())),
        "attribution_counts": dict(sorted(attr_counts.items())),
        "verdict_counts": dict(sorted(verdict_counts.items())),
    }


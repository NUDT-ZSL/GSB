"""Acceptance metrics: GT box coverage/IoU and scenario anomaly correctness."""

from __future__ import annotations

from typing import Any

from .config import Box
from .synthetic import (
    SCENARIO_NORMAL,
    SCENARIO_SEAL_OFFSET,
    SCENARIO_SEAL_OOB,
    SCENARIO_SEAL_OVERTEXT,
    SCENARIO_SEAL_MISSING,
    SCENARIO_SIGNATURE_MISSING,
)
from .template import (
    CODE_MISSING_SEAL,
    CODE_MISSING_SIGNATURE,
    CODE_SEAL_OUT_OF_BOUNDS,
    CODE_SEAL_OVER_TEXT,
    CODE_SEAL_POSITION_OFFSET,
)


def best_candidate_iou(record: dict[str, Any], class_name: str, gt_box: list[int]) -> tuple[float, str | None]:
    gt = Box.from_list(gt_box)
    best_iou = 0.0
    best_id = None
    for candidate in record.get("candidates", {}).get(class_name, []):
        candidate_box = Box.from_list(candidate["box"])
        iou = gt.iou(candidate_box)
        if iou > best_iou:
            best_iou = iou
            best_id = candidate.get("candidate_id")
    return best_iou, best_id


def evaluate_ground_truth(
    records: list[dict[str, Any]], metas_by_id: dict[str, dict[str, Any]], iou_min: float = 0.5
) -> dict[str, Any]:
    """Match every known GT region to the best output candidate."""
    per_class: dict[str, dict[str, Any]] = {}
    for class_name in ("seal", "signature"):
        rows: list[dict[str, Any]] = []
        ious: list[float] = []
        matched = 0
        total = 0
        for record in records:
            page_id = record["page_id"]
            meta = metas_by_id.get(page_id)
            if meta is None:
                continue
            gt_region = meta.get("ground_truth", {}).get(class_name)
            if not gt_region:
                continue
            total += 1
            iou, candidate_id = best_candidate_iou(
                record, class_name, gt_region["box"]
            )
            hit = iou >= iou_min
            matched += int(hit)
            ious.append(iou)
            rows.append(
                {
                    "page_id": page_id,
                    "scenario": meta.get("scenario"),
                    "gt_box": gt_region["box"],
                    "best_iou": round(iou, 4),
                    "matched": hit,
                    "best_candidate_id": candidate_id,
                }
            )
        per_class[class_name] = {
            "gt_regions": total,
            "matched": matched,
            "coverage": round(matched / total, 4) if total else 1.0,
            "mean_iou": round(sum(ious) / len(ious), 4) if ious else 0.0,
            "min_iou": round(min(ious), 4) if ious else 0.0,
            "iou_threshold": iou_min,
            "pages": rows,
        }
    return per_class


SCENARIO_REQUIRED_CODES: dict[str, list[str]] = {
    SCENARIO_NORMAL: [],
    SCENARIO_SEAL_OFFSET: [CODE_SEAL_POSITION_OFFSET],
    SCENARIO_SEAL_OOB: [CODE_SEAL_OUT_OF_BOUNDS],
    SCENARIO_SEAL_OVERTEXT: [CODE_SEAL_OVER_TEXT],
    SCENARIO_SIGNATURE_MISSING: [CODE_MISSING_SIGNATURE],
    SCENARIO_SEAL_MISSING: [CODE_MISSING_SEAL],
}

# Codes that must not appear on clean normal pages.
NORMAL_FORBIDDEN_CODES = [
    CODE_MISSING_SIGNATURE,
    CODE_MISSING_SEAL,
    CODE_SEAL_OUT_OF_BOUNDS,
    CODE_SEAL_OVER_TEXT,
]


def evaluate_scenario_anomalies(
    records: list[dict[str, Any]], metas_by_id: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    passed = 0
    total = 0
    for record in records:
        page_id = record["page_id"]
        meta = metas_by_id.get(page_id)
        if meta is None:
            continue
        scenario = meta.get("scenario")
        if scenario not in SCENARIO_REQUIRED_CODES:
            continue
        codes = {anomaly["code"] for anomaly in record.get("anomalies", [])}
        required = SCENARIO_REQUIRED_CODES[scenario]
        missing_codes = [code for code in required if code not in codes]
        unexpected: list[str] = []
        if scenario == SCENARIO_NORMAL:
            unexpected = [code for code in NORMAL_FORBIDDEN_CODES if code in codes]
        ok = not missing_codes and not unexpected
        total += 1
        passed += int(ok)
        rows.append(
            {
                "page_id": page_id,
                "scenario": scenario,
                "codes_present": sorted(codes),
                "required_codes": required,
                "missing_codes": missing_codes,
                "unexpected_codes": unexpected,
                "pass": ok,
            }
        )
    return {
        "pages_checked": total,
        "pages_passed": passed,
        "accuracy": round(passed / total, 4) if total else 1.0,
        "rows": rows,
    }

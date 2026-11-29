"""逐分区对比报告、处置清单与回读。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .analysis import dispersion_summary
from .workbench import WorkbenchSession

REPORT_SCHEMA = "ceramic-color-workbench-report/v1"


class ReportValidationError(ValueError):
    pass


def build_report(
    session: WorkbenchSession,
    report_version: int | None = None,
) -> dict[str, Any]:
    analysis = session.analysis
    sorted_regions = sorted(analysis.region_results.values(), key=lambda item: item.region_id)
    over_limit = analysis.sorted_over_limit()
    rank = {result.region_id: index + 1 for index, result in enumerate(over_limit)}
    dispersion = dispersion_summary(analysis)

    regions = []
    rework_items = []
    reshoot_items = []
    for result in sorted_regions:
        item = result.to_report_dict()
        item["over_limit_rank"] = rank.get(result.region_id)
        regions.append(item)
        if result.needs_rework:
            reasons = []
            if result.cause_code in {"recipe_color_shift", "thickness_nonuniformity"}:
                reasons.append(f"{result.cause}，ΔE00={result.delta_e:.2f}")
            rework_items.append(
                {
                    "region_id": result.region_id,
                    "name": result.name,
                    "cause": result.cause,
                    "delta_e_00": round(float(result.delta_e), 4),
                    "reason": "；".join(reasons) or "超出配方容差。",
                }
            )
        if result.needs_reshoot:
            reasons = []
            if result.coverage >= 0.105:
                reasons.append(f"反光覆盖率 {result.coverage:.1%}")
            if result.residual_score >= 0.010:
                reasons.append(f"残余反光 {result.residual_score:.1%}")
            if result.confidence < 0.52:
                reasons.append(f"统计置信度仅 {result.confidence:.2f}")
            if result.cause_code == "reflection_suppressed":
                reasons.append("强反光区域已抑制，建议补拍确认")
            reshoot_items.append(
                {
                    "region_id": result.region_id,
                    "name": result.name,
                    "cause": result.cause,
                    "reflection_coverage": round(float(result.coverage), 6),
                    "delta_e_00": round(float(result.delta_e), 4),
                    "reason": "；".join(reasons) or "统计置信信息不足。",
                }
            )

    verification = session.last_verification
    event_rows = [
        {
            "action": event.action,
            "regions": list(event.regions),
            "verification_ok": bool(event.verification_ok),
            "detail": event.detail,
        }
        for event in session.events
    ]
    return {
        "schema": REPORT_SCHEMA,
        "report_version": int(report_version if report_version is not None else 1),
        "sample_id": analysis.sample_id,
        "image_size": {"width": analysis.shape[1], "height": analysis.shape[0]},
        "thresholds": {
            "delta_e_00": analysis.threshold_delta_e,
            "l_std_after": session.config.l_std_limit,
            "residual_reflection_coverage": session.config.residual_limit,
        },
        "white_balance_gains": {
            name: [round(float(value), 8) for value in analysis.gains[name]]
            for name in ("warm", "cool", "neutral")
        },
        "dispersion": {
            "regions": [
                {
                    "region_id": row["region_id"],
                    "before": round(float(row["before"]), 4),
                    "after": round(float(row["after"]), 4),
                    "reduction": round(float(row["reduction"]), 6),
                }
                for row in dispersion["regions"]
            ],
            "mean_before": round(float(dispersion["mean_before"]), 4),
            "mean_after": round(float(dispersion["mean_after"]), 4),
            "mean_reduction": round(float(dispersion["mean_reduction"]), 6),
            "substantial_drop": bool(dispersion["substantial_drop"]),
        },
        "reflection": {
            "highlight_pixels": int(analysis.highlight_mask.sum()),
            "residual_pixels": int(analysis.residual_mask.sum()),
            "repaired_pixels": int(analysis.repaired_mask.sum()),
            "region_coverage": {
                str(result.region_id): round(float(result.coverage), 6) for result in sorted_regions
            },
        },
        "over_limit_ranking": [
            {
                "rank": rank[result.region_id],
                "region_id": result.region_id,
                "name": result.name,
                "delta_e_00": round(float(result.delta_e), 4),
            }
            for result in over_limit
        ],
        "regions": regions,
        "rework_list": rework_items,
        "reshoot_list": reshoot_items,
        "verification": {
            "attempted": verification is not None,
            "ok": bool(verification.ok) if verification else None,
            "first_mismatch": (
                {"x": verification.first_mismatch[0], "y": verification.first_mismatch[1]}
                if verification and verification.first_mismatch
                else None
            ),
            "mismatch_region": verification.mismatch_region if verification else None,
            "message": verification.message if verification else "尚无增量重算审计。",
        },
        "events": event_rows,
        "warnings": list(analysis.warnings),
    }


def save_report(report: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return path


def validate_report(report: dict[str, Any]) -> None:
    if not isinstance(report, dict):
        raise ReportValidationError("报告根节点必须是 JSON 对象。")
    if report.get("schema") != REPORT_SCHEMA:
        raise ReportValidationError("报告 schema 不匹配，无法回读。")
    required = {
        "sample_id",
        "image_size",
        "thresholds",
        "white_balance_gains",
        "dispersion",
        "reflection",
        "over_limit_ranking",
        "regions",
        "rework_list",
        "reshoot_list",
        "verification",
    }
    missing = sorted(required - set(report))
    if missing:
        raise ReportValidationError("报告缺少字段：" + "、".join(missing))
    if not isinstance(report["regions"], list) or not report["regions"]:
        raise ReportValidationError("报告没有逐分区结果。")
    for item in report["regions"]:
        if not isinstance(item, dict) or "region_id" not in item or "delta_e_00" not in item:
            raise ReportValidationError("逐分区结果字段不完整。")
    if not isinstance(report["rework_list"], list) or not isinstance(report["reshoot_list"], list):
        raise ReportValidationError("返工/补拍清单必须是数组。")


def load_report(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as handle:
            report = json.load(handle)
    except FileNotFoundError as exc:
        raise ReportValidationError(f"报告文件不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise ReportValidationError(f"报告不是有效 JSON：{exc}") from exc
    validate_report(report)
    return report


def save_region_csv(report: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "region_id",
        "name",
        "area_px",
        "area_weight",
        "measured_L",
        "measured_a",
        "measured_b",
        "recipe_L",
        "recipe_a",
        "recipe_b",
        "delta_e_00",
        "reflection_coverage",
        "residual_reflection_score",
        "confidence",
        "cause",
        "over_limit_rank",
        "needs_rework",
        "needs_reshoot",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for region in report["regions"]:
            measured = region["measured_lab"]
            recipe = region["recipe_lab"]
            writer.writerow(
                {
                    "region_id": region["region_id"],
                    "name": region["name"],
                    "area_px": region["area_px"],
                    "area_weight": region["area_weight"],
                    "measured_L": measured[0],
                    "measured_a": measured[1],
                    "measured_b": measured[2],
                    "recipe_L": recipe[0],
                    "recipe_a": recipe[1],
                    "recipe_b": recipe[2],
                    "delta_e_00": region["delta_e_00"],
                    "reflection_coverage": region["reflection_coverage"],
                    "residual_reflection_score": region["residual_reflection_score"],
                    "confidence": region["confidence"],
                    "cause": region["cause"],
                    "over_limit_rank": region["over_limit_rank"] or "",
                    "needs_rework": region["needs_rework"],
                    "needs_reshoot": region["needs_reshoot"],
                }
            )
    return path


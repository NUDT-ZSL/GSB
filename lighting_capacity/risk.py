"""Change-risk grading for triggered scaling decisions."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Sequence

from .utils import parse_datetime, rounded


def _grade_for_decision(
    decision: dict[str, Any],
    config: dict[str, Any],
    incidents: Sequence[dict[str, Any]],
    *,
    evidence_available: bool,
    missing_evidence: Sequence[str],
) -> dict[str, Any]:
    risk_cfg = config["risk"]
    missing = list(missing_evidence)
    current = decision["basis"]["current_load"]
    headroom = decision["basis"]["headroom_pct"]
    if current is None:
        missing.append("current_load")
    if not decision["basis"].get("snapshot_fresh", True):
        missing.append("current_load")
    if headroom is None:
        missing.append("headroom")
    if decision["confidence"] == "low":
        missing.append("reliable_saturation_estimate")
    if not evidence_available:
        missing.append("recent_incident_status_records")

    if missing:
        return {
            "risk_id": f"risk-{decision['dimension'].replace('_', '-')}",
            "decision_id": decision["decision_id"],
            "dimension": decision["dimension"],
            "level": "pending_confirmation",
            "level_label_zh": "待确认",
            "missing_input_categories": sorted(set(missing)),
            "sources": [
                {
                    "category": "evidence_gap",
                    "severity": "blocking",
                    "detail": "inputs required for risk grading are incomplete",
                }
            ],
            "inputs": {
                "incident_count": len(incidents) if evidence_available else None,
                "headroom_pct": headroom,
                "window_remaining_minutes": decision["change_window"].get(
                    "remaining_minutes"
                ),
            },
        }

    high_sources: list[dict[str, Any]] = []
    medium_sources: list[dict[str, Any]] = []
    low_sources: list[dict[str, Any]] = []
    high_headroom = float(risk_cfg["high_risk_headroom_pct"])
    medium_headroom = float(risk_cfg["medium_risk_headroom_pct"])
    high_incidents = int(risk_cfg["high_risk_incident_count"])
    medium_incidents = int(risk_cfg["medium_risk_incident_count"])
    incident_count = len(incidents)
    critical_count = sum(
        1 for incident in incidents if str(incident.get("severity", "")).lower() == "critical"
    )
    remaining = decision["change_window"].get("remaining_minutes")

    if headroom <= high_headroom:
        high_sources.append(
            {
                "category": "headroom",
                "severity": "high",
                "detail": f"headroom {headroom:.2f}% <= high-risk boundary {high_headroom:.2f}%",
            }
        )
    elif headroom <= medium_headroom:
        medium_sources.append(
            {
                "category": "headroom",
                "severity": "medium",
                "detail": f"headroom {headroom:.2f}% <= medium-risk boundary {medium_headroom:.2f}%",
            }
        )
    else:
        low_sources.append(
            {
                "category": "headroom",
                "severity": "low",
                "detail": f"headroom {headroom:.2f}% remains above risk boundaries",
            }
        )

    if incident_count >= high_incidents:
        high_sources.append(
            {
                "category": "recent_incidents",
                "severity": "high",
                "detail": f"{incident_count} recent incidents, {critical_count} critical",
            }
        )
    elif incident_count >= medium_incidents:
        medium_sources.append(
            {
                "category": "recent_incidents",
                "severity": "medium",
                "detail": f"{incident_count} recent incidents observed",
            }
        )
    else:
        low_sources.append(
            {
                "category": "recent_incidents",
                "severity": "low",
                "detail": "no recent incident reaches the medium-risk count",
            }
        )

    if not decision["change_window"].get("allowed", True):
        high_sources.append(
            {
                "category": "change_window",
                "severity": "high",
                "detail": "the proposed scaling plan is outside the allowed change window",
            }
        )
    elif remaining is not None and remaining <= int(
        risk_cfg.get("medium_window_remaining_minutes", 15)
    ):
        medium_sources.append(
            {
                "category": "change_window",
                "severity": "medium",
                "detail": f"only {remaining} minutes remain in the allowed window",
            }
        )
    else:
        low_sources.append(
            {
                "category": "change_window",
                "severity": "low",
                "detail": "allowed change window has adequate remaining time",
            }
        )

    if high_sources:
        level = "high"
        label = "高"
    elif medium_sources:
        level = "medium"
        label = "中"
    else:
        level = "low"
        label = "低"
    return {
        "risk_id": f"risk-{decision['dimension'].replace('_', '-')}",
        "decision_id": decision["decision_id"],
        "dimension": decision["dimension"],
        "level": level,
        "level_label_zh": label,
        "missing_input_categories": [],
        "sources": high_sources + medium_sources + low_sources,
        "inputs": {
            "headroom_pct": rounded(headroom),
            "window_remaining_minutes": remaining,
            "incident_count": incident_count,
            "critical_incident_count": critical_count,
            "risk_thresholds": {
                "high_headroom_pct": high_headroom,
                "medium_headroom_pct": medium_headroom,
                "high_incident_count": high_incidents,
                "medium_incident_count": medium_incidents,
            },
        },
    }


def assess_risk(
    *,
    config: dict[str, Any],
    decision_result: dict[str, Any],
    incidents: Sequence[dict[str, Any]] | None,
) -> dict[str, Any]:
    current_time = parse_datetime(config["window"]["current_time"])
    evidence_available = bool(config["risk"].get("minimum_evidence_available", True))
    evidence_available = evidence_available and incidents is not None
    missing_evidence: list[str] = []
    if incidents is None:
        missing_evidence.append("recent_incident_status_records")

    if incidents is not None:
        lookback = int(config["risk"].get("incident_lookback_minutes", 120))
        window_start = current_time - timedelta(minutes=lookback)
        relevant_incidents = [
            incident
            for incident in incidents
            if window_start <= parse_datetime(incident["time"]) <= current_time
        ]
    else:
        relevant_incidents = []

    assessments: list[dict[str, Any]] = []
    for decision in decision_result["decisions"]:
        if not decision["triggered"] and not decision.get("trigger_unknown"):
            continue
        assessments.append(
            _grade_for_decision(
                decision,
                config,
                relevant_incidents,
                evidence_available=evidence_available,
                missing_evidence=missing_evidence,
            )
        )

    levels = [item["level"] for item in assessments]
    if "high" in levels:
        overall = "high"
    elif "medium" in levels:
        overall = "medium"
    elif "pending_confirmation" in levels:
        overall = "pending_confirmation"
    elif levels:
        overall = "low"
    else:
        overall = "not_applicable"

    return {
        "schema_version": "1.0",
        "current_time": config["window"]["current_time"],
        "overall_level": overall,
        "overall_level_label_zh": {
            "high": "高",
            "medium": "中",
            "low": "低",
            "pending_confirmation": "待确认",
            "not_applicable": "不适用",
        }[overall],
        "assessments": assessments,
        "inputs": {
            "incident_lookback_minutes": int(
                config["risk"].get("incident_lookback_minutes", 120)
            ),
            "relevant_incident_count": len(relevant_incidents)
            if evidence_available
            else None,
            "incident_records_available": evidence_available,
        },
        "missing_input_categories": sorted(
            {
                category
                for assessment in assessments
                for category in assessment["missing_input_categories"]
            }
        ),
    }


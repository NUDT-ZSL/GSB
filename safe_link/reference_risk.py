"""Independent reference calculation for acceptance cross-checking.

This module intentionally does not import the analysis engine.  It recomputes
the published risk formula from each report item and compares the resulting
score and grade.
"""


REFERENCE_ANOMALY_WEIGHTS = {
    "MISSING": 4.0,
    "STALE": 2.0,
    "DUPLICATE": 1.0,
}


def _reference_grade(score):
    if score < 4.0:
        return "LOW"
    if score < 7.0:
        return "MEDIUM"
    if score < 10.0:
        return "HIGH"
    return "CRITICAL"


def recompute_risk(item):
    direct_weight = 2.0 if item["impact_type"] == "DIRECT" else 1.0
    affected_count = int(item["rationale"]["affected_checks_total"])
    impact = direct_weight + min(2.0, 0.25 * affected_count)
    anomaly_weight_sum = 0.0
    for anomaly_type in item["anomaly_types"]:
        anomaly_weight_sum += REFERENCE_ANOMALY_WEIGHTS.get(anomaly_type, 0.0)
    history = int(item["history_occurrences"])
    history_score = min(3.0, 0.5 * history)
    severity = anomaly_weight_sum + history_score
    score = round(impact + severity, 4)
    return {
        "check_id": item["check_id"],
        "impact_score": round(impact, 4),
        "severity_score": round(severity, 4),
        "risk_score": score,
        "risk_grade": _reference_grade(score),
    }


def verify_report(report):
    results = []
    all_match = True
    for item in report.get("risk", {}).get("items", []):
        reference = recompute_risk(item)
        score_match = reference["risk_score"] == item["risk_score"]
        grade_match = reference["risk_grade"] == item["risk_grade"]
        match = score_match and grade_match
        all_match = all_match and match
        results.append(
            {
                "check_id": item["check_id"],
                "reported_score": item["risk_score"],
                "reference_score": reference["risk_score"],
                "reported_grade": item["risk_grade"],
                "reference_grade": reference["risk_grade"],
                "match": match,
            }
        )
    return {
        "ok": all_match,
        "reference": "safe_link.reference_risk independent formula",
        "item_count": len(results),
        "items": results,
    }


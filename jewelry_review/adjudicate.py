"""结合逐规则判定给出每个候选的接受/拒绝裁决。

接受条件：所有启用规则均通过。拒绝时记录全部触发规则的理由编号、规则编号、
人类可读说明与结构化对照证据；主理由编号取配置规则顺序中的第一条违反规则，
保证每个拒绝结论都可回溯到确定依据。
"""

from __future__ import annotations

from typing import Any, Dict, List


def adjudicate(
    candidates: List[Dict[str, Any]],
    rule_result: Dict[str, Any],
    cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    reason_catalog = cfg.get("reason_catalog", {})
    checks_by_candidate = rule_result["checks_by_candidate"]
    adjudications: List[Dict[str, Any]] = []

    for candidate in candidates:
        cid = candidate["candidate_id"]
        checks = checks_by_candidate[cid]
        violated = [check for check in checks if not check["passed"]]
        rejection_reasons = []
        violated_rule_ids: List[str] = []
        for check in violated:
            code = check.get("reason_code") or "REJ_UNKNOWN"
            catalog_entry = reason_catalog.get(code, {})
            violated_rule_ids.append(check["rule_id"])
            rejection_reasons.append({
                "reason_code": code,
                "reason_zh": catalog_entry.get("zh", check["message"]),
                "rule_id": check["rule_id"],
                "rule_title": check["title"],
                "message": check["message"],
                "evidence": check.get("evidence", {}),
            })
        decision = "accept" if not violated else "reject"
        primary = rejection_reasons[0]["reason_code"] if rejection_reasons else None
        adjudication = {
            "candidate_id": cid,
            "image_id": candidate["image_id"],
            "group_id": candidate.get("group_id"),
            "category": candidate["category"],
            "category_zh": cfg["category_catalog"][candidate["category"]]["zh"],
            "bbox_xyxy": candidate["bbox_xyxy"],
            "confidence": candidate["confidence"],
            "source_profile": candidate["source_profile"],
            "decision": decision,
            "decision_basis": "all_enabled_rules_passed" if decision == "accept" else "one_or_more_rules_violated",
            "violated_rule_ids": violated_rule_ids,
            "primary_reason_code": primary,
            "rejection_reasons": rejection_reasons,
            "rule_pass_matrix": {check["rule_id"]: ("pass" if check["passed"] else "violate") for check in checks},
        }
        adjudications.append(adjudication)
    return adjudications


def adjudications_by_id(adjudications: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {a["candidate_id"]: a for a in adjudications}

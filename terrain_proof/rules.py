"""依存树变换规则：主客体颠倒、关系词缺失、方向冲突、术语冲突与评分。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .extraction import Triple, detect_missing_relation
from .glossary import Glossary
from .parser import DepTree

PENALTY_PER_ALERT = 15.0

RULES = {
    "R01": {
        "name": "主客体颠倒",
        "family": "主客体颠倒",
        "penalty": PENALTY_PER_ALERT,
        "reason": "三元组主宾语与术语表标准事实方向相反，疑似主客体颠倒",
    },
    "R02": {
        "name": "关系词缺失",
        "family": "关系词缺失",
        "penalty": PENALTY_PER_ALERT,
        "reason": "句中出现多个地形地物但未检出任何术语表登记的关系词",
    },
    "R03": {
        "name": "关系方向冲突",
        "family": "关系方向冲突",
        "penalty": PENALTY_PER_ALERT,
        "reason": "有向关系的主宾语顺序与术语表登记的标准事实冲突",
    },
    "R04": {
        "name": "关系词术语冲突",
        "family": "术语冲突",
        "penalty": PENALTY_PER_ALERT,
        "reason": "关系词未在术语表登记，或关系词词性/登记用法与术语表冲突",
    },
}


@dataclass(frozen=True)
class Alert:
    rule_id: str
    rule_name: str
    family: str
    severity: str
    penalty: float
    reason: str
    sentence_sid: int
    sentence_text: str
    triple: dict | None
    dependency_path: list[str]
    spans: list[dict]
    evidence: dict

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "family": self.family,
            "severity": self.severity,
            "penalty": self.penalty,
            "reason": self.reason,
            "sentence_sid": self.sentence_sid,
            "sentence_text": self.sentence_text,
            "triple": self.triple,
            "dependency_path": self.dependency_path,
            "spans": self.spans,
            "evidence": self.evidence,
        }


@dataclass
class SentenceVerdict:
    sid: int
    text: str
    alerts: list[Alert] = field(default_factory=list)
    score: float = 100.0

    def to_dict(self) -> dict:
        return {
            "sid": self.sid,
            "text": self.text,
            "score": round(self.score, 4),
            "alert_count": len(self.alerts),
            "alerts": [alert.to_dict() for alert in self.alerts],
        }


def _make_alert(rule_id: str, tree: DepTree, triple: Triple | None,
                evidence: dict, spans: list[dict] | None = None) -> Alert:
    rule = RULES[rule_id]
    return Alert(
        rule_id=rule_id,
        rule_name=rule["name"],
        family=rule["family"],
        severity="high" if rule_id in {"R01", "R03"} else "medium",
        penalty=rule["penalty"],
        reason=rule["reason"],
        sentence_sid=tree.sid,
        sentence_text=tree.text,
        triple=triple.to_dict() if triple is not None else None,
        dependency_path=triple.path if triple is not None else [],
        spans=spans if spans is not None else (triple.spans if triple is not None else []),
        evidence=evidence,
    )


def evaluate_tree(tree: DepTree, triples: list[Triple],
                  glossary: Glossary) -> SentenceVerdict:
    """对单句应用全部规则，告警按 (规则编号, 关系词位置, 主/宾位置) 稳定排序。"""
    alerts: list[Alert] = []

    for triple in triples:
        spec = glossary.lookup_relation(triple.relation_surface)
        object_tok = next(
            (tok for tok in tree.tokens if tok.id == triple.object_token), None
        )
        if not triple.registered or spec is None:
            alerts.append(_make_alert(
                "R04", tree, triple,
                {"relation_surface": triple.relation_surface,
                 "observed": triple.key(),
                 "detail": "关系词未在术语表登记"},
            ))
            continue
        if spec.requires_object and not triple.object:
            alerts.append(_make_alert(
                "R04", tree, triple,
                {"relation_surface": triple.relation_surface,
                 "observed": triple.key(),
                 "detail": "术语表要求宾语但宾语缺失"},
            ))
        if object_tok is not None and object_tok.pos == "DIR" \
                and glossary.lookup_relation(object_tok.form) is None:
            alerts.append(_make_alert(
                "R04", tree, triple,
                {"relation_surface": object_tok.form,
                 "observed": triple.key(),
                 "detail": "方位关系词未在术语表登记"},
            ))

        direction = glossary.canonical_direction(
            triple.subject, triple.relation, triple.object
        )
        if direction == "reverse":
            alerts.append(_make_alert(
                "R01", tree, triple,
                {"canonical": (triple.object, triple.relation, triple.subject),
                 "observed": triple.key()},
            ))
        if (direction == "reverse" and spec.direction == "subject_to_object"):
            alerts.append(_make_alert(
                "R03", tree, triple,
                {"registered_direction": spec.direction,
                 "canonical": (triple.object, triple.relation, triple.subject),
                 "observed": triple.key()},
            ))

    missing = detect_missing_relation(tree, glossary)
    if missing:
        alerts.append(_make_alert(
            "R02", tree, None,
            {"terrain_tokens": missing},
            spans=missing,
        ))

    alerts.sort(key=lambda alert: (
        alert.rule_id,
        alert.evidence.get("observed", ("", "", ""))[0] if alert.triple else "",
        (alert.triple or {}).get("relation_token", 0),
        (alert.triple or {}).get("subject_token", 0),
        (alert.triple or {}).get("object_token", 0),
    ))
    score = max(0.0, 100.0 - sum(alert.penalty for alert in alerts))
    return SentenceVerdict(sid=tree.sid, text=tree.text, alerts=alerts, score=score)


def document_score(verdicts: list[SentenceVerdict]) -> float:
    if not verdicts:
        return 100.0
    return round(sum(verdict.score for verdict in verdicts) / len(verdicts), 4)

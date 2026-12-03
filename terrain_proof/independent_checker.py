"""独立规则校验实现。

与主流程刻意隔离：仅接收已产出的依存树（DepTree 数据）与术语表，
自行重建三元组并只比对三类告警（主客体颠倒/关系词缺失/术语冲突），
随后与主流程告警逐条比对，输出分歧清单以区分依存分析错误与表述问题。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .glossary import Glossary
from .parser import DepToken, DepTree

FAMILIES = ("主客体颠倒", "关系词缺失", "术语冲突")


@dataclass(frozen=True)
class IndependentAlert:
    rule_id: str
    family: str
    sid: int
    triple_key: tuple[str, str, str] | None
    reason: str

    def identity(self) -> tuple:
        return (self.sid, self.family, self.triple_key)

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "family": self.family,
            "sid": self.sid,
            "triple": list(self.triple_key) if self.triple_key else None,
            "reason": self.reason,
        }


@dataclass
class CheckerResult:
    alerts: list[IndependentAlert] = field(default_factory=list)

    def identities(self) -> set[tuple]:
        return {alert.identity() for alert in self.alerts}

    def to_dict(self) -> dict:
        return {"alerts": [alert.to_dict() for alert in self.alerts]}


def _rebuild_triples(tree: DepTree, glossary: Glossary) -> list[tuple[DepToken, DepToken, DepToken, str]]:
    """独立重建：以关系词为锚点取主宾；对坏弧做一次容错回退。

    主流程抽取严格依赖 nsubj/dobj 标注；这里额外允许从 TER 子节点回退，
    以便在依存分析把主宾弧标错时仍能给出独立判断，形成可定位解析错误的分歧。
    """
    rebuilt: list[tuple[DepToken, DepToken, DepToken, str]] = []
    for rel in sorted(tree.tokens, key=lambda tok: tok.id):
        spec = glossary.lookup_relation(rel.form)
        if spec is None and rel.pos not in {"REL", "DIR"}:
            continue
        subj = next((tok for tok in tree.tokens
                     if tok.head == rel.id and tok.deprel == "nsubj"), None)
        dobj = next((tok for tok in tree.tokens
                     if tok.head == rel.id and tok.deprel == "dobj"), None)
        if subj is None or dobj is None:
            fallback = sorted(
                (tok for tok in tree.tokens
                 if tok.head == rel.id and glossary.is_terrain(tok.form)),
                key=lambda tok: tok.id,
            )
            if subj is None and fallback:
                subj = fallback[0]
            if dobj is None and len(fallback) >= 2:
                dobj = fallback[-1]
        if subj is not None and dobj is not None:
            rebuilt.append((subj, rel, dobj, spec.relation if spec else rel.form))
    return rebuilt


def check_tree(tree: DepTree, glossary: Glossary) -> list[IndependentAlert]:
    alerts: list[IndependentAlert] = []

    for subj, rel, dobj, canonical_rel in _rebuild_triples(tree, glossary):
        spec = glossary.lookup_relation(rel.form)
        if spec is None:
            alerts.append(IndependentAlert(
                rule_id="IC-TERM",
                family="术语冲突",
                sid=tree.sid,
                triple_key=(subj.form, canonical_rel, dobj.form),
                reason=f"关系词“{rel.form}”未在术语表登记",
            ))
            continue
        if spec.requires_object and not dobj.form:
            alerts.append(IndependentAlert(
                rule_id="IC-TERM",
                family="术语冲突",
                sid=tree.sid,
                triple_key=(subj.form, canonical_rel, dobj.form),
                reason="术语表要求宾语但宾语缺失",
            ))
        nested_mod = next(
            (tok for tok in tree.tokens
             if tok.head == dobj.id and tok.deprel == "nmod"),
            None,
        )
        if dobj.pos == "DIR" and nested_mod is not None:
            object_form = nested_mod.form + dobj.form
            dir_spec = glossary.lookup_relation(dobj.form)
            if dir_spec is None:
                alerts.append(IndependentAlert(
                    rule_id="IC-TERM",
                    family="术语冲突",
                    sid=tree.sid,
                    triple_key=(subj.form, canonical_rel, object_form),
                    reason=f"方位关系词“{dobj.form}”未在术语表登记",
                ))
            else:
                nested_direction = glossary.canonical_direction(
                    subj.form, dir_spec.relation, nested_mod.form
                )
                if nested_direction == "reverse":
                    alerts.append(IndependentAlert(
                        rule_id="IC-INV",
                        family="主客体颠倒",
                        sid=tree.sid,
                        triple_key=(subj.form, dir_spec.relation, nested_mod.form),
                        reason=(f"标准事实为 {nested_mod.form}-{dir_spec.relation}-{subj.form}，"
                                f"当前句法树主宾顺序相反"),
                    ))
            continue
        direction = glossary.canonical_direction(subj.form, canonical_rel, dobj.form)
        if direction == "reverse":
            alerts.append(IndependentAlert(
                rule_id="IC-INV",
                family="主客体颠倒",
                sid=tree.sid,
                triple_key=(subj.form, canonical_rel, dobj.form),
                reason=(f"标准事实为 {dobj.form}-{canonical_rel}-{subj.form}，"
                        f"当前句法树主宾顺序相反"),
            ))

    terrain = [tok for tok in tree.tokens if glossary.is_terrain(tok.form)]
    registered = [
        tok for tok in tree.tokens
        if tok.pos in {"REL", "DIR"}
    ]
    if len({tok.form for tok in terrain}) >= 2 and not registered:
        alerts.append(IndependentAlert(
            rule_id="IC-MISS",
            family="关系词缺失",
            sid=tree.sid,
            triple_key=None,
            reason="句中存在多个地形地物但句法树无登记关系词",
        ))

    alerts.sort(key=lambda alert: (alert.sid, alert.rule_id,
                                   alert.triple_key or ("", "", "")))
    return alerts


def run_independent_check(trees: list[DepTree], glossary: Glossary) -> CheckerResult:
    result = CheckerResult()
    for tree in sorted(trees, key=lambda item: item.sid):
        result.alerts.extend(check_tree(tree, glossary))
    return result


def diff_with_main(main_alerts: list[dict], independent: CheckerResult) -> dict:
    """比对主流程与独立校验，输出仅一方命中的分歧清单。"""
    main_identities = {
        (alert["sentence_sid"], alert["family"],
         tuple(alert["triple"][k] for k in ("subject", "relation", "object"))
         if alert.get("triple") else None)
        for alert in main_alerts
        if alert["family"] in FAMILIES
    }
    indep_identities = independent.identities()
    only_main = sorted(main_identities - indep_identities)
    only_indep = sorted(indep_identities - main_identities)
    return {
        "families_compared": list(FAMILIES),
        "main_alert_count": len(main_identities),
        "independent_alert_count": len(indep_identities),
        "agreement_count": len(main_identities & indep_identities),
        "only_in_main": [list(item) for item in only_main],
        "only_in_independent": [list(item) for item in only_indep],
        "divergence_count": len(only_main) + len(only_indep),
    }

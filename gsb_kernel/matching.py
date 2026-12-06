"""事件到班组订阅规则的匹配。"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Catalog, Event, Rule


@dataclass(frozen=True)
class MatchHit:
    team_id: str
    rule_id: str


def match_event(event: Event, rules_by_team: dict[str, list[Rule]], catalog: Catalog) -> list[MatchHit]:
    """返回事件在当前订阅快照下命中的全部 (班组, 规则) 对。

    同一班组命中多条规则即构成“订阅规则重叠覆盖”，由归因账目去重。
    """
    type_spec = catalog.event_types[event.event_type]
    hits: list[MatchHit] = []
    for team_id in sorted(rules_by_team.keys()):
        for rule in rules_by_team[team_id]:
            if rule.matches(event.stand, event.event_type, type_spec):
                hits.append(MatchHit(team_id=team_id, rule_id=rule.rule_id))
    return hits


def pick_primary_rule(rules: list[Rule]) -> Rule:
    """多条命中时选择主命中规则：优先级下界高、覆盖更具体者优先，再按 rule_id。"""
    return sorted(rules, key=lambda r: (-r.specificity()[0], -r.specificity()[1], r.rule_id))[0]


def rule_map_by_id(rules: list[Rule]) -> dict[str, Rule]:
    return {r.rule_id: r for r in rules}

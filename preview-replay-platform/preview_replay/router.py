"""渠道染色路由：按规则顺序首条命中；未命中一律拒绝路由。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import Request


@dataclass(frozen=True)
class Assignment:
    request_id: str
    channel: str
    tenant_id: str
    arrival_ms: int
    target_instance: str | None
    rule_id: str | None
    rule_no: int | None
    matched: bool
    route_code: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "channel": self.channel,
            "tenant_id": self.tenant_id,
            "arrival_ms": self.arrival_ms,
            "target_instance": self.target_instance,
            "rule_id": self.rule_id,
            "rule_no": self.rule_no,
            "matched": self.matched,
            "route_code": self.route_code,
            "reason": self.reason,
        }


def route_shadow_one(req: Request, rules: list[dict[str, Any]],
                    rejection: dict[str, Any]) -> Assignment:
    """对单条请求执行染色路由；规则按数组顺序首条命中。"""
    for index, rule in enumerate(rules):
        if req.channel in rule.get("match_channels", []):
            rule_no = index + 1
            return Assignment(
                request_id=req.request_id,
                channel=req.channel,
                tenant_id=req.tenant_id,
                arrival_ms=req.arrival_ms,
                target_instance=rule["instance"],
                rule_id=rule["id"],
                rule_no=rule_no,
                matched=True,
                route_code="COLOR_RULE_HIT",
                reason=f"命中规则序号 R-{rule_no:02d}（{rule['id']}）：{rule.get('reason', '')}",
            )
    return Assignment(
        request_id=req.request_id,
        channel=req.channel,
        tenant_id=req.tenant_id,
        arrival_ms=req.arrival_ms,
        target_instance=None,
        rule_id=None,
        rule_no=None,
        matched=False,
        route_code=rejection.get("code", "ROUTE_REJECTED_NO_COLOR_RULE"),
        reason=(f"{rejection.get('message', '未命中任何染色规则，拒绝路由')}；"
                f"渠道标签 '{req.channel}' 不在全部 {len(rules)} 条规则的 match_channels 中，"
                "不静默落入任意实例"),
    )


def route_all_shadow(requests: list[Request], config: dict[str, Any]) -> dict[str, Assignment]:
    rules = config["routing_rules"]
    rejection = config.get("rejection", {})
    return {req.request_id: route_shadow_one(req, rules, rejection) for req in requests}


def route_all_baseline(requests: list[Request], config: dict[str, Any]) -> dict[str, Assignment]:
    """基线旧版本网关：全渠道轮询到基线实例（独立回放的路由，不使用染色规则）。"""
    instance_ids = [inst["id"] for inst in config["baseline"]["instances"]]
    assignments: dict[str, Assignment] = {}
    for index, req in enumerate(requests):
        target = instance_ids[index % len(instance_ids)]
        assignments[req.request_id] = Assignment(
            request_id=req.request_id,
            channel=req.channel,
            tenant_id=req.tenant_id,
            arrival_ms=req.arrival_ms,
            target_instance=target,
            rule_id=None,
            rule_no=None,
            matched=True,
            route_code="BASELINE_ROUND_ROBIN",
            reason=f"基线版本轮询路由：第 {index + 1} 条请求落点 {target}（策略 round_robin）；"
                   "基线无渠道染色规则、不拒绝未知渠道",
        )
    return assignments


def routing_document(requests: list[Request], assignments: dict[str, Assignment],
                     config: dict[str, Any], mode: str) -> dict[str, Any]:
    if mode == "shadow":
        rule_view = [
            {"rule_no": index + 1, "rule_id": rule["id"], "name": rule.get("name", ""),
             "match_channels": rule["match_channels"], "instance": rule["instance"],
             "reason": rule.get("reason", "")}
            for index, rule in enumerate(config["routing_rules"])
        ]
    else:
        rule_view = [
            {"rule_no": None, "rule_id": None, "name": "基线轮询",
             "match_channels": ["*"], "instance": inst["id"], "reason": "round_robin"}
            for inst in config["baseline"]["instances"]
        ]
    items = [assignments[req.request_id].to_dict() for req in requests]
    hit = sum(1 for item in items if item["matched"] and item["target_instance"] is not None)
    rejected = sum(1 for item in items if item["target_instance"] is None)
    return {
        "schema": "plate-preview-routing/v1",
        "mode": mode,
        "rule_order_note": "染色规则按数组顺序求值，首条命中即落点；未命中归入拒绝路由",
        "rules": rule_view,
        "summary": {"total": len(items), "routed": hit, "rejected": rejected},
        "assignments": items,
    }

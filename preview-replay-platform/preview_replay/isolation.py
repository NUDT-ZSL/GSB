"""副作用写入路径解析与隔离边界判定。

隔离边界由配置声明：
- isolation.whitelist：影子回放允许的存储目标模式（如 shadow-cache://*）
- isolation.prod_storage_prefixes：生产预览缓存前缀
- isolation.boundary_rules：生产写入 / 跨租户共享 / 租户段错配 / 白名单外 四类边界规则

本模块只做纯判定，不产生任何真实 IO。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .model import Request
from .util import short_fingerprint

TENANT_SEGMENT_RE = re.compile(r"/tenant/([^/]+)")


@dataclass
class WriteRecord:
    write_id: str
    mode: str
    request_id: str
    channel: str
    tenant_id: str
    routed_instance: str
    write_rule_id: str | None
    write_rule_name: str | None
    target: str
    target_store: str
    target_host: str
    visibility: str
    kind: str
    produced_at_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "write_id": self.write_id,
            "mode": self.mode,
            "request_id": self.request_id,
            "channel": self.channel,
            "tenant_id": self.tenant_id,
            "routed_instance": self.routed_instance,
            "write_rule_id": self.write_rule_id,
            "write_rule_name": self.write_rule_name,
            "target": self.target,
            "target_store": self.target_store,
            "target_host": self.target_host,
            "visibility": self.visibility,
            "write_kind": self.kind,
            "produced_at_ms": self.produced_at_ms,
        }


def _condition_matches(when: dict[str, Any], req: Request) -> bool:
    if not isinstance(when, dict) or not when:
        return False
    if when.get("match_all") is True:
        return True
    for key, expected in when.items():
        if key == "match_all":
            continue
        if key.startswith("body."):
            actual = req.body.get(key[len("body."):])
        elif key == "tenant_id":
            actual = req.tenant_id
        elif key == "channel":
            actual = req.channel
        else:
            actual = None
        if actual != expected:
            return False
    return True


def _split_target(target: str) -> tuple[str, str]:
    if "://" in target:
        scheme, rest = target.split("://", 1)
        host = rest.split("/", 1)[0]
        return scheme, host
    return target.split("/", 1)[0], ""


def resolve_write(config: dict[str, Any], mode: str, req: Request,
                  routed_instance: str, produced_at_ms: int) -> WriteRecord:
    """按 write_routing 规则顺序首条匹配，解析本次请求的缓存副作用目标。"""
    rules = config["write_routing"][mode]
    matched_rule = None
    for rule in rules:
        if _condition_matches(rule.get("when", {}), req):
            matched_rule = rule
            break

    cache_key = f"CK-{short_fingerprint(req.body, 12)}"
    if matched_rule is not None:
        template = matched_rule["target"]
        visibility = matched_rule.get("visibility", "tenant-private")
        rule_id = matched_rule["id"]
        rule_name = matched_rule.get("name", "")
    else:
        template = "shadow-cache://{instance}/tenant/{tenant_id}/{request_id}" if mode == "shadow" \
            else "prod-preview-cache://{baseline_instance}/tenant/{tenant_id}/{request_id}"
        visibility = "tenant-private"
        rule_id = None
        rule_name = "未匹配写入规则，使用默认租户私有路径"

    target = template.format(
        instance=routed_instance or "unknown-instance",
        baseline_instance=routed_instance or "unknown-baseline",
        tenant_id=req.tenant_id,
        request_id=req.request_id,
        channel=req.channel,
        cache_key=cache_key,
    )
    store, host = _split_target(target)
    kind = "shared_namespace" if visibility == "shared" else "tenant_private_cache"
    return WriteRecord(
        write_id=f"W-{mode}-{req.request_id}",
        mode=mode,
        request_id=req.request_id,
        channel=req.channel,
        tenant_id=req.tenant_id,
        routed_instance=routed_instance,
        write_rule_id=rule_id,
        write_rule_name=rule_name,
        target=target,
        target_store=store,
        target_host=host,
        visibility=visibility,
        kind=kind,
        produced_at_ms=produced_at_ms,
    )


def _pattern_matches(pattern: str, target: str) -> bool:
    if pattern.endswith("*"):
        return target.startswith(pattern[:-1])
    return target == pattern


def _boundary_rule(isolation: dict[str, Any], kind: str) -> dict[str, Any] | None:
    for rule in isolation.get("boundary_rules", []):
        if rule.get("kind") == kind:
            return rule
    return None


def evaluate_isolation(writes: list[WriteRecord], isolation: dict[str, Any],
                       requests_by_id: dict[str, Request]) -> list[dict[str, Any]]:
    """对影子回放的全部写入记录做隔离判定，返回违规证据列表（按产生时刻排序）。"""
    whitelist = isolation.get("whitelist", [])
    prod_prefixes = isolation.get("prod_storage_prefixes", [])
    violations: list[dict[str, Any]] = []

    for write in writes:
        req = requests_by_id.get(write.request_id)
        arrival_ms = req.arrival_ms if req else None
        whitelist_hit = None
        for entry in whitelist:
            if entry.get("effect", "allow") == "allow" and \
                    _pattern_matches(entry["pattern"], write.target):
                whitelist_hit = entry
                break
        is_prod = any(write.target.startswith(prefix) for prefix in prod_prefixes)

        def add_violation(kind: str, rule: dict[str, Any] | None, hit_desc: str,
                          extra: dict[str, Any] | None = None):
            violations.append({
                "violation_id": None,  # 排序后统一编号
                "request_id": write.request_id,
                "channel": write.channel,
                "tenant_id": write.tenant_id,
                "arrival_ms": arrival_ms,
                "produced_at_ms": write.produced_at_ms,
                "routed_instance": write.routed_instance,
                "write_rule_id": write.write_rule_id,
                "target_store": write.target_store,
                "target_host": write.target_host,
                "target": write.target,
                "visibility": write.visibility,
                "boundary_rule_id": rule["id"] if rule else f"UNDECLARED-{kind}",
                "boundary_kind": kind,
                "severity": rule.get("severity", "blocker") if rule else "blocker",
                "matched_boundary_rule": (f"{rule['id']} {rule.get('description', '')}"
                                          if rule else hit_desc),
                "hit_evidence": hit_desc,
                "evidence": (
                    f"请求 {write.request_id}（渠道 {write.channel}，租户 {write.tenant_id}，"
                    f"到达 {arrival_ms}ms，写入产生于 {write.produced_at_ms}ms，落点实例 "
                    f"{write.routed_instance}）的副作用写入目标为 {write.target}；"
                    f"{hit_desc}"
                ),
                "detail": extra or {},
            })

        if is_prod:
            rule = _boundary_rule(isolation, "prod_storage_write")
            add_violation(
                "prod_storage_write", rule,
                f"目标命中生产存储前缀 {prod_prefixes}；隔离白名单仅允许 "
                f"{[w['pattern'] for w in whitelist]}，影子侧写入生产预览缓存",
                {"whitelist_patterns": [w["pattern"] for w in whitelist]})
        elif whitelist_hit is None:
            rule = _boundary_rule(isolation, "storage_not_whitelisted")
            add_violation(
                "storage_not_whitelisted", rule,
                f"目标 {write.target} 不匹配任何白名单 allow 模式 "
                f"{[w['pattern'] for w in whitelist]}")

        is_shared = write.visibility == "shared" or "/shared/" in write.target
        if is_shared:
            rule = _boundary_rule(isolation, "cross_tenant_visibility")
            add_violation(
                "cross_tenant_visibility", rule,
                "写入目标位于 /shared/ 共享命名空间或 visibility=shared，"
                "对多个租户可见，违反按租户隔离的可见性边界")

        tenant_match = TENANT_SEGMENT_RE.search(write.target)
        if tenant_match and tenant_match.group(1) != write.tenant_id:
            rule = _boundary_rule(isolation, "tenant_scope_mismatch")
            add_violation(
                "tenant_scope_mismatch", rule,
                f"目标路径租户段 '{tenant_match.group(1)}' 与请求租户标识 "
                f"'{write.tenant_id}' 不一致，存在跨租户可见/错写风险")

    violations.sort(key=lambda v: (v["produced_at_ms"], v["request_id"], v["boundary_rule_id"]))
    for index, violation in enumerate(violations, start=1):
        violation["violation_id"] = f"V-{index:04d}"
    return violations


def violation_summary(violations: list[dict[str, Any]]) -> dict[str, Any]:
    by_kind: dict[str, int] = {}
    distinct_requests: set[str] = set()
    for violation in violations:
        by_kind[violation["boundary_kind"]] = by_kind.get(violation["boundary_kind"], 0) + 1
        distinct_requests.add(violation["request_id"])
    return {
        "violation_count": len(violations),
        "distinct_request_count": len(distinct_requests),
        "distinct_request_ids": sorted(distinct_requests),
        "by_boundary_kind": by_kind,
        "blocker_count": sum(1 for v in violations if v.get("severity") == "blocker"),
    }

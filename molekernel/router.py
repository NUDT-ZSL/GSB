"""推理请求路由、就绪裁决与谱系回退。

路由只信任三类事实：清单/完整性校验结论、就绪探测结果与实际驻留集合。
目标版本任一条件不满足都不会被直连；沿父版本链寻找最近可用制品，
找不到时给出 WAIT 或 UNSERVICEABLE，绝不伪造回退目标。
"""

from __future__ import annotations

from .models import (
    ROUTE_DIRECT,
    ROUTE_FALLBACK,
    ROUTE_UNSERVICEABLE,
    ROUTE_WAIT,
    STATE_UNSERVICEABLE,
    STATE_WAIT,
    FallbackDecision,
    RouteRecord,
)


def _reject_reasons(
    version: str,
    unloadable: set[str],
    readiness: dict[str, bool],
    resident: set[str],
) -> list[str]:
    reasons: list[str] = []
    if version in unloadable:
        reasons.append("版本未通过完整性/元数据校验，不可加载")
    if not readiness.get(version, False):
        reasons.append("就绪探测未通过，版本尚未就绪")
    if version not in resident:
        reasons.append("版本不在节点实际驻留集合内")
    return reasons


def _eligible(
    version: str,
    unloadable: set[str],
    readiness: dict[str, bool],
    resident: set[str],
) -> bool:
    return (
        version not in unloadable
        and readiness.get(version, False)
        and version in resident
    )


def _fallback_chain(target: str, lineage: dict[str, str | None]) -> list[str]:
    chain: list[str] = []
    current = lineage.get(target)
    seen = {target}
    while current is not None and current not in seen:
        chain.append(current)
        seen.add(current)
        current = lineage.get(current)
    return chain


def route_requests(
    requests: list[dict],
    lineage: dict[str, str | None],
    unloadable_versions: list[str],
    readiness: dict[str, bool],
    resident_versions: list[str],
) -> dict:
    """生成逐请求路由表、回退裁决、等待与不可服务清单。"""

    unloadable = set(unloadable_versions)
    resident = set(resident_versions)
    routes: list[RouteRecord] = []
    fallback_decisions: list[FallbackDecision] = []
    waiting: list[dict] = []
    unserviceable: list[dict] = []

    for seq, request in enumerate(requests, start=1):
        request_id = request["request_id"]
        batch_id = request["molecule_batch_id"]
        target = request["declared_version"]
        target_reasons = _reject_reasons(target, unloadable, readiness, resident)

        if not target_reasons:
            routes.append(
                RouteRecord(
                    seq=seq,
                    request_id=request_id,
                    molecule_batch_id=batch_id,
                    declared_version=target,
                    selected_version=target,
                    route_basis=ROUTE_DIRECT,
                    reason="目标版本可加载、已就绪且实际驻留",
                )
            )
            continue

        chain = _fallback_chain(target, lineage)
        selected = next(
            (
                ancestor
                for ancestor in chain
                if _eligible(ancestor, unloadable, readiness, resident)
            ),
            None,
        )

        if selected is not None:
            reason = (
                "目标版本拒绝分发: "
                + "；".join(target_reasons)
                + f"；沿谱系回退至最近可用版本 {selected}"
            )
            routes.append(
                RouteRecord(
                    seq=seq,
                    request_id=request_id,
                    molecule_batch_id=batch_id,
                    declared_version=target,
                    selected_version=selected,
                    route_basis=ROUTE_FALLBACK,
                    reason=reason,
                    fallback_chain=chain,
                )
            )
            fallback_decisions.append(
                FallbackDecision(
                    request_id=request_id,
                    rejected_version=target,
                    reject_reasons=target_reasons,
                    chain=chain,
                    selected_version=selected,
                    basis=ROUTE_FALLBACK,
                )
            )
            continue

        # 目标只是尚未就绪，且整条父链都没有可用版本时允许等待新版本。
        target_not_ready = not readiness.get(target, False)
        target_loadable = target not in unloadable
        if target_not_ready and target_loadable and target in resident:
            basis = ROUTE_WAIT
            selected_value = STATE_WAIT
            reason = (
                "目标版本已驻留但尚未就绪，且无可用祖先版本，记录等待而非分发"
            )
            waiting.append(
                {
                    "request_id": request_id,
                    "molecule_batch_id": batch_id,
                    "declared_version": target,
                    "reason": reason,
                }
            )
        else:
            basis = ROUTE_UNSERVICEABLE
            selected_value = STATE_UNSERVICEABLE
            reason = (
                "目标版本拒绝分发: "
                + "；".join(target_reasons)
                + "；谱系链无任何可加载、已就绪且驻留的版本"
            )
            unserviceable.append(
                {
                    "request_id": request_id,
                    "molecule_batch_id": batch_id,
                    "declared_version": target,
                    "reason": reason,
                }
            )

        routes.append(
            RouteRecord(
                seq=seq,
                request_id=request_id,
                molecule_batch_id=batch_id,
                declared_version=target,
                selected_version=selected_value,
                route_basis=basis,
                reason=reason,
                fallback_chain=chain,
            )
        )

    return {
        "routes": [record.to_dict() for record in routes],
        "fallback_decisions": [decision.to_dict() for decision in fallback_decisions],
        "waiting": waiting,
        "unserviceable": unserviceable,
    }

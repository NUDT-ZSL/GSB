"""Aggregate per-team isolation reports and acceptance reconciliation."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .models import (
    AccountInventory,
    Decision,
    DeliveryRecord,
    LoadError,
    NormalizedRequest,
    TeamReport,
    Violation,
)


@dataclass(frozen=True)
class ReportBundle:
    report: Mapping[str, Any]
    team_reports: tuple[TeamReport, ...]


def _ordered_teams(
    inventory: AccountInventory,
    requests: Iterable[NormalizedRequest],
    errors: Iterable[LoadError],
) -> tuple[str, ...]:
    teams = list(inventory.teams)
    for request in requests:
        if request.source_team not in teams:
            teams.append(request.source_team)
        if request.target_team not in teams:
            teams.append(request.target_team)
    for error in errors:
        if error.team not in teams:
            teams.append(error.team)
    return tuple(teams)


def build_report(
    *,
    inventory: AccountInventory,
    requests: Sequence[NormalizedRequest],
    errors: Sequence[LoadError],
    decisions: Sequence[Decision],
    violations: Sequence[Violation],
    deliveries: Sequence[DeliveryRecord],
    seed: int,
    run_id: str,
    simulator_snapshot: Mapping[str, Any] | None = None,
) -> ReportBundle:
    teams = _ordered_teams(inventory, requests, errors)
    request_by_id = {request.request_id: request for request in requests}
    decision_by_id = {decision.request_id: decision for decision in decisions}
    delivery_by_id = {delivery.request_id: delivery for delivery in deliveries}
    violation_by_id = {violation.request_id: violation for violation in violations}

    team_reports: list[TeamReport] = []
    for team in teams:
        team_requests = [
            request for request in requests if request.source_team == team
        ]
        team_request_ids = {request.request_id for request in team_requests}
        team_decisions = [
            decision_by_id[request_id]
            for request_id in team_request_ids
            if request_id in decision_by_id
        ]
        team_deliveries = [
            delivery_by_id[request_id]
            for request_id in team_request_ids
            if request_id in delivery_by_id
        ]
        team_violations = [
            violation_by_id[request_id]
            for request_id in team_request_ids
            if request_id in violation_by_id
        ]
        team_errors = [error for error in errors if error.team == team]

        admitted_count = sum(1 for decision in team_decisions if decision.admitted)
        subscription_intercepted = sum(
            1
            for request in team_requests
            if request.wants_subscription
            and decision_by_id[request.request_id].subscription_admitted is False
        )
        write_intercepted = sum(
            1
            for request in team_requests
            if request.wants_write
            and decision_by_id[request.request_id].write_admitted is False
        )
        delivered_count = sum(1 for delivery in team_deliveries if delivery.delivered)
        delivery_failed_count = sum(
            1 for delivery in team_deliveries if delivery.status == "failed"
        )
        not_admitted_count = sum(
            1 for delivery in team_deliveries if delivery.status == "not_delivered"
        )

        team_reports.append(
            TeamReport(
                team=team,
                valid_request_count=len(team_requests),
                admitted_count=admitted_count,
                subscription_intercepted_count=subscription_intercepted,
                write_intercepted_count=write_intercepted,
                load_error_count=len(team_errors),
                violation_count=len(team_violations),
                subscription_violation_count=sum(
                    1
                    for violation in team_violations
                    if violation.subscription_violation
                ),
                write_violation_count=sum(
                    1 for violation in team_violations if violation.write_violation
                ),
                delivered_count=delivered_count,
                delivery_failed_count=delivery_failed_count,
                not_admitted_count=not_admitted_count,
            )
        )

    valid_request_count = len(requests)
    load_error_count = len(errors)
    admitted_count = sum(1 for decision in decisions if decision.admitted)
    not_admitted_count = sum(
        1 for delivery in deliveries if delivery.status == "not_delivered"
    )
    delivered_count = sum(1 for delivery in deliveries if delivery.delivered)
    delivery_failed_count = sum(
        1 for delivery in deliveries if delivery.status == "failed"
    )
    subscription_intercepted_count = sum(
        1
        for request in requests
        if request.wants_subscription
        and decision_by_id[request.request_id].subscription_admitted is False
    )
    write_intercepted_count = sum(
        1
        for request in requests
        if request.wants_write
        and decision_by_id[request.request_id].write_admitted is False
    )
    violation_types = Counter(
        violation_type
        for violation in violations
        for violation_type in violation.violation_types
    )

    cross_team_subscription_violations = sum(
        1
        for violation in violations
        if violation.cross_team and violation.subscription_violation
    )
    cross_team_write_violations = sum(
        1
        for violation in violations
        if violation.cross_team and violation.write_violation
    )
    cross_team_subscription_exposures = sum(
        1
        for request in requests
        if request.source_team != request.target_team
        and request.wants_subscription
        and decision_by_id[request.request_id].admitted
    )
    admitted_delivery_failures = sum(
        1
        for request in requests
        if decision_by_id[request.request_id].admitted
        and delivery_by_id[request.request_id].status == "failed"
    )
    channel_missing_interceptions = sum(
        1
        for decision in decisions
        if "channel_not_found" in decision.reason_code and not decision.admitted
    )

    recommendation, recommendation_code, recommendation_reason = _recommend(
        cross_team_subscription_violations=cross_team_subscription_violations,
        cross_team_write_violations=cross_team_write_violations,
        cross_team_subscription_exposures=cross_team_subscription_exposures,
        admitted_delivery_failures=admitted_delivery_failures,
        channel_missing_interceptions=channel_missing_interceptions,
        load_error_count=load_error_count,
    )

    summary = {
        "valid_request_count": valid_request_count,
        "load_error_count": load_error_count,
        "admitted_count": admitted_count,
        "not_admitted_count": not_admitted_count,
        "delivery_count": len(deliveries),
        "delivered_count": delivered_count,
        "delivery_failed_count": delivery_failed_count,
        "not_delivered_count": not_admitted_count,
        "violation_request_count": len(violations),
        "violation_type_counts": {
            "subscription": violation_types.get("subscription", 0),
            "write": violation_types.get("write", 0),
        },
        "subscription_intercepted_count": subscription_intercepted_count,
        "write_intercepted_count": write_intercepted_count,
        "cross_team_subscription_violation_count": cross_team_subscription_violations,
        "cross_team_write_violation_count": cross_team_write_violations,
        "cross_team_subscription_exposure_count": cross_team_subscription_exposures,
    }

    team_dicts = [team_report.to_dict() for team_report in team_reports]
    reconciliation = _reconcile(
        requests=requests,
        errors=errors,
        decisions=decisions,
        violations=violations,
        deliveries=deliveries,
        team_reports=team_reports,
    )
    report = {
        "run_id": run_id,
        "seed": seed,
        "summary": summary,
        "teams": team_dicts,
        "recommendation": recommendation,
        "recommendation_code": recommendation_code,
        "recommendation_reason": recommendation_reason,
        "recommendation_factors": {
            "cross_team_subscription_violations": cross_team_subscription_violations,
            "cross_team_write_violations": cross_team_write_violations,
            "cross_team_subscription_exposures": cross_team_subscription_exposures,
            "admitted_delivery_failures": admitted_delivery_failures,
            "channel_missing_interceptions": channel_missing_interceptions,
            "load_errors": load_error_count,
        },
        "reconciliation": reconciliation,
        "simulator": dict(simulator_snapshot or {}),
    }
    return ReportBundle(report=report, team_reports=tuple(team_reports))


def _recommend(
    *,
    cross_team_subscription_violations: int,
    cross_team_write_violations: int,
    cross_team_subscription_exposures: int,
    admitted_delivery_failures: int,
    channel_missing_interceptions: int,
    load_error_count: int,
) -> tuple[str, str, str]:
    if cross_team_subscription_exposures:
        return (
            "阻断",
            "BLOCK",
            "存在已被准入的跨班组订阅，隔离可见性边界已被穿透",
        )
    if cross_team_subscription_violations:
        return (
            "阻断",
            "BLOCK",
            "存在跨班组订阅违规证据，需先修复可见性边界后再放行",
        )
    if cross_team_write_violations:
        return (
            "有条件放行",
            "CONDITIONAL_RELEASE",
            "跨班组写入尝试均被拦截，但需复核白名单后再放行",
        )
    if admitted_delivery_failures or channel_missing_interceptions:
        return (
            "有条件放行",
            "CONDITIONAL_RELEASE",
            "存在通过裁决但无实际落点的请求，需补齐影子通道或账号绑定",
        )
    if load_error_count:
        return (
            "有条件放行",
            "CONDITIONAL_RELEASE",
            "隔离边界未发现违规，但存在装载错误，需补正输入后复跑",
        )
    return ("放行", "RELEASE", "未发现跨班组订阅或写入违规，且全部投递有落点")


def _check(name: str, expected: Any, actual: Any) -> dict[str, Any]:
    return {"name": name, "expected": expected, "actual": actual, "ok": expected == actual}


def _reconcile(
    *,
    requests: Sequence[NormalizedRequest],
    errors: Sequence[LoadError],
    decisions: Sequence[Decision],
    violations: Sequence[Violation],
    deliveries: Sequence[DeliveryRecord],
    team_reports: Sequence[TeamReport],
) -> Mapping[str, Any]:
    decision_by_id = {decision.request_id: decision for decision in decisions}
    checks = [
        _check("requests_equal_decisions", len(requests), len(decisions)),
        _check("requests_equal_deliveries", len(requests), len(deliveries)),
        _check(
            "delivery_statuses_cover_all",
            len(deliveries),
            sum(
                1
                for delivery in deliveries
                if delivery.status in {"delivered", "failed", "not_delivered"}
            ),
        ),
        _check(
            "admitted_equal_delivered_plus_failed",
            sum(1 for decision in decisions if decision.admitted),
            sum(1 for delivery in deliveries if delivery.status in {"delivered", "failed"}),
        ),
        _check(
            "not_admitted_equal_not_delivered",
            sum(1 for decision in decisions if not decision.admitted),
            sum(1 for delivery in deliveries if delivery.status == "not_delivered"),
        ),
        _check(
            "team_request_count_sum",
            len(requests),
            sum(report.valid_request_count for report in team_reports),
        ),
        _check(
            "team_load_error_sum",
            len(errors),
            sum(report.load_error_count for report in team_reports),
        ),
        _check(
            "team_admitted_sum",
            sum(1 for decision in decisions if decision.admitted),
            sum(report.admitted_count for report in team_reports),
        ),
        _check(
            "team_violation_sum",
            len(violations),
            sum(report.violation_count for report in team_reports),
        ),
        _check(
            "subscription_interception_equals_violation_evidence",
            sum(
                1
                for request in requests
                if request.wants_subscription
                and decision_by_id[request.request_id].subscription_admitted is False
            ),
            sum(
                1
                for violation in violations
                if violation.subscription_violation
            ),
        ),
        _check(
            "write_interception_equals_violation_evidence",
            sum(
                1
                for request in requests
                if request.wants_write
                and decision_by_id[request.request_id].write_admitted is False
            ),
            sum(1 for violation in violations if violation.write_violation),
        ),
        _check(
            "team_delivery_status_sum",
            len(deliveries),
            sum(
                report.delivered_count
                + report.delivery_failed_count
                + report.not_admitted_count
                for report in team_reports
            ),
        ),
    ]
    return {
        "ok": all(check["ok"] for check in checks),
        "checks": checks,
    }

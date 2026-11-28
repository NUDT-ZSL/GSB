"""Map service failures onto spare-parts business stages and stations."""

from __future__ import annotations

from typing import Any


STAGE_LABELS = {
    "query": {"label": "备件目录查询", "effect": "查询不可用"},
    "order_acceptance": {"label": "订单受理", "effect": "订单拒绝"},
    "transfer_dispatch": {"label": "调拨派发", "effect": "调拨停滞"},
}


def _stage_loss(
    service_ids: list[str],
    stage: str,
    services: dict[str, dict[str, Any]],
) -> tuple[float, bool, list[dict[str, Any]]]:
    lost_weight = 0.0
    required_lost = False
    contributors: list[dict[str, Any]] = []
    for service_id in service_ids:
        service = services[service_id]
        registration = service["stages"].get(stage)
        if registration is None or registration["weight"] <= 0:
            continue
        lost_weight += registration["weight"]
        required_lost = required_lost or registration["required"]
        contributors.append(
            {
                "service_id": service_id,
                "weight": registration["weight"],
                "required": registration["required"],
            }
        )
    loss = 1.0 if required_lost else min(1.0, lost_weight)
    return round(loss, 6), required_lost or loss >= 1.0, contributors


def map_business_impact(scenario: dict[str, Any], affected_services: list[str]) -> dict[str, Any]:
    """Summarize lost availability by stage and by service station."""

    services = scenario["services"]
    stages = scenario["policy"]["business_stages"]
    affected = sorted(set(affected_services))
    stage_summary: dict[str, dict[str, Any]] = {}
    stations: dict[str, dict[str, Any]] = {}
    all_affected_stations: set[str] = set()
    total_stage_loss = 0.0

    for stage in stages:
        loss, unavailable, contributors = _stage_loss(affected, stage, services)
        contributor_ids = [item["service_id"] for item in contributors]
        station_union: set[str] = set()
        for service_id in contributor_ids:
            station_union.update(services[service_id]["stations"])
        labels = STAGE_LABELS.get(stage, {"label": stage, "effect": f"{stage} unavailable"})
        stage_summary[stage] = {
            "stage": stage,
            "label": labels["label"],
            "business_effect": labels["effect"],
            "availability_loss_ratio": loss,
            "unavailable": unavailable,
            "required_service_lost": any(
                item["required"] for item in contributors
            ),
            "affected_services": contributor_ids,
            "service_weights": contributors,
            "affected_station_count": len(station_union),
            "affected_stations": sorted(station_union),
        }
        all_affected_stations.update(station_union)
        total_stage_loss += loss

    for service_id in affected:
        service = services[service_id]
        if not any(
            stage in service["stages"] and service["stages"][stage]["weight"] > 0
            for stage in stages
        ):
            continue
        for station in service["stations"]:
            stations.setdefault(
                station,
                {
                    "station": station,
                    "affected_services": [],
                    "stage_loss": {},
                    "unavailable_stages": [],
                    "affected": True,
                },
            )
            stations[station]["affected_services"].append(service_id)

    for station, summary in stations.items():
        station_services = sorted(summary["affected_services"])
        for stage in stages:
            loss, unavailable, _ = _stage_loss(station_services, stage, services)
            if loss > 0:
                summary["stage_loss"][stage] = {
                    "availability_loss_ratio": loss,
                    "unavailable": unavailable,
                }
            if unavailable:
                summary["unavailable_stages"].append(stage)

    for summary in stations.values():
        summary["affected_services"] = sorted(set(summary["affected_services"]))
        summary["unavailable_stages"] = sorted(set(summary["unavailable_stages"]))
        summary["stage_loss"] = dict(sorted(summary["stage_loss"].items()))
        summary["unavailable"] = bool(summary["affected_services"])

    return {
        "stage_summary": stage_summary,
        "station_summary": dict(sorted(stations.items())),
        "affected_station_count": len(all_affected_stations),
        "affected_stations": sorted(all_affected_stations),
        "total_stage_availability_loss": round(total_stage_loss, 6),
    }

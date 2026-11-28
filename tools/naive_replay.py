#!/usr/bin/env python3
"""Independent naive replay used to cross-check the incremental engine.

This file deliberately does not import ``spares_sre``. For event k it
reconstructs state by replaying events 1..k from the initial state, then
performs a fresh graph walk. It is slower and more repetitive than the engine
on purpose.
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
from pathlib import Path
from typing import Any


STAGE_ALIASES = {
    "query": "query",
    "catalog_query": "query",
    "查询": "query",
    "order": "order_acceptance",
    "order_acceptance": "order_acceptance",
    "order_intake": "order_acceptance",
    "订单受理": "order_acceptance",
    "transfer": "transfer_dispatch",
    "dispatch": "transfer_dispatch",
    "transfer_dispatch": "transfer_dispatch",
    "调拨派发": "transfer_dispatch",
}

STAGE_LABELS = {
    "query": {"label": "备件目录查询", "effect": "查询不可用"},
    "order_acceptance": {"label": "订单受理", "effect": "订单拒绝"},
    "transfer_dispatch": {"label": "调拨派发", "effect": "调拨停滞"},
}


def _number(value: Any, default: float | None = None) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(result):
        return default
    return result


def _stage_name(value: Any) -> str:
    text = str(value or "").strip()
    return STAGE_ALIASES.get(text.lower(), STAGE_ALIASES.get(text, text))


def _stages(raw: Any) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        source = raw.items()
    elif isinstance(raw, list):
        source = []
        for entry in raw:
            if isinstance(entry, str):
                source.append((entry, {"weight": 1.0, "required": True}))
            elif isinstance(entry, dict):
                source.append((entry.get("stage", entry.get("name", "")), entry))
    else:
        return result
    for raw_stage, spec in source:
        stage = _stage_name(raw_stage)
        if not stage:
            continue
        if isinstance(spec, (int, float)):
            weight = float(spec)
            required = weight >= 1.0
        elif isinstance(spec, dict):
            weight = _number(spec.get("weight"), 1.0) or 0.0
            required = bool(spec.get("required", weight >= 1.0))
        else:
            weight = 1.0
            required = True
        result[stage] = {
            "weight": round(max(0.0, min(1.0, weight)), 6),
            "required": required,
        }
    return result


def _stations(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return sorted({str(item) for item in raw})
    return []


def _time_key(value: Any) -> tuple[int, Any]:
    try:
        if isinstance(value, bool):
            raise ValueError
        return (0, float(value))
    except (TypeError, ValueError):
        return (1, str(value))


def load_inputs(directory: str | Path) -> dict[str, Any]:
    root = Path(directory)
    with (root / "registry.json").open("r", encoding="utf-8") as handle:
        registry = json.load(handle)
    with (root / "events.json").open("r", encoding="utf-8") as handle:
        events_doc = json.load(handle)
    with (root / "capacity_policy.json").open("r", encoding="utf-8") as handle:
        policy = json.load(handle)

    services: dict[str, dict[str, Any]] = {}
    for raw in registry.get("services", []):
        service_id = str(raw.get("service_id", "")).strip()
        if not service_id or service_id in services:
            continue
        dc = str(raw.get("dc", raw.get("data_center", ""))).strip() or "UNASSIGNED"
        level = _number(raw.get("business_level"), 1.0)
        services[service_id] = {
            "service_id": service_id,
            "dc": dc,
            "business_level": int(level) if level is not None else 1,
            "stages": _stages(raw.get("stages")),
            "stations": _stations(raw.get("stations")),
        }

    edges: dict[str, dict[str, Any]] = {}
    for raw in registry.get("edges", []):
        source = str(raw.get("from", raw.get("source", ""))).strip()
        target = str(raw.get("to", raw.get("target", ""))).strip()
        edge_id = str(raw.get("edge_id", f"{source}->{target}")).strip()
        if source not in services or target not in services or edge_id in edges:
            continue
        capacity = _number(raw.get("capacity"))
        load = _number(raw.get("current_load"), 0.0)
        if capacity is None or capacity <= 0 or load is None or load < 0:
            continue
        edges[edge_id] = {
            "edge_id": edge_id,
            "source": source,
            "target": target,
            "capacity": round(capacity, 6),
            "current_load": round(min(load, capacity), 6),
        }

    outgoing: dict[str, list[str]] = {service_id: [] for service_id in services}
    for edge_id, edge in edges.items():
        outgoing[edge["source"]].append(edge_id)
    for edge_ids in outgoing.values():
        edge_ids.sort()

    events: list[dict[str, Any]] = []
    for index, raw in enumerate(events_doc.get("events", [])):
        target = raw.get("target")
        if isinstance(target, dict):
            target_type = str(target.get("type", "")).lower()
            target_id = str(target.get("id", ""))
        else:
            target_type = str(raw.get("target_type", "")).lower()
            target_id = str(raw.get("service_id", raw.get("edge_id", "")))
        if target_type not in {"service", "edge"}:
            continue
        if target_type == "service" and target_id not in services:
            continue
        if target_type == "edge" and target_id not in edges:
            continue
        kind = str(raw.get("kind", "")).lower()
        kind = {"fault": "failure", "inject": "failure", "restore": "recovery"}.get(
            kind, kind
        )
        if kind not in {"failure", "recovery"}:
            continue
        severity = _number(raw.get("severity"), 1.0) or 0.0
        threshold = _number(raw.get("sensitivity_threshold"), 0.0) or 0.0
        loss = _number(raw.get("capacity_loss_ratio"), 0.0) or 0.0
        events.append(
            {
                "event_id": str(raw.get("event_id", f"EVENT-{index + 1:04d}")),
                "logical_time": raw.get("logical_time", raw.get("time", index)),
                "kind": kind,
                "target": {"type": target_type, "id": target_id},
                "severity": severity,
                "sensitivity_threshold": threshold,
                "capacity_loss_ratio": min(1.0, max(0.0, loss)),
                "active": kind == "failure" and severity >= threshold,
            }
        )
    events.sort(
        key=lambda item: (
            _time_key(item["logical_time"]),
            item["event_id"],
        )
    )

    business_stages = policy.get("business_stages") or [
        "query",
        "order_acceptance",
        "transfer_dispatch",
    ]
    return {
        "scenario_id": str(registry.get("scenario_id", "default-scenario")),
        "services": services,
        "edges": edges,
        "outgoing": outgoing,
        "events": events,
        "business_stages": [_stage_name(stage) for stage in business_stages],
    }


def _replay_prefix(scenario: dict[str, Any], end: int) -> dict[str, Any]:
    """Rebuild active faults from the initial state through event ``end``."""

    service_faults: dict[str, str] = {}
    edge_losses: dict[str, dict[str, Any]] = {}
    for event in scenario["events"][: end + 1]:
        target = event["target"]
        if event["kind"] == "failure" and event["active"]:
            if target["type"] == "service":
                service_faults[target["id"]] = event["event_id"]
            else:
                edge_losses[target["id"]] = {
                    "event_id": event["event_id"],
                    "loss": event["capacity_loss_ratio"],
                }
        elif event["kind"] == "recovery":
            if target["type"] == "service":
                service_faults.pop(target["id"], None)
            else:
                edge_losses.pop(target["id"], None)
    return {"service_faults": service_faults, "edge_losses": edge_losses}


def _state_projection(scenario: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    effective: dict[str, dict[str, Any]] = {}
    blocked_targets: set[str] = set()
    for edge_id, edge in scenario["edges"].items():
        loss_info = state["edge_losses"].get(edge_id)
        loss = loss_info["loss"] if loss_info else 0.0
        capacity = edge["capacity"] * (1.0 - loss)
        blocked = capacity < edge["current_load"]
        if blocked:
            blocked_targets.add(edge["target"])
        effective[edge_id] = {"blocked": blocked, "loss_info": loss_info}
    return {"edges": effective, "blocked_targets": blocked_targets}


def _walk(scenario: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    projection = _state_projection(scenario, state)
    direct: dict[str, dict[str, Any]] = {
        service_id: {"type": "service", "event_id": event_id}
        for service_id, event_id in state["service_faults"].items()
    }
    queue: list[tuple[int, tuple[str, ...], str, str]] = []
    for service_id, event_id in state["service_faults"].items():
        heapq.heappush(queue, (0, (service_id,), service_id, f"service:{event_id}"))
    for edge_id, edge in scenario["edges"].items():
        if not projection["edges"][edge_id]["blocked"]:
            continue
        loss_info = projection["edges"][edge_id]["loss_info"]
        event_id = loss_info["event_id"] if loss_info else ""
        direct.setdefault(
            edge["target"],
            {"type": "edge", "edge_id": edge_id, "event_id": event_id},
        )
        heapq.heappush(
            queue,
            (1, (edge["source"], edge["target"]), edge["target"], f"edge:{edge_id}"),
        )

    paths: dict[str, dict[str, Any]] = {}
    while queue:
        depth, route, service_id, reason = heapq.heappop(queue)
        if service_id in paths:
            continue
        paths[service_id] = {
            "path": list(route),
            "depth": depth,
            "direct": service_id in direct,
            "reason": reason,
        }
        for edge_id in scenario["outgoing"].get(service_id, []):
            target = scenario["edges"][edge_id]["target"]
            heapq.heappush(
                queue,
                (depth + 1, route + (target,), target, f"propagate:{edge_id}"),
            )
    return paths, direct


def _stage_loss(
    affected: list[str], stage: str, services: dict[str, dict[str, Any]]
) -> tuple[float, bool, list[dict[str, Any]]]:
    weight = 0.0
    required_lost = False
    contributors: list[dict[str, Any]] = []
    for service_id in affected:
        registration = services[service_id]["stages"].get(stage)
        if registration is None or registration["weight"] <= 0:
            continue
        weight += registration["weight"]
        required_lost = required_lost or registration["required"]
        contributors.append(
            {
                "service_id": service_id,
                "weight": registration["weight"],
                "required": registration["required"],
            }
        )
    loss = 1.0 if required_lost else min(1.0, weight)
    return round(loss, 6), required_lost or loss >= 1.0, contributors


def _business(scenario: dict[str, Any], affected: list[str]) -> dict[str, Any]:
    services = scenario["services"]
    affected = sorted(set(affected))
    stage_summary: dict[str, dict[str, Any]] = {}
    station_summary: dict[str, dict[str, Any]] = {}
    all_stations: set[str] = set()
    total_loss = 0.0

    for stage in scenario["business_stages"]:
        loss, unavailable, contributors = _stage_loss(affected, stage, services)
        contributor_ids = [item["service_id"] for item in contributors]
        stations: set[str] = set()
        for service_id in contributor_ids:
            stations.update(services[service_id]["stations"])
        labels = STAGE_LABELS.get(stage, {"label": stage, "effect": stage})
        stage_summary[stage] = {
            "stage": stage,
            "label": labels["label"],
            "business_effect": labels["effect"],
            "availability_loss_ratio": loss,
            "unavailable": unavailable,
            "required_service_lost": any(item["required"] for item in contributors),
            "affected_services": contributor_ids,
            "service_weights": contributors,
            "affected_station_count": len(stations),
            "affected_stations": sorted(stations),
        }
        all_stations.update(stations)
        total_loss += loss

    for service_id in affected:
        service = services[service_id]
        if not any(
            stage in service["stages"] and service["stages"][stage]["weight"] > 0
            for stage in scenario["business_stages"]
        ):
            continue
        for station in service["stations"]:
            station_summary.setdefault(
                station,
                {
                    "station": station,
                    "affected_services": [],
                    "stage_loss": {},
                    "unavailable_stages": [],
                    "affected": True,
                },
            )["affected_services"].append(service_id)

    for station, summary in station_summary.items():
        station_services = sorted(set(summary["affected_services"]))
        for stage in scenario["business_stages"]:
            loss, unavailable, _ = _stage_loss(station_services, stage, services)
            if loss > 0:
                summary["stage_loss"][stage] = {
                    "availability_loss_ratio": loss,
                    "unavailable": unavailable,
                }
            if unavailable:
                summary["unavailable_stages"].append(stage)
        summary["affected_services"] = station_services
        summary["unavailable_stages"] = sorted(set(summary["unavailable_stages"]))
        summary["stage_loss"] = dict(sorted(summary["stage_loss"].items()))
        summary["unavailable"] = bool(station_services)

    return {
        "stage_summary": stage_summary,
        "station_summary": dict(sorted(station_summary.items())),
        "affected_station_count": len(all_stations),
        "affected_stations": sorted(all_stations),
        "total_stage_availability_loss": round(total_loss, 6),
    }


def evaluate(directory: str | Path) -> dict[str, Any]:
    scenario = load_inputs(directory)
    trace: list[dict[str, Any]] = []
    previous_affected: set[str] = set()
    ever_affected: set[str] = set()

    for ordinal, event in enumerate(scenario["events"], start=1):
        state = _replay_prefix(scenario, ordinal - 1)
        paths, direct = _walk(scenario, state)
        affected = sorted(paths)
        business = _business(scenario, affected)
        direct_affected = set(affected).intersection(direct)
        trace.append(
            {
                "ordinal": ordinal,
                "event_id": event["event_id"],
                "logical_time": event["logical_time"],
                "kind": event["kind"],
                "target": event["target"],
                "active": event["active"],
                "affected_services": affected,
                "affected_count": len(affected),
                "direct_fault_services": sorted(direct),
                "first_failure_paths": dict(sorted(paths.items())),
                "newly_affected_services": sorted(set(affected) - previous_affected),
                "recovered_services": sorted(previous_affected - set(affected)),
                "still_failed_services": sorted(direct_affected),
                "unreachable_due_to_upstream": sorted(set(affected) - direct_affected),
                "stage_summary": business["stage_summary"],
                "station_summary": business["station_summary"],
                "affected_station_count": business["affected_station_count"],
                "affected_stations": business["affected_stations"],
                "total_stage_availability_loss": business[
                    "total_stage_availability_loss"
                ],
            }
        )
        previous_affected = set(affected)
        ever_affected.update(affected)

    final_affected = set(trace[-1]["affected_services"]) if trace else set()
    final_direct = set(trace[-1]["direct_fault_services"]) if trace else set()
    if not trace:
        business = _business(scenario, [])
    else:
        business = {
            "stage_summary": trace[-1]["stage_summary"],
            "station_summary": trace[-1]["station_summary"],
            "affected_station_count": trace[-1]["affected_station_count"],
            "affected_stations": trace[-1]["affected_stations"],
            "total_stage_availability_loss": trace[-1][
                "total_stage_availability_loss"
            ],
        }
    return {
        "scenario_id": scenario["scenario_id"],
        "event_count": len(scenario["events"]),
        "trace": trace,
        "final": {
            "affected_services": sorted(final_affected),
            "affected_count": len(final_affected),
            "affected_station_count": business["affected_station_count"],
            "total_stage_availability_loss": business[
                "total_stage_availability_loss"
            ],
            "stage_summary": business["stage_summary"],
            "station_summary": business["station_summary"],
            "recovery_state": {
                "recovered_services": sorted(ever_affected - final_affected),
                "still_failed_services": sorted(final_direct),
                "unreachable_due_to_upstream": sorted(final_affected - final_direct),
                "affected_services": sorted(final_affected),
            },
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="scenario/input")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    result = evaluate(args.scenario)
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

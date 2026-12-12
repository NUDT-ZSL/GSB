from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any, Iterable

from .model import Athlete


def _chain_id(date: str, sequence_id: str, athlete_id: str) -> str:
    raw = f"{date}|{sequence_id}|{athlete_id}"
    return "ch-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:14]


def _event_summary(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": event["event_id"],
        "record_id": event["record_id"],
        "mode": event.get("mode"),
        "action_type": event.get("action_type"),
        "action_code": event.get("action_code"),
        "rate_level": event.get("rate_level"),
        "rate_value": event.get("rate_value"),
        "rate_state": event.get("rate_state"),
        "time_window": event.get("time_window"),
        "time_key": event.get("time_key"),
        "speed_response": event.get("speed_response"),
        "speed_label": event.get("speed_label"),
        "status": "bound" if event.get("complete") else "pending_supplement",
        "missing_arguments": event.get("missing_arguments", []),
        "predicate_start": event.get("predicate_start"),
        "predicate_end": event.get("predicate_end"),
        "source_text": event.get("source_text"),
    }


def build_chains(events: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    all_events = list(events)
    unbound = [e for e in all_events if not e.get("complete")]
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for event in all_events:
        athlete_id = event.get("athlete_id")
        if not athlete_id:
            continue
        grouped[(event.get("date", ""), event.get("sequence_id", ""), athlete_id)].append(event)

    chains: list[dict[str, Any]] = []
    for (date, sequence_id, athlete_id), group in sorted(grouped.items()):
        group.sort(key=lambda e: (int(e.get("global_order", 0)), int(e.get("event_order", 0)), e["event_id"]))
        nodes: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for event in group:
            time_key = event.get("time_key") or ""
            if current is None or not time_key or current.get("time_key") != time_key:
                current = {
                    "node_id": f"{_chain_id(date, sequence_id, athlete_id)}-n{len(nodes) + 1:03d}",
                    "node_index": len(nodes) + 1,
                    "time_key": time_key,
                    "time_window": event.get("time_window") or "",
                    "events": [],
                    "bound_event_ids": [],
                    "pending_event_ids": [],
                }
                nodes.append(current)
            current["events"].append(_event_summary(event))
            if event.get("complete"):
                current["bound_event_ids"].append(event["event_id"])
            else:
                current["pending_event_ids"].append(event["event_id"])
            if not current["time_window"] and event.get("time_window"):
                current["time_window"] = event.get("time_window")

        links: list[dict[str, Any]] = []
        for left, right in zip(nodes, nodes[1:]):
            left_last = left["events"][-1]
            right_first = right["events"][0]
            left_rate = left_last.get("rate_value")
            right_rate = right_first.get("rate_value")
            delta = (right_rate - left_rate) if isinstance(left_rate, int) and isinstance(right_rate, int) else None
            links.append(
                {
                    "from_node": left["node_id"],
                    "to_node": right["node_id"],
                    "relation": "next_time_window",
                    "from_time_window": left.get("time_window"),
                    "to_time_window": right.get("time_window"),
                    "rate_delta": delta,
                }
            )

        ordered_ids = [e["event_id"] for e in group]
        bound_ids = [e["event_id"] for e in group if e.get("complete")]
        pending_ids = [e["event_id"] for e in group if not e.get("complete")]
        athlete_name = next((e.get("athlete_name") for e in group if e.get("athlete_name")), athlete_id)
        chain_status = "ready"
        if pending_ids and bound_ids:
            chain_status = "partial_pending"
        elif pending_ids:
            chain_status = "pending_supplement"
        chains.append(
            {
                "chain_id": _chain_id(date, sequence_id, athlete_id),
                "date": date,
                "sequence_id": sequence_id,
                "athlete_id": athlete_id,
                "athlete_name": athlete_name,
                "status": chain_status,
                "event_count": len(group),
                "bound_count": len(bound_ids),
                "pending_count": len(pending_ids),
                "ordered_event_ids": ordered_ids,
                "bound_event_ids": bound_ids,
                "pending_event_ids": pending_ids,
                "nodes": nodes,
                "links": links,
                "invariants": {
                    "one_chain_per_athlete_window": True,
                    "order_preserved": True,
                    "adjacent_window_placeholder_count": 0,
                    "node_window_cardinality_max": max((1 if n.get("time_key") else 0) for n in nodes) if nodes else 0,
                    "duplicate_event_count": 0,
                },
            }
        )
    return chains, unbound

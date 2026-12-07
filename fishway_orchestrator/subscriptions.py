from __future__ import annotations

from typing import Any, Dict, List, Optional


def _int(value: Any, default: int = 0) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else default


def derive_subscriptions(sample: Dict[str, Any], now: int) -> List[Dict[str, Any]]:
    terminals = {
        str(item["terminal_id"]): item for item in sample.get("terminals", []) if item.get("terminal_id")
    }
    default_ttl = int((sample.get("policy") or {}).get("default_subscription_ttl_ticks", 120))
    states: Dict[tuple[str, str], Dict[str, Any]] = {}

    events = sorted(
        sample.get("subscription_events", []),
        key=lambda event: (_int(event.get("logical_time")), str(event.get("event_id", ""))),
    )
    for event in events:
        terminal_id = str(event.get("terminal_id", ""))
        config_id = str(event.get("config_id", ""))
        if not terminal_id or not config_id:
            continue
        key = (terminal_id, config_id)
        kind = str(event.get("kind", ""))
        event_time = _int(event.get("logical_time"))
        terminal = terminals.get(terminal_id, {})
        section_id = str(event.get("section_id") or terminal.get("section_id", ""))

        if kind == "subscribe":
            expires_at = event.get("expires_at")
            if not isinstance(expires_at, int) or isinstance(expires_at, bool):
                expires_at = event_time + default_ttl
            states[key] = {
                "subscription_id": f"SUB:{terminal_id}:{config_id}:{event.get('event_id')}",
                "terminal_id": terminal_id,
                "section_id": section_id,
                "config_id": config_id,
                "status": "active",
                "subscribed_at": event_time,
                "subscribe_event_id": event.get("event_id"),
                "latest_event_id": event.get("event_id"),
                "latest_event_kind": kind,
                "latest_event_at": event_time,
                "renewed_at": None,
                "ended_at": None,
                "expires_at": int(expires_at),
                "event_history": [event.get("event_id")],
            }
        elif kind == "renew" and key in states:
            state = states[key]
            expires_at = event.get("expires_at")
            if isinstance(expires_at, int) and not isinstance(expires_at, bool):
                state["expires_at"] = int(expires_at)
            else:
                state["expires_at"] = event_time + default_ttl
            state["status"] = "active"
            state["renewed_at"] = event_time
            state["latest_event_id"] = event.get("event_id")
            state["latest_event_kind"] = kind
            state["latest_event_at"] = event_time
            state["event_history"].append(event.get("event_id"))
        elif kind == "unsubscribe" and key in states:
            state = states[key]
            state["status"] = "unsubscribed"
            state["ended_at"] = event_time
            state["latest_event_id"] = event.get("event_id")
            state["latest_event_kind"] = kind
            state["latest_event_at"] = event_time
            state["event_history"].append(event.get("event_id"))

    subscriptions: List[Dict[str, Any]] = []
    for state in states.values():
        alive = state["status"] == "active" and int(state["expires_at"]) >= now
        item = dict(state)
        item["alive_at_cutoff"] = alive
        if state["status"] == "active" and int(state["expires_at"]) < now:
            item["status"] = "expired"
        subscriptions.append(item)

    subscriptions.sort(key=lambda item: (
        str(item["section_id"]), str(item["terminal_id"]), str(item["config_id"])
    ))
    return subscriptions


def active_subscription_map(subscriptions: List[Dict[str, Any]]) -> Dict[tuple[str, str], Dict[str, Any]]:
    return {
        (str(item["terminal_id"]), str(item["config_id"])): item
        for item in subscriptions
        if item.get("alive_at_cutoff")
    }


def terminal_read_map(sample: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for terminal in sample.get("terminals", []):
        terminal_id = str(terminal.get("terminal_id", ""))
        reads = terminal.get("read_versions") or {}
        result[terminal_id] = {str(key): value for key, value in reads.items()}
    for report in sample.get("terminal_read_reports", []):
        terminal_id = str(report.get("terminal_id", ""))
        if terminal_id:
            result.setdefault(terminal_id, {}).update(report.get("read_versions") or {})
    return result

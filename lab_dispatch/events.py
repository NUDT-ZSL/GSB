import json
from pathlib import Path
from typing import Any, Iterable


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    source = Path(path).resolve()
    events: list[dict[str, Any]] = []
    with source.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                event = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"事件流第 {line_number} 行不是合法 JSON: {exc.msg}") from exc
            if not isinstance(event, dict):
                raise ValueError(f"事件流第 {line_number} 行必须是 JSON 对象")
            events.append(event)
    return events


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> Path:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for row in rows
    ]
    target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return target


def event_order(event: dict[str, Any], fallback_index: int = 0) -> tuple[int, int]:
    try:
        event_time = int(event.get("time", 0))
    except (TypeError, ValueError):
        event_time = 0
    seq = event.get("seq")
    if seq is None:
        seq = fallback_index
    try:
        sequence = int(seq)
    except (TypeError, ValueError):
        sequence = fallback_index
    return event_time, sequence


def sort_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(enumerate(events), key=lambda item: event_order(item[1], item[0]))


def sorted_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for _, event in sort_events(events)]


def event_type(event: dict[str, Any]) -> str:
    return str(event.get("type", ""))


def is_ownership_event(event: dict[str, Any]) -> bool:
    return event_type(event) in {"node_up", "node_down", "lease", "lease_grant", "lease_renew"}

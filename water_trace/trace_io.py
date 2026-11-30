from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .model import EVENT_KINDS, PAGE_TYPES, PageMeta, TraceBundle, TraceEvent


def _load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_page_map(path: str | Path) -> dict[int, PageMeta]:
    payload = _load_json(path)
    if isinstance(payload, dict):
        payload = payload.get("pages", payload)
    if not isinstance(payload, list):
        raise ValueError(f"{path}: page map must be a list or an object with a 'pages' list")

    page_map: dict[int, PageMeta] = {}
    for position, item in enumerate(payload):
        try:
            page_no = int(item["page_no"])
            table = str(item["table"])
            page_type = str(item["page_type"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{path}: invalid page-map entry at position {position}: {item!r}") from exc
        if page_type not in PAGE_TYPES:
            raise ValueError(f"{path}: page {page_no} has invalid page_type {page_type!r}")
        if page_no in page_map:
            raise ValueError(f"{path}: duplicate page_no {page_no}")
        page_map[page_no] = PageMeta(
            page_no=page_no,
            table=table,
            page_type=page_type,
            hot_for_alarm=bool(item.get("hot_for_alarm", False)),
            alias=str(item.get("alias", "")),
            segment=str(item.get("segment", "")),
        )
    if not page_map:
        raise ValueError(f"{path}: page map is empty")
    return page_map


def _read_jsonl(path: Path) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_no}: event must be a JSON object")
            rows.append((line_no, row))
    return rows


def _read_csv(path: Path) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for position, row in enumerate(reader, start=2):
            rows.append((position, dict(row)))
    return rows


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _to_optional_int(value: Any) -> int | None:
    if value in (None, "", "null", "None"):
        return None
    return int(value)


def _make_event_key(raw: dict[str, Any]) -> str:
    explicit = raw.get("event_key")
    if explicit not in (None, ""):
        return str(explicit)
    return "|".join(
        [
            str(int(raw["access_seq"])),
            str(int(raw["page_no"])),
            str(raw.get("event_kind", "demand")),
        ]
    )


def _validate_event(
    raw: dict[str, Any],
    page_map: dict[int, PageMeta],
    path: Path,
    line_no: int,
    raw_order: int,
) -> TraceEvent:
    required = ("record_id", "access_seq", "page_no", "workload", "phase", "query_id")
    missing = [name for name in required if raw.get(name) in (None, "")]
    if missing:
        raise ValueError(f"{path}:{line_no}: missing required fields: {', '.join(missing)}")

    try:
        page_no = int(raw["page_no"])
        access_seq = int(raw["access_seq"])
        timestamp_ms = float(raw.get("timestamp_ms", access_seq * 1.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{path}:{line_no}: non-numeric page_no/access_seq/timestamp_ms") from exc
    if access_seq < 1:
        raise ValueError(f"{path}:{line_no}: access_seq must be >= 1")
    if page_no not in page_map:
        raise ValueError(f"{path}:{line_no}: page_no {page_no} is absent from the page map")

    meta = page_map[page_no]
    page_type = str(raw.get("page_type", meta.page_type))
    table = str(raw.get("table", meta.table))
    if page_type not in PAGE_TYPES:
        raise ValueError(f"{path}:{line_no}: invalid page_type {page_type!r}")
    if page_type != meta.page_type or table != meta.table:
        raise ValueError(
            f"{path}:{line_no}: trace mapping ({table},{page_type}) disagrees with page map "
            f"({meta.table},{meta.page_type}) for page {page_no}"
        )

    event_kind = str(raw.get("event_kind", "demand"))
    if event_kind not in EVENT_KINDS:
        raise ValueError(f"{path}:{line_no}: invalid event_kind {event_kind!r}")

    row_duplicate = _to_bool(raw.get("is_duplicate"))
    duplicate_of = raw.get("duplicate_of")
    is_duplicate = row_duplicate or duplicate_of not in (None, "", "null", "None")
    event_key = _make_event_key(raw)

    return TraceEvent(
        record_id=str(raw["record_id"]),
        raw_order=raw_order,
        access_seq=access_seq,
        timestamp_ms=timestamp_ms,
        page_no=page_no,
        page_type=page_type,
        table=table,
        workload=str(raw["workload"]),
        phase=str(raw["phase"]),
        query_id=str(raw["query_id"]),
        event_kind=event_kind,
        event_key=event_key,
        duplicate_of=str(duplicate_of) if duplicate_of not in (None, "", "null", "None") else None,
        is_duplicate=is_duplicate,
        prefetch_batch=str(raw.get("prefetch_batch", "")),
        origin_page_no=_to_optional_int(raw.get("origin_page_no")),
        source_line=line_no,
        meta=meta,
    )


def _dedupe_events(events: Iterable[TraceEvent]) -> tuple[list[TraceEvent], list[dict[str, Any]]]:
    grouped: dict[str, list[TraceEvent]] = {}
    key_order: list[str] = []
    for event in sorted(events, key=lambda item: item.raw_order):
        if event.event_key not in grouped:
            grouped[event.event_key] = []
            key_order.append(event.event_key)
        grouped[event.event_key].append(event)

    canonical: list[TraceEvent] = []
    duplicate_groups: list[dict[str, Any]] = []
    for key in key_order:
        group = grouped[key]
        keep = min(group, key=lambda item: item.raw_order)
        canonical.append(keep)
        if len(group) > 1:
            duplicate_groups.append(
                {
                    "event_key": key,
                    "kept_record_id": keep.record_id,
                    "kept_raw_order": keep.raw_order,
                    "access_seq": keep.access_seq,
                    "page_no": keep.page_no,
                    "dropped": [
                        {
                            "record_id": item.record_id,
                            "raw_order": item.raw_order,
                            "source_line": item.source_line,
                            "duplicate_of": item.duplicate_of,
                        }
                        for item in group
                        if item.record_id != keep.record_id
                    ],
                }
            )
    canonical.sort(key=lambda item: item.sort_key)
    return canonical, duplicate_groups


def _annotate_prefetch_usage(events: list[TraceEvent]) -> tuple[set[int], set[int], list[dict[str, Any]]]:
    demand_positions: dict[int, list[tuple[int, int, str, int]]] = {}
    for event in events:
        if event.event_kind == "demand":
            demand_positions.setdefault(event.page_no, []).append(
                (event.access_seq, event.raw_order, event.record_id, event.access_seq)
            )

    unused_pages: set[int] = set()
    useful_pages: set[int] = set()
    audit: list[dict[str, Any]] = []
    for event in events:
        if event.event_kind != "prefetch":
            continue
        later = [
            item
            for item in demand_positions.get(event.page_no, [])
            if (item[0], item[1]) > (event.access_seq, event.raw_order)
        ]
        used = sorted(later, key=lambda item: (item[0], item[1]))[0] if later else None
        if used:
            useful_pages.add(event.page_no)
            used_by_demand_seq = used[0]
            used_by_record_id = used[2]
        else:
            unused_pages.add(event.page_no)
            used_by_demand_seq = None
            used_by_record_id = None
        audit.append(
            {
                "record_id": event.record_id,
                "access_seq": event.access_seq,
                "page_no": event.page_no,
                "table": event.table,
                "page_type": event.page_type,
                "prefetch_batch": event.prefetch_batch,
                "origin_page_no": event.origin_page_no,
                "status": "useful" if used else "unused",
                "used_by_demand_seq": used_by_demand_seq,
                "used_by_record_id": used_by_record_id,
            }
        )
    return unused_pages, useful_pages, audit


def load_trace(path: str | Path, page_map: dict[int, PageMeta]) -> TraceBundle:
    trace_path = Path(path)
    suffix = trace_path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        rows = _read_jsonl(trace_path)
    elif suffix == ".csv":
        rows = _read_csv(trace_path)
    else:
        raise ValueError(f"{trace_path}: supported trace formats are .jsonl/.ndjson and .csv")

    events: list[TraceEvent] = []
    seen_record_ids: set[str] = set()
    for raw_order, (line_no, raw) in enumerate(rows, start=1):
        event = _validate_event(raw, page_map, trace_path, line_no, raw_order)
        if event.record_id in seen_record_ids:
            raise ValueError(f"{trace_path}:{line_no}: duplicate record_id {event.record_id!r}")
        seen_record_ids.add(event.record_id)
        events.append(event)

    canonical, duplicate_groups = _dedupe_events(events)
    unused_pages, useful_pages, prefetch_audit = _annotate_prefetch_usage(canonical)

    return TraceBundle(
        raw_events=events,
        canonical_events=canonical,
        duplicate_groups=duplicate_groups,
        unused_prefetch_pages=unused_pages,
        useful_prefetch_pages=useful_pages,
        prefetch_audit_items=prefetch_audit,
        source_sha256=_sha256(trace_path),
        source_path=str(trace_path),
    )


def load_workloads(path: str | Path) -> dict[str, Any]:
    payload = _load_json(path)
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: workloads file must contain a JSON object")
    if "workloads" not in payload or not isinstance(payload["workloads"], dict):
        raise ValueError(f"{path}: workloads object must contain a 'workloads' mapping")
    return payload


def validate_trace_against_workloads(bundle: TraceBundle, workloads: dict[str, Any]) -> None:
    known = set(workloads["workloads"])
    phases = set(workloads.get("phases", {}))
    unknown_workloads = {event.workload for event in bundle.canonical_events} - known
    unknown_phases = {event.phase for event in bundle.canonical_events} - phases if phases else set()
    if unknown_workloads:
        raise ValueError(f"trace references unknown workloads: {sorted(unknown_workloads)}")
    if unknown_phases:
        raise ValueError(f"trace references unknown phases: {sorted(unknown_phases)}")


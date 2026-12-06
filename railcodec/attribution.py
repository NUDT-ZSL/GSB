"""Aggregate blocked references by header set and evicted table entry."""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from .engine import SimulationBundle


def _increment(mapping: dict[str, int], key: str) -> None:
    mapping[key] = mapping.get(key, 0) + 1


def build_attribution(bundle: SimulationBundle) -> dict[str, Any]:
    timeline_by_id = {item["message_id"]: item for item in bundle.timeline}
    by_field_name: dict[str, dict[str, Any]] = {}
    by_header_set: dict[str, dict[str, Any]] = {}
    by_evicted_entry: dict[str, dict[str, Any]] = {}
    category_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()

    for block in bundle.blocks:
        field_name = block["field_name"]
        reason = block["reason"]
        attribution = block["attribution"]
        category = attribution.get("category", "unknown")
        category_counts[category] += 1
        reason_counts[reason] += 1

        field_group = by_field_name.setdefault(
            field_name,
            {
                "field_name": field_name,
                "blocked_count": 0,
                "blocked_message_count": 0,
                "message_ids": [],
                "reasons": {},
                "attribution_categories": {},
                "evicted_entry_count": 0,
                "displacing_fields": {},
            },
        )
        field_group["blocked_count"] += 1
        if block["message_id"] not in field_group["message_ids"]:
            field_group["message_ids"].append(block["message_id"])
        _increment(field_group["reasons"], reason)
        _increment(field_group["attribution_categories"], category)
        if attribution.get("evicted_entry"):
            field_group["evicted_entry_count"] += 1
        displacing = attribution.get("displacing_field")
        if displacing:
            _increment(field_group["displacing_fields"], displacing)
        field_group["blocked_message_count"] = len(field_group["message_ids"])

        timeline = timeline_by_id.get(block["message_id"])
        values_by_name: dict[str, str] = {}
        if timeline is not None:
            for field_result in timeline["field_results"]:
                values_by_name.setdefault(field_result["name"], field_result["value"])
        hot_names = tuple(
            item
            for item in bundle.scenario.config_for_station(
                block["station_code"]
            ).hot_field_names
            if item in values_by_name
        )
        group_names = list(dict.fromkeys((*hot_names, field_name)))
        signature_parts = [f"{name}={values_by_name.get(name, '')}" for name in group_names]
        group_key = "|".join(signature_parts)
        header_group = by_header_set.setdefault(
            group_key,
            {
                "header_set": group_key,
                "names": group_names,
                "sample_values": {
                    name: values_by_name.get(name, "") for name in group_names
                },
                "blocked_count": 0,
                "blocked_message_count": 0,
                "message_ids": [],
                "blocked_field_names": {},
                "reasons": {},
                "attribution_categories": {},
                "insertion_pressure_count": 0,
                "capacity_shortage_count": 0,
                "state_desynchronization_count": 0,
                "evicted_entries": {},
            },
        )
        header_group["blocked_count"] += 1
        if block["message_id"] not in header_group["message_ids"]:
            header_group["message_ids"].append(block["message_id"])
        header_group["blocked_message_count"] = len(header_group["message_ids"])
        _increment(header_group["blocked_field_names"], field_name)
        _increment(header_group["reasons"], reason)
        _increment(header_group["attribution_categories"], category)
        if category == "insertion_pressure":
            header_group["insertion_pressure_count"] += 1
        elif category == "capacity_shortage":
            header_group["capacity_shortage_count"] += 1
        elif category == "state_desynchronization":
            header_group["state_desynchronization_count"] += 1

        entry = attribution.get("evicted_entry")
        if entry:
            entry_key = (
                f"{entry.get('name')}={entry.get('value')}"
                f"@insert{entry.get('insert_count')}"
            )
            _increment(header_group["evicted_entries"], entry_key)
            entry_group = by_evicted_entry.setdefault(
                entry_key,
                {
                    "entry": entry,
                    "blocked_count": 0,
                    "message_ids": [],
                    "blocked_field_names": {},
                    "attribution_categories": {},
                    "displacing_fields": {},
                },
            )
            entry_group["blocked_count"] += 1
            if block["message_id"] not in entry_group["message_ids"]:
                entry_group["message_ids"].append(block["message_id"])
            _increment(entry_group["blocked_field_names"], field_name)
            _increment(entry_group["attribution_categories"], category)
            displacing = attribution.get("displacing_field")
            if displacing:
                _increment(entry_group["displacing_fields"], displacing)

    return {
        "summary": {
            "blocked_field_count": len(bundle.blocks),
            "blocked_message_count": bundle.global_stats.get("blocked_message_count", 0),
            "reason_counts": dict(sorted(reason_counts.items())),
            "attribution_categories": dict(sorted(category_counts.items())),
            "insertion_pressure_count": category_counts.get("insertion_pressure", 0),
            "capacity_shortage_count": category_counts.get("capacity_shortage", 0),
            "state_desynchronization_count": category_counts.get(
                "state_desynchronization", 0
            ),
        },
        "by_field_name": [
            value for _, value in sorted(by_field_name.items())
        ],
        "by_header_set": [
            value
            for _, value in sorted(
                by_header_set.items(),
                key=lambda item: (-item[1]["blocked_count"], item[0]),
            )
        ],
        "by_evicted_entry": [
            value
            for _, value in sorted(
                by_evicted_entry.items(),
                key=lambda item: (-item[1]["blocked_count"], item[0]),
            )
        ],
    }


def attribution_rows(attribution: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for row in attribution.get("by_header_set", []):
        yield {
            "header_set": row["header_set"],
            "blocked_count": row["blocked_count"],
            "blocked_message_count": row["blocked_message_count"],
            "insertion_pressure_count": row["insertion_pressure_count"],
            "capacity_shortage_count": row["capacity_shortage_count"],
            "state_desynchronization_count": row["state_desynchronization_count"],
            "blocked_field_names": row["blocked_field_names"],
            "evicted_entries": row["evicted_entries"],
        }

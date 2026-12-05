"""Align directional probe arrivals into logical probe cycles."""

from __future__ import annotations
from collections import defaultdict
from typing import Any


def public_record(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if not key.startswith("_")}


def _rejection_for_unpaired(cycle: dict[str, Any]) -> dict[str, Any]:
    missing_direction = cycle["missing_direction"]
    available_direction = "downlink" if missing_direction == "uplink" else "uplink"
    available = cycle[available_direction] or {}
    return {
        "record_id": available.get("record_id") or f"cycle-{cycle['cycle_id']}",
        "line_number": None,
        "business_key": available.get("business_key")
        or f"{cycle['link_id']}|{cycle['cycle_id']}|{available_direction}",
        "link_id": cycle["link_id"],
        "cycle_id": cycle["cycle_id"],
        "stage": "cycle_alignment",
        "reason_code": "cycle_not_paired",
        "reason_codes": ["cycle_not_paired", f"missing_{missing_direction}"],
        "reason": (
            f"周期 {cycle['cycle_id']} 双向样本不成对：缺少 {missing_direction}；"
            "保留缺失方向标记，该周期不参与窗口双向统计"
        ),
        "missing_direction": missing_direction,
        "available_record_id": available.get("record_id"),
    }


def align_probes(valid_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Deduplicate arrivals and build one logical cycle per link/cycle index."""
    grouped: dict[tuple[str, int], dict[str, Any]] = {}

    for record in valid_records:
        link_id = record["link_id"]
        cycle_index = int(record["cycle_index"])
        key = (link_id, cycle_index)
        cycle = grouped.get(key)
        if cycle is None:
            cycle = {
                "link_id": link_id,
                "cycle_index": cycle_index,
                "cycle_id": record["cycle_id"],
                "logical_time": record["logical_time"],
                "candidates": {"uplink": [], "downlink": []},
            }
            grouped[key] = cycle
        cycle["candidates"][record["direction"]].append(record)
        if record.get("logical_time") and not cycle.get("logical_time"):
            cycle["logical_time"] = record["logical_time"]

    cycles: list[dict[str, Any]] = []
    replaced_samples: list[dict[str, Any]] = []
    unpaired_cycles: list[dict[str, Any]] = []
    duplicate_groups = 0

    for key in sorted(grouped, key=lambda item: (item[0], item[1])):
        raw_cycle = grouped[key]
        aligned_cycle: dict[str, Any] = {
            "link_id": raw_cycle["link_id"],
            "cycle_index": raw_cycle["cycle_index"],
            "cycle_id": raw_cycle["cycle_id"],
            "logical_time": raw_cycle["logical_time"],
            "uplink": None,
            "downlink": None,
            "pair_state": "paired",
            "missing_direction": None,
            "included_in_window_stats": True,
            "duplicate_resolution": {},
        }

        for direction in ("uplink", "downlink"):
            candidates = raw_cycle["candidates"][direction]
            if not candidates:
                aligned_cycle["pair_state"] = (
                    "missing_uplink" if direction == "uplink" else "missing_downlink"
                )
                aligned_cycle["missing_direction"] = direction
                aligned_cycle["included_in_window_stats"] = False
                aligned_cycle["duplicate_resolution"][direction] = {
                    "candidate_count": 0,
                    "retained_record_id": None,
                    "replaced_records": [],
                }
                continue

            chosen = max(
                candidates,
                key=lambda item: (int(item["source_seq"]), str(item["record_id"])),
            )
            replaced = [item for item in candidates if item is not chosen]
            aligned_cycle[direction] = public_record(chosen)
            resolution = {
                "candidate_count": len(candidates),
                "selection_rule": "max_source_seq_then_record_id",
                "retained_record_id": chosen["record_id"],
                "retained_source_seq": int(chosen["source_seq"]),
                "replaced_records": [
                    {
                        "record_id": item["record_id"],
                        "source_seq": int(item["source_seq"]),
                        "source_id": item.get("source_id"),
                    }
                    for item in sorted(
                        replaced,
                        key=lambda item: (int(item["source_seq"]), str(item["record_id"])),
                    )
                ],
            }
            aligned_cycle["duplicate_resolution"][direction] = resolution
            if len(candidates) > 1:
                duplicate_groups += 1
                for replaced_record in replaced:
                    entry = {
                        "link_id": aligned_cycle["link_id"],
                        "cycle_index": aligned_cycle["cycle_index"],
                        "cycle_id": aligned_cycle["cycle_id"],
                        "direction": direction,
                        "retained_record_id": chosen["record_id"],
                        "retained_source_seq": int(chosen["source_seq"]),
                        "replaced_record_id": replaced_record["record_id"],
                        "replaced_source_seq": int(replaced_record["source_seq"]),
                        "replaced_source_id": replaced_record.get("source_id"),
                        "decision": "replaced_by_higher_source_seq",
                    }
                    replaced_samples.append(entry)

        if aligned_cycle["pair_state"] != "paired":
            unpaired_cycles.append(
                {
                    "link_id": aligned_cycle["link_id"],
                    "cycle_index": aligned_cycle["cycle_index"],
                    "cycle_id": aligned_cycle["cycle_id"],
                    "missing_direction": aligned_cycle["missing_direction"],
                    "available_record_id": (
                        aligned_cycle["uplink"]["record_id"]
                        if aligned_cycle["uplink"]
                        else aligned_cycle["downlink"]["record_id"]
                    ),
                    "marker": f"missing_{aligned_cycle['missing_direction']}",
                }
            )
        cycles.append(aligned_cycle)

    unpaired_rejections = [_rejection_for_unpaired(cycle) for cycle in cycles if cycle["pair_state"] != "paired"]
    paired_count = sum(1 for cycle in cycles if cycle["pair_state"] == "paired")

    return {
        "cycles": cycles,
        "replaced_samples": replaced_samples,
        "unpaired_cycles": unpaired_cycles,
        "unpaired_rejections": unpaired_rejections,
        "stats": {
            "cycle_total": len(cycles),
            "paired_cycles": paired_count,
            "unpaired_cycles": len(unpaired_cycles),
            "duplicate_direction_groups": duplicate_groups,
            "replaced_sample_count": len(replaced_samples),
            "window_eligible_cycles": paired_count,
        },
    }


def cycles_by_link(alignment: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cycle in alignment["cycles"]:
        result[cycle["link_id"]].append(cycle)
    return dict(sorted(result.items()))

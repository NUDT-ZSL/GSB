from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .errors import PetroError
from .io_utils import atomic_write_json, read_json


ROUND_DIR_RE = re.compile(r"round_(\d{3,})")


def validate_round(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise PetroError(
            "E_PARAM",
            "round must be a positive integer",
            "round",
            {"min": 1},
        )
    return value


def round_dir_name(round_number: int) -> str:
    return f"round_{round_number:03d}"


def list_rounds(snapshot_root: Path, sample_id: str) -> list[int]:
    sample_root = snapshot_root / sample_id
    if not sample_root.is_dir():
        return []
    rounds: list[int] = []
    for child in sample_root.iterdir():
        match = ROUND_DIR_RE.fullmatch(child.name)
        if match and (child / "snapshot.json").is_file():
            rounds.append(int(match.group(1)))
    return sorted(rounds)


def next_round(snapshot_root: Path, sample_id: str) -> int:
    rounds = list_rounds(snapshot_root, sample_id)
    return rounds[-1] + 1 if rounds else 1


def read_snapshot(
    snapshot_root: Path, sample_id: str, round_number: int
) -> dict[str, Any]:
    path = snapshot_root / sample_id / round_dir_name(round_number) / "snapshot.json"
    if not path.is_file():
        raise PetroError(
            "E_SNAPSHOT",
            f"snapshot not found for sample {sample_id}, round {round_number}",
            "round",
            details={"path": str(path)},
        )
    return read_json(path)


def read_snapshot_report(
    snapshot_root: Path, sample_id: str, round_number: int
) -> dict[str, Any]:
    path = (
        snapshot_root
        / sample_id
        / round_dir_name(round_number)
        / "connectivity_report.json"
    )
    if not path.is_file():
        raise PetroError(
            "E_SNAPSHOT",
            f"connectivity report not found for sample {sample_id}, round {round_number}",
            "round",
            details={"path": str(path)},
        )
    return read_json(path)


def read_latest(snapshot_root: Path, sample_id: str) -> dict[str, Any]:
    path = snapshot_root / sample_id / "latest.json"
    if not path.is_file():
        raise PetroError(
            "E_SNAPSHOT",
            f"no snapshot history found for sample {sample_id}",
            "sample_id",
            details={"path": str(path)},
        )
    return read_json(path)


def compare_reports(
    previous: dict[str, Any],
    current: dict[str, Any],
    previous_round: int,
    current_round: int,
    previous_snapshot: dict[str, Any] | None = None,
    current_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    previous_routes = {route["route_id"]: route for route in previous["routes"]}
    current_routes = {route["route_id"]: route for route in current["routes"]}
    route_comparisons = []
    changed_connections = []
    for route_id in sorted(current_routes, key=_route_sort_key):
        current_route = current_routes[route_id]
        previous_route = previous_routes.get(route_id)
        if previous_route is None:
            comparison = {
                "route_id": route_id,
                "previous_round_present": False,
                "current_connected": current_route["connected"],
                "current_connectivity_verdict": current_route[
                    "connectivity_verdict"
                ],
                "current_usable_for_permeability_simulation": current_route[
                    "usable_for_permeability_simulation"
                ],
                "connected_changed": True,
                "connectivity_determination_changed": True,
                "change": "ROUTE_ADDED",
            }
            route_comparisons.append(comparison)
            changed_connections.append(comparison)
            continue
        connected_changed = previous_route["connected"] != current_route["connected"]
        verdict_changed = (
            previous_route["connectivity_verdict"]
            != current_route["connectivity_verdict"]
        )
        usable_changed = (
            previous_route["usable_for_permeability_simulation"]
            != current_route["usable_for_permeability_simulation"]
        )
        determination_changed = connected_changed or verdict_changed or usable_changed
        comparison = {
            "route_id": route_id,
            "previous_round_present": True,
            "previous_connected": previous_route["connected"],
            "current_connected": current_route["connected"],
            "previous_connectivity_verdict": previous_route[
                "connectivity_verdict"
            ],
            "current_connectivity_verdict": current_route[
                "connectivity_verdict"
            ],
            "previous_usable_for_permeability_simulation": previous_route[
                "usable_for_permeability_simulation"
            ],
            "current_usable_for_permeability_simulation": current_route[
                "usable_for_permeability_simulation"
            ],
            "previous_skeleton_path_length_px": previous_route[
                "skeleton_path_length_px"
            ],
            "current_skeleton_path_length_px": current_route[
                "skeleton_path_length_px"
            ],
            "connected_changed": connected_changed,
            "connectivity_verdict_changed": verdict_changed,
            "permeability_usable_changed": usable_changed,
            "connectivity_determination_changed": determination_changed,
            "change": (
                "CONNECTIVITY_DETERMINATION_CHANGED"
                if determination_changed
                else "UNCHANGED"
            ),
        }
        route_comparisons.append(comparison)
        if determination_changed:
            changed_connections.append(comparison)

    previous_false = _event_summary(previous_snapshot, "false_connections")
    current_false = _event_summary(current_snapshot, "false_connections")
    previous_breaks = _event_summary(previous_snapshot, "breaks")
    current_breaks = _event_summary(current_snapshot, "breaks")
    previous_false_ids = {item["event_id"] for item in previous_false}
    current_false_ids = {item["event_id"] for item in current_false}
    previous_break_ids = {item["event_id"] for item in previous_breaks}
    current_break_ids = {item["event_id"] for item in current_breaks}
    return {
        "schema_version": "1.0",
        "sample_id": current["sample_id"],
        "previous_round": previous_round,
        "current_round": current_round,
        "previous_se_scale": (
            previous_snapshot.get("se_scale") if previous_snapshot else None
        ),
        "current_se_scale": current.get("se_scale"),
        "changed_connection_count": len(changed_connections),
        "changed_connections": changed_connections,
        "route_comparisons": route_comparisons,
        "topology_event_changes": {
            "false_connections_removed": sorted(
                previous_false_ids - current_false_ids
            ),
            "false_connections_added": sorted(
                current_false_ids - previous_false_ids
            ),
            "breaks_removed": sorted(previous_break_ids - current_break_ids),
            "breaks_added": sorted(current_break_ids - previous_break_ids),
            "previous_false_connections": previous_false,
            "current_false_connections": current_false,
            "previous_breaks": previous_breaks,
            "current_breaks": current_breaks,
        },
        "overall_verdict_changed": (
            previous["overall_verdict"] != current["overall_verdict"]
        ),
        "previous_overall_verdict": previous["overall_verdict"],
        "current_overall_verdict": current["overall_verdict"],
    }


def _route_sort_key(route_id: str) -> tuple[int, str]:
    digits = "".join(character for character in route_id if character.isdigit())
    return (int(digits) if digits else 0, route_id)


def _event_summary(
    snapshot: dict[str, Any] | None, key: str
) -> list[dict[str, Any]]:
    if not snapshot:
        return []
    return [
        {
            "event_id": event.get("event_id"),
            "kind": event.get("kind"),
            "location_xy": event.get("location_xy"),
            "throat_ids": event.get("throat_ids"),
            "route_id": event.get("route_id"),
        }
        for event in snapshot.get(key, [])
    ]


def write_latest(snapshot_root: Path, sample_id: str, snapshot: dict[str, Any]) -> None:
    path = snapshot_root / sample_id / "latest.json"
    atomic_write_json(
        path,
        {
            "schema_version": "1.0",
            "sample_id": sample_id,
            "round": snapshot["round"],
            "se_scale": snapshot["se_scale"],
            "snapshot_path": snapshot["snapshot_path"],
            "overall_verdict": snapshot["overall_verdict"],
            "usable_for_permeability_simulation": snapshot[
                "usable_for_permeability_simulation"
            ],
            "comparison_path": snapshot.get("comparison_path"),
        },
    )

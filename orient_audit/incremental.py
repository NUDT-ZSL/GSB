"""Local trajectory edits and incremental recomputation.

An edit is one of:

* ``{"op": "delete_samples", "start_index": k, "end_index": l}``: remove the
  contiguous inclusive sample range ``[k, l]`` (at least two points remain);
* ``{"op": "insert_samples", "at_index": k, "points": [...]}``: insert new
  samples immediately before current index ``k`` (i.e. between ``k-1`` and
  ``k``).  New points receive stable ids ``<pid>-INS-<n>`` unless an explicit
  ``sid`` is supplied.

Incremental recomputation seeds an :class:`~orient_audit.audit.AuditCache`
with the base run's per-segment grid traces and per-checkpoint circle
evaluations keyed by stable sample-id segment keys.  Only segment keys that
do not exist in the base cache (the splice boundary and new segments) are
recomputed; untouched segment judgments are reused verbatim.  The canonical
player result is then compared item-by-item against a full recomputation of
the edited track.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from .audit import AuditCache, audit_player


def apply_edit(player: dict, edit: dict) -> dict:
    """Return a new player dict with ``edit`` applied to its points."""
    edited = copy.deepcopy(player)
    pid = edited["player_id"]
    points = edited["points"]
    op = edit["op"]

    if op == "delete_samples":
        start = int(edit["start_index"])
        end = int(edit["end_index"])
        if start < 0 or end < start or end >= len(points):
            raise ValueError(
                f"delete_samples 区间非法: start={start} end={end} n={len(points)}"
            )
        if len(points) - (end - start + 1) < 2:
            raise ValueError("删除后轨迹至少保留 2 个采样点")
        del points[start:end + 1]
    elif op == "insert_samples":
        at = int(edit["at_index"])
        if not (0 <= at <= len(points)):
            raise ValueError(f"insert_samples at_index 越界: {at} n={len(points)}")
        new_points = edit.get("points", [])
        if not isinstance(new_points, list) or not new_points:
            raise ValueError("insert_samples.points 必须为非空数组")
        prepared: List[dict] = []
        for n, point in enumerate(new_points):
            if not isinstance(point, dict) or "t" not in point or "x" not in point or "y" not in point:
                raise ValueError("插入采样点必须包含 t/x/y")
            prepared.append(
                {
                    "sid": point.get("sid") or f"{pid}-INS-{n:04d}",
                    "t": point["t"],
                    "x": point["x"],
                    "y": point["y"],
                }
            )
        existing_sids = {p["sid"] for p in points}
        for point in prepared:
            if point["sid"] in existing_sids:
                raise ValueError(f"插入采样点 sid 与既有采样冲突: {point['sid']}")
            existing_sids.add(point["sid"])
        points[at:at] = prepared
    else:
        raise ValueError(f"未知编辑操作: {op!r}")

    edited["edit_applied"] = {k: v for k, v in edit.items() if k != "points"}
    return edited


def affected_segment_keys(base_player: dict, edited_player: dict) -> Dict[str, Any]:
    """Describe which segment positional indices/keys changed."""
    base_keys = [
        (base_player["points"][i]["sid"], base_player["points"][i + 1]["sid"])
        for i in range(len(base_player["points"]) - 1)
    ]
    edited_keys = [
        (edited_player["points"][i]["sid"], edited_player["points"][i + 1]["sid"])
        for i in range(len(edited_player["points"]) - 1)
    ]
    base_set = set(base_keys)
    edited_set = set(edited_keys)
    new_keys = [key for key in edited_keys if key not in base_set]
    removed_keys = [key for key in base_keys if key not in edited_set]
    new_positions = [
        i for i, key in enumerate(edited_keys) if key not in base_set
    ]
    return {
        "base_segment_count": len(base_keys),
        "edited_segment_count": len(edited_keys),
        "new_segment_keys": [[a, b] for a, b in new_keys],
        "removed_segment_keys": [[a, b] for a, b in removed_keys],
        "recomputed_segment_positions": new_positions,
    }


def incremental_audit(
    base_player: dict,
    base_cache: AuditCache,
    edit: dict,
    grid,
    rules: dict,
    zone_clause: Optional[Dict[str, str]] = None,
) -> Tuple[dict, dict, AuditCache]:
    """Apply ``edit`` and recompute only with a seeded cache.

    Returns ``(incremental_player_result, edit_scope, cache)``.
    """
    edited_player = apply_edit(base_player, edit)
    scope = affected_segment_keys(base_player, edited_player)

    inc_cache = AuditCache()
    inc_cache.seed_from(base_cache)
    inc_result = audit_player(
        edited_player, grid, rules, zone_clause=zone_clause, cache=inc_cache
    )
    scope["cache_stats"] = inc_cache.stats
    scope["edited_player_id"] = edited_player["player_id"]
    scope["edited_sample_count"] = len(edited_player["points"])
    return inc_result, scope, inc_cache


def deep_diff(a: Any, b: Any, path: str = "$") -> Optional[dict]:
    """First structural divergence between two JSON-ready values.

    Returns ``None`` when equal, otherwise ``{"path": ..., "a": ..., "b": ...}``
    with bounded value previews.
    """
    if isinstance(a, bool) or isinstance(b, bool):
        if a is not b:
            return {"path": path, "a": _preview(a), "b": _preview(b)}
        return None
    if isinstance(a, dict) and isinstance(b, dict):
        keys = sorted(set(a.keys()) | set(b.keys()))
        for key in keys:
            child_path = f"{path}.{key}"
            if key not in a:
                return {"path": child_path, "a": None, "b": _preview(b[key])}
            if key not in b:
                return {"path": child_path, "a": _preview(a[key]), "b": None}
            divergence = deep_diff(a[key], b[key], child_path)
            if divergence:
                return divergence
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return {
                "path": f"{path}.length",
                "a": len(a),
                "b": len(b),
            }
        for index, (item_a, item_b) in enumerate(zip(a, b)):
            divergence = deep_diff(item_a, item_b, f"{path}[{index}]")
            if divergence:
                return divergence
        return None
    if a != b or type(a) is not type(b):
        return {"path": path, "a": _preview(a), "b": _preview(b)}
    return None


def _preview(value: Any, limit: int = 120) -> Any:
    if isinstance(value, (dict, list)):
        text = repr(value)
        return text if len(text) <= limit else text[:limit] + "...<truncated>"
    return value


def compare_incremental_full(
    base_player: dict,
    base_cache: AuditCache,
    edit: dict,
    grid,
    rules: dict,
    zone_clause: Optional[Dict[str, str]] = None,
) -> dict:
    """Run incremental vs full recomputation on the edited track and compare."""
    inc_result, scope, inc_cache = incremental_audit(
        base_player, base_cache, edit, grid, rules, zone_clause=zone_clause
    )
    edited_player = apply_edit(base_player, edit)
    full_result = audit_player(
        edited_player, grid, rules, zone_clause=zone_clause, cache=AuditCache()
    )

    new_segment_keys = {tuple(key) for key in scope["new_segment_keys"]}
    affected_checkpoints = sorted(
        cid
        for (cid, seg_key), circle in inc_cache.cp_circle.items()
        if tuple(seg_key) in new_segment_keys and circle["intersects_closed_disk"]
    )
    scope["affected_checkpoints"] = affected_checkpoints

    inc_cmp = {key: value for key, value in inc_result.items() if key != "cache_stats"}
    full_cmp = {key: value for key, value in full_result.items() if key != "cache_stats"}
    divergence = deep_diff(inc_cmp, full_cmp)
    inc_status = {cp["cp_id"]: cp["status"] for cp in inc_result["checkpoints"]}
    full_status = {cp["cp_id"]: cp["status"] for cp in full_result["checkpoints"]}
    inc_violations = [v["violation_id"] for v in inc_result["violations"]]
    full_violations = [v["violation_id"] for v in full_result["violations"]]

    return {
        "scenario": edit.get("name", edit["op"]),
        "player_id": base_player["player_id"],
        "edit": _edit_public(edit),
        "scope": scope,
        "match": divergence is None,
        "first_divergence": divergence,
        "incremental_summary": {
            "verdict": inc_result["verdict"],
            "checkpoint_statuses": inc_status,
            "violation_ids": inc_violations,
            "violation_count": len(inc_violations),
        },
        "full_summary": {
            "verdict": full_result["verdict"],
            "checkpoint_statuses": full_status,
            "violation_ids": full_violations,
            "violation_count": len(full_violations),
        },
        "preserved_judgments": _preserved_judgments(base_player, inc_result, edit),
    }


def _edit_public(edit: dict) -> dict:
    public = {k: v for k, v in edit.items() if k != "points"}
    if "points" in edit:
        public["inserted_points"] = edit["points"]
    return public


def _preserved_judgments(base_player: dict, inc_result: dict, edit: dict) -> dict:
    """Report untouched segment judgments that survived the edit."""
    edited = apply_edit(base_player, edit)
    scope = affected_segment_keys(base_player, edited)
    new_keys = {tuple(key) for key in scope["new_segment_keys"]}
    preserved_segments = []
    for seg in inc_result["segments"]:
        key = tuple(seg["seg_key"])
        if key not in new_keys:
            trace = seg["grid_trace"]
            preserved_segments.append(
                {
                    "segment_key": seg["seg_key"],
                    "t_interval": [seg["t_start"], seg["t_end"]],
                    "cell_sequence": trace["cell_sequence"],
                    "restricted_cells": trace["restricted_cells"],
                    "obstacle_cells": trace["obstacle_cells"],
                }
            )
    preserved_violation_keys = [
        v["violation_id"]
        for v in inc_result["violations"]
        if tuple(v.get("segment_key") or []) not in new_keys
        or v["subject_type"] == "checkpoint"
    ]
    return {
        "preserved_segment_count": len(preserved_segments),
        "preserved_segments": preserved_segments,
        "preserved_violation_ids": preserved_violation_keys,
    }

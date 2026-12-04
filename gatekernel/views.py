"""Session visible views (gate / yard / truck) and before-after diffs."""

from __future__ import annotations

import sqlite3
from typing import Any

from .canonical import canonical_json, dump_view

VIEW_NAMES = ["v_gate_view", "v_yard_view", "v_truck_view"]
VIEW_TITLES = {
    "v_gate_view": "闸口视图",
    "v_yard_view": "堆场视图",
    "v_truck_view": "拖车视图",
}


def capture_views(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    return {name: dump_view(conn, name) for name in VIEW_NAMES}


def _row_key(row: dict[str, Any]) -> str:
    if row.get("appointment_id") is not None:
        return f"appointment:{row['appointment_id']}"
    return canonical_json(row)


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    fields: dict[str, dict[str, Any]] = {}
    for column in sorted(set(before) | set(after)):
        if before.get(column) != after.get(column):
            fields[column] = {"before": before.get(column), "after": after.get(column)}
    return fields


def diff_views(
    before: dict[str, list[dict[str, Any]]],
    after: dict[str, list[dict[str, Any]]],
    *,
    focus_team: str | None = None,
) -> dict[str, Any]:
    """Compute disappeared / restored / unchanged sets per view.

    ``restored`` rows are same-key rows whose values changed back after
    rollback; ``changed_fields`` carries the old (pre-rollback) and restored
    (post-rollback) values, including ``row_version`` / ``last_sp``.
    """
    result: dict[str, Any] = {"views": {}}
    for view_name in VIEW_NAMES:
        before_rows = before.get(view_name, [])
        after_rows = after.get(view_name, [])
        before_map = {_row_key(row): row for row in before_rows}
        after_map = {_row_key(row): row for row in after_rows}

        disappeared_keys = sorted(set(before_map) - set(after_map))
        appeared_keys = sorted(set(after_map) - set(before_map))
        common_keys = sorted(set(before_map) & set(after_map))

        disappeared = [before_map[key] for key in disappeared_keys]
        appeared = [after_map[key] for key in appeared_keys]
        restored: list[dict[str, Any]] = []
        unchanged_keys: list[str] = []
        for key in common_keys:
            before_row = before_map[key]
            after_row = after_map[key]
            changed = _changed_fields(before_row, after_row)
            if changed:
                restored.append(
                    {
                        "key": key,
                        "appointment_id": after_row.get("appointment_id"),
                        "team_id": after_row.get("team_id"),
                        "before_row": before_row,
                        "after_row": after_row,
                        "changed_fields": changed,
                        "version_before": before_row.get("row_version"),
                        "version_after": after_row.get("row_version"),
                        "last_sp_before": before_row.get("last_sp"),
                        "last_sp_after": after_row.get("last_sp"),
                    }
                )
            else:
                unchanged_keys.append(key)

        team_rows = None
        if focus_team is not None:
            team_before = [row for row in before_rows if row.get("team_id") == focus_team]
            team_after = [row for row in after_rows if row.get("team_id") == focus_team]
            team_diff = diff_views(
                {view_name: team_before}, {view_name: team_after}, focus_team=None
            )["views"][view_name]
            team_rows = {
                "team_id": focus_team,
                "before_rows": team_before,
                "after_rows": team_after,
                "diff": team_diff,
            }

        result["views"][view_name] = {
            "title": VIEW_TITLES[view_name],
            "before_count": len(before_rows),
            "after_count": len(after_rows),
            "disappeared": disappeared,
            "appeared": appeared,
            "restored": restored,
            "unchanged_keys": unchanged_keys,
            "counts": {
                "disappeared": len(disappeared),
                "appeared": len(appeared),
                "restored": len(restored),
                "unchanged": len(unchanged_keys),
            },
            "team_focus": team_rows,
        }
    return result


def view_diff_key_set(diff: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Compact canonical key sets used by the independent reference check."""
    compact: dict[str, dict[str, Any]] = {}
    for view_name, payload in diff["views"].items():
        compact[view_name] = {
            "disappeared": sorted(
                _row_key(row) for row in payload["disappeared"]
            ),
            "restored": sorted(
                [
                    {
                        "key": item["key"],
                        "version_before": item["version_before"],
                        "version_after": item["version_after"],
                        "last_sp_before": item["last_sp_before"],
                        "last_sp_after": item["last_sp_after"],
                    }
                    for item in payload["restored"]
                ],
                key=lambda item: canonical_json(item),
            ),
        }
    return compact

from __future__ import annotations

from typing import Any

from .rowops import apply_write_event
from .timeline import ParsedScenario


def replay_commit_order(
    parsed: ParsedScenario,
    up_to_commit_order: int | None = None,
) -> list[dict[str, Any]]:
    """Replay committed transactions in global commit order.

    The optional prefix reproduces the independent baseline for a declared
    snapshot version SV<n>.
    """
    committed = sorted(
        (txn for txn in parsed.transactions.values() if txn["outcome"] == "committed"),
        key=lambda txn: (txn["commit_seq"], txn["txn_id"]),
    )
    if up_to_commit_order is not None:
        committed = committed[: max(0, up_to_commit_order)]

    rows: dict[str, dict[str, Any]] = {}
    for txn in committed:
        for event in sorted(txn["write_events"], key=lambda event: (event["seq"], event.get("op_id", ""))):
            apply_write_event(rows, event)
    return [rows[barcode] for barcode in sorted(rows)]


def row_map(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["barcode"]: row for row in rows if "barcode" in row}


def diff_row_sets(
    snapshot_rows: list[dict[str, Any]],
    baseline_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return ordered row differences using barcode primary key positions."""
    snapshot_map = row_map(snapshot_rows)
    baseline_map = row_map(baseline_rows)
    barcodes = sorted(set(snapshot_map) | set(baseline_map))
    differences: list[dict[str, Any]] = []

    for position, barcode in enumerate(barcodes, start=1):
        snapshot_row = snapshot_map.get(barcode)
        baseline_row = baseline_map.get(barcode)
        if snapshot_row == baseline_row:
            continue
        changed_fields = sorted({
            key
            for key in set((snapshot_row or {}).keys()) | set((baseline_row or {}).keys())
            if key not in {"barcode", "batch_id"}
            and (snapshot_row or {}).get(key) != (baseline_row or {}).get(key)
        })
        differences.append({
            "position": position,
            "barcode": barcode,
            "snapshot_row": snapshot_row,
            "commit_replay_row": baseline_row,
            "changed_fields": changed_fields,
        })
    return differences


def first_diff_position(differences: list[dict[str, Any]]) -> int | None:
    return differences[0]["position"] if differences else None

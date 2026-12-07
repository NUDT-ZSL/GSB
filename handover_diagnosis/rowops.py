from __future__ import annotations

from typing import Any


def apply_write_event(rows: dict[str, dict[str, Any]], event: dict[str, Any]) -> None:
    """Apply one row-version event to a barcode-keyed row map."""
    barcode = event["barcode"]
    batch_id = event.get("batch_id")
    change_type = event.get("change_type", "update")
    payload = dict(event.get("row") or {})

    if change_type == "delete":
        rows.pop(barcode, None)
        return

    if change_type == "insert" or barcode not in rows:
        row = payload
    else:
        row = dict(rows[barcode])
        row.update(payload)

    row["barcode"] = barcode
    if batch_id is not None:
        row["batch_id"] = batch_id
    rows[barcode] = row

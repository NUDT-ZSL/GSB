from __future__ import annotations

from typing import Any

from .database import canonical_hash


ORDER_FIELDS = [
    "order_id",
    "order_no",
    "channel",
    "table_no",
    "status",
    "created_at",
    "note",
    "total_amount_cents",
]

ITEM_FIELDS = [
    "item_id",
    "order_id",
    "line_no",
    "dish_code",
    "dish_name",
    "quantity",
    "unit_price_cents",
    "line_amount_cents",
    "kitchen_batch",
]

QUARANTINE_FIELDS = [
    "quarantine_key",
    "source_version",
    "source_row_id",
    "order_id",
    "line_no",
    "item_hint",
    "item_id",
    "reason_code",
    "reason",
]


def _rows(conn, sql: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql)]


def _first_difference(
    expected: dict[str, Any],
    actual: dict[str, Any],
    fields: list[str],
) -> dict[str, Any] | None:
    for field in fields:
        if expected.get(field) != actual.get(field):
            return {
                "first_difference_field": field,
                "expected": expected.get(field),
                "actual": actual.get(field),
            }
    return None


def compare_targets(
    expected_conn,
    actual_conn,
    *,
    expected_label: str,
    actual_label: str,
) -> dict[str, Any]:
    expected_orders = {
        row["order_id"]: row
        for row in _rows(
            expected_conn,
            f"SELECT {', '.join(ORDER_FIELDS)} FROM orders ORDER BY order_id",
        )
    }
    actual_orders = {
        row["order_id"]: row
        for row in _rows(
            actual_conn,
            f"SELECT {', '.join(ORDER_FIELDS)} FROM orders ORDER BY order_id",
        )
    }
    expected_items = {
        (row["order_id"], row["line_no"]): row
        for row in _rows(
            expected_conn,
            f"SELECT {', '.join(ITEM_FIELDS)} FROM order_items ORDER BY order_id, line_no",
        )
    }
    actual_items = {
        (row["order_id"], row["line_no"]): row
        for row in _rows(
            actual_conn,
            f"SELECT {', '.join(ITEM_FIELDS)} FROM order_items ORDER BY order_id, line_no",
        )
    }
    expected_quarantine = {
        row["quarantine_key"]: row
        for row in _rows(
            expected_conn,
            f"SELECT {', '.join(QUARANTINE_FIELDS)} FROM quarantine_items "
            "ORDER BY quarantine_key",
        )
    }
    actual_quarantine = {
        row["quarantine_key"]: row
        for row in _rows(
            actual_conn,
            f"SELECT {', '.join(QUARANTINE_FIELDS)} FROM quarantine_items "
            "ORDER BY quarantine_key",
        )
    }

    order_mismatches: list[dict[str, Any]] = []
    for order_id in sorted(set(expected_orders) | set(actual_orders)):
        if order_id not in actual_orders:
            order_mismatches.append(
                {
                    "order_id": order_id,
                    "kind": "MISSING_ORDER",
                    "first_difference_field": "order_id",
                    "expected": order_id,
                    "actual": None,
                }
            )
            continue
        if order_id not in expected_orders:
            order_mismatches.append(
                {
                    "order_id": order_id,
                    "kind": "EXTRA_ORDER",
                    "first_difference_field": "order_id",
                    "expected": None,
                    "actual": order_id,
                }
            )
            continue
        difference = _first_difference(
            expected_orders[order_id], actual_orders[order_id], ORDER_FIELDS
        )
        if difference:
            order_mismatches.append({"order_id": order_id, "kind": "FIELD_MISMATCH", **difference})

    item_mismatches: list[dict[str, Any]] = []
    for key in sorted(set(expected_items) | set(actual_items)):
        order_id, line_no = key
        if key not in actual_items:
            item_mismatches.append(
                {
                    "order_id": order_id,
                    "line_no": line_no,
                    "item_id": expected_items[key]["item_id"],
                    "kind": "MISSING_ITEM",
                    "first_difference_field": "line_no",
                    "expected": line_no,
                    "actual": None,
                }
            )
            continue
        if key not in expected_items:
            item_mismatches.append(
                {
                    "order_id": order_id,
                    "line_no": line_no,
                    "item_id": actual_items[key]["item_id"],
                    "kind": "EXTRA_ITEM",
                    "first_difference_field": "line_no",
                    "expected": None,
                    "actual": line_no,
                }
            )
            continue
        difference = _first_difference(
            expected_items[key], actual_items[key], ITEM_FIELDS
        )
        if difference:
            item_mismatches.append(
                {
                    "order_id": order_id,
                    "line_no": line_no,
                    "item_id": expected_items[key]["item_id"],
                    "kind": "FIELD_MISMATCH",
                    **difference,
                }
            )

    quarantine_mismatches: list[dict[str, Any]] = []
    for key in sorted(set(expected_quarantine) | set(actual_quarantine)):
        if key not in actual_quarantine:
            quarantine_mismatches.append(
                {
                    "quarantine_key": key,
                    "kind": "MISSING_QUARANTINE_ROW",
                    "first_difference_field": "quarantine_key",
                }
            )
            continue
        if key not in expected_quarantine:
            quarantine_mismatches.append(
                {
                    "quarantine_key": key,
                    "kind": "EXTRA_QUARANTINE_ROW",
                    "first_difference_field": "quarantine_key",
                }
            )
            continue
        difference = _first_difference(
            expected_quarantine[key], actual_quarantine[key], QUARANTINE_FIELDS
        )
        if difference:
            quarantine_mismatches.append(
                {
                    "quarantine_key": key,
                    "kind": "FIELD_MISMATCH",
                    **difference,
                }
            )

    orphan_items = _rows(
        actual_conn,
        """
        SELECT i.order_id, i.item_id, i.line_no
        FROM order_items i
        LEFT JOIN orders o ON o.order_id = i.order_id
        WHERE o.order_id IS NULL
        ORDER BY i.item_id
        """,
    )
    amount_errors = [
        row
        for row in actual_items.values()
        if row["unit_price_cents"] * row["quantity"] != row["line_amount_cents"]
    ]
    expected_hash = canonical_hash(
        {
            "orders": list(expected_orders.values()),
            "order_items": list(expected_items.values()),
            "quarantine": list(expected_quarantine.values()),
        }
    )
    actual_hash = canonical_hash(
        {
            "orders": list(actual_orders.values()),
            "order_items": list(actual_items.values()),
            "quarantine": list(actual_quarantine.values()),
        }
    )
    orphan_detail_cases = [
        row
        for row in actual_quarantine.values()
        if row["reason_code"] == "ORPHAN_DETAIL"
    ]
    default_batch_items = [
        row
        for row in actual_items.values()
        if row["kitchen_batch"] == "KITCHEN-PENDING"
    ]
    assigned_batch_items = [
        row
        for row in actual_items.values()
        if row["kitchen_batch"] != "KITCHEN-PENDING"
    ]
    mismatch_count = (
        len(order_mismatches)
        + len(item_mismatches)
        + len(quarantine_mismatches)
        + len(orphan_items)
        + len(amount_errors)
    )
    return {
        "expected_label": expected_label,
        "actual_label": actual_label,
        "orders_compared": len(expected_orders),
        "items_compared": len(expected_items),
        "quarantine_rows_compared": len(expected_quarantine),
        "order_mismatches": order_mismatches,
        "item_mismatches": item_mismatches,
        "quarantine_mismatches": quarantine_mismatches,
        "orphan_items_in_target": orphan_items,
        "amount_arithmetic_errors": amount_errors,
        "coverage": {
            "orphan_detail_cases": len(orphan_detail_cases),
            "orphan_detail_keys": [
                {
                    "source_row_id": row["source_row_id"],
                    "order_id": row["order_id"],
                    "reason_code": row["reason_code"],
                }
                for row in orphan_detail_cases
            ],
            "amount_conversion_and_line_arithmetic": {
                "checked_items": len(actual_items),
                "errors": len(amount_errors),
            },
            "kitchen_batch_default_fill": {
                "default_items": len(default_batch_items),
                "kds_assigned_items": len(assigned_batch_items),
            },
        },
        "expected_state_hash": expected_hash,
        "actual_state_hash": actual_hash,
        "mismatch_count": mismatch_count,
        "passed": bool(mismatch_count == 0 and expected_hash == actual_hash),
    }


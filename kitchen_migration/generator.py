from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from . import SEED, SIMULATION_START


MENU = [
    ("D001", "招牌牛肉面", 3600),
    ("D002", "鲜虾云吞面", 3200),
    ("D003", "豉油鸡饭", 2800),
    ("D004", "时蔬", 1200),
    ("D005", "冻柠茶", 800),
    ("D006", "例汤", 600),
    ("D007", "叉烧饭", 3000),
    ("D008", "陈皮红豆沙", 1000),
]

LEGACY_COLUMNS = [
    "order_id",
    "order_sn",
    "order_time",
    "placed_at",
    "dining_type",
    "source_channel",
    "table_code",
    "status",
    "order_note",
    "rider_note",
    "dish_id",
    "dish_code",
    "dish_name",
    "qty",
    "quantity",
    "line_no",
    "unit_price_cents",
    "unit_price_yuan",
    "line_total_cents",
    "amount_yuan",
    "order_total_cents",
    "payable_amount_yuan",
    "delivery_fee_yuan",
    "promo_code",
    "table_note",
]


def cents_to_yuan(cents: int) -> str:
    return f"{cents / 100:.2f}"


def historical_item_id(order_id: str, line_no: int) -> str:
    suffix = order_id[4:] if order_id.startswith("ORD-") else order_id
    return f"ITM-{suffix}-{line_no:02d}"


def event_item_id(event_seq: int) -> str:
    return f"POS-{event_seq:06d}"


def _time_at(minutes: int) -> str:
    start = datetime.fromisoformat(SIMULATION_START)
    return (start + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _base_row(**values: Any) -> dict[str, Any]:
    row = {column: None for column in LEGACY_COLUMNS}
    row.update(values)
    return row


def generate_snapshot() -> list[dict[str, Any]]:
    rng = random.Random(SEED)
    rows: list[dict[str, Any]] = []
    next_row_id = 1

    for order_index in range(18):
        order_id = f"ORD-20261129-{order_index + 1:04d}"
        order_minute = order_index * 2
        item_count = rng.randint(1, 3)
        if order_index in {13, 14}:
            item_count = max(2, item_count)
        chosen = [MENU[rng.randrange(len(MENU))] for _ in range(item_count)]
        version = "v1_opening" if order_index < 12 else "v2_delivery"
        order_total_cents = sum(price * 1 for _, _, price in chosen)

        if version == "v1_opening":
            dining_type = ("堂食", "外带", "自取")[order_index % 3]
            table_code = (
                f"T{order_index + 1:02d}" if dining_type == "堂食" else "TAKEAWAY"
            )
            order_time = _time_at(order_minute)
            for line_index, (dish_code, dish_name, unit_price) in enumerate(chosen, 1):
                table_value = table_code
                if order_index == 2 and line_index == 2:
                    table_value = "T99"
                row = _base_row(
                    source_version=version,
                    source_table="orders",
                    order_id=order_id,
                    order_time=order_time,
                    dining_type=dining_type,
                    table_code=table_value,
                    dish_id=dish_code,
                    dish_name=dish_name,
                    qty=1,
                    unit_price_cents=unit_price,
                    line_total_cents=unit_price,
                    order_total_cents=order_total_cents,
                    order_note="少盐" if order_index % 5 == 0 else None,
                    table_note="靠窗" if order_index in {1, 7} and line_index == 1 else None,
                )
                row["row_id"] = next_row_id
                next_row_id += 1
                rows.append(row)
        else:
            channel = "外卖" if order_index % 2 == 0 else "小程序"
            status = "PAID"
            placed_at = _time_at(order_minute)
            order_sn = f"W20261129{order_index + 1:04d}"
            for line_index, (dish_code, dish_name, unit_price) in enumerate(chosen, 1):
                amount_text = cents_to_yuan(unit_price)
                unit_text = cents_to_yuan(unit_price)
                if order_index == 13 and line_index == 1:
                    amount_text = "待定"
                if order_index == 14 and line_index == 2:
                    unit_text = "议价"
                    amount_text = "待定"
                row = _base_row(
                    source_version=version,
                    source_table="orders_flat",
                    order_id=order_id,
                    order_sn=order_sn,
                    line_no=line_index,
                    dish_code=dish_code,
                    dish_name=dish_name,
                    quantity=1,
                    unit_price_yuan=unit_text,
                    amount_yuan=amount_text,
                    payable_amount_yuan=cents_to_yuan(order_total_cents),
                    source_channel=channel,
                    status=status,
                    placed_at=placed_at,
                    delivery_fee_yuan="3.00" if order_index % 2 == 0 else None,
                    rider_note="放前台" if order_index == 12 else None,
                    promo_code="NEW5" if order_index == 16 else None,
                )
                row["row_id"] = next_row_id
                next_row_id += 1
                rows.append(row)

    orphan = _base_row(
        source_version="v1_opening",
        source_table="orders",
        order_id=None,
        order_time=_time_at(45),
        dining_type="堂食",
        table_code="T88",
        dish_id="D004",
        dish_name="时蔬",
        qty=1,
        unit_price_cents=1200,
        line_total_cents=1200,
        order_total_cents=1200,
        order_note="拆分时无订单归属",
    )
    orphan["row_id"] = next_row_id
    rows.append(orphan)
    return rows


def _pos_payload(
    order_id: str,
    at: str,
    dish_id: str,
    dish_name: str,
    unit_price_cents: int,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "order_id": order_id,
        "order_time": at,
        "dining_type": "堂食",
        "table_code": "T-EVT",
        "dish_id": dish_id,
        "dish_name": dish_name,
        "qty": 1,
        "unit_price_cents": unit_price_cents,
        "line_total_cents": unit_price_cents,
        "order_total_cents": unit_price_cents,
        "order_note": "并发点单",
    }
    if extra:
        payload.update(extra)
    return payload


def generate_events() -> list[dict[str, Any]]:
    events = [
        {
            "seq": 1,
            "at": "2026-11-29T12:28:30+08:00",
            "source": "POS_LEGACY",
            "op": "insert_order",
            "payload": _pos_payload(
                "ORD-EVT-0001", "2026-11-29T12:28:30+08:00", "D001", "招牌牛肉面", 3600
            ),
        },
        {
            "seq": 2,
            "at": "2026-11-29T12:29:20+08:00",
            "source": "POS_LEGACY",
            "op": "insert_order",
            "payload": _pos_payload(
                "ORD-EVT-0002", "2026-11-29T12:29:20+08:00", "D005", "冻柠茶", 800
            ),
        },
        {
            "seq": 3,
            "at": "2026-11-29T12:30:20+08:00",
            "source": "KDS_NEW",
            "op": "set_kitchen_batch",
            "payload": {
                "item_id": historical_item_id("ORD-20261129-0001", 1),
                "kitchen_batch": "KDS-1230-A",
            },
        },
        {
            "seq": 4,
            "at": "2026-11-29T12:30:40+08:00",
            "source": "POS_LEGACY",
            "op": "insert_order",
            "payload": _pos_payload(
                "ORD-EVT-0003", "2026-11-29T12:30:40+08:00", "D003", "豉油鸡饭", 2800
            ),
        },
        {
            "seq": 5,
            "at": "2026-11-29T12:31:20+08:00",
            "source": "POS_LEGACY",
            "op": "insert_order",
            "payload": _pos_payload(
                "ORD-EVT-0004",
                "2026-11-29T12:31:20+08:00",
                "D007",
                "叉烧饭",
                3000,
                extra={"delivery_fee_yuan": "3.00", "promo_code": "EVT5"},
            ),
        },
        {
            "seq": 6,
            "at": "2026-11-29T12:32:20+08:00",
            "source": "KDS_NEW",
            "op": "set_kitchen_batch",
            "payload": {
                "item_id": historical_item_id("ORD-20261129-0005", 1),
                "kitchen_batch": "KDS-1232-B",
            },
        },
        {
            "seq": 7,
            "at": "2026-11-29T12:33:20+08:00",
            "source": "POS_LEGACY",
            "op": "insert_order",
            "payload": {
                "order_time": "2026-11-29T12:33:20+08:00",
                "dining_type": "堂食",
                "dish_id": "D006",
                "dish_name": "例汤",
                "qty": 1,
                "unit_price_cents": 600,
                "line_total_cents": 600,
                "order_total_cents": 600,
            },
        },
        {
            "seq": 8,
            "at": "2026-11-29T12:34:00+08:00",
            "source": "KDS_NEW",
            "op": "set_kitchen_batch",
            "payload": {
                "item_id": historical_item_id("ORD-20261129-0009", 1),
                "kitchen_batch": "KDS-1234-C",
            },
        },
    ]
    return events


def plan_batches(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in sorted(rows, key=lambda item: item["row_id"]):
        key = row["order_id"] if row["order_id"] else "__ORPHAN__"
        groups.setdefault(key, []).append(row)
    ordered_groups = sorted(groups.values(), key=lambda group: group[0]["row_id"])

    batches: list[dict[str, Any]] = []
    group_cursor = 0
    batch_no = 1
    v1_columns = [
        "order_id",
        "order_time",
        "dining_type",
        "table_code",
        "dish_id",
        "dish_name",
        "qty",
        "unit_price_cents",
        "line_total_cents",
        "order_total_cents",
        "order_note",
    ]
    while group_cursor < len(ordered_groups):
        selected = ordered_groups[group_cursor : group_cursor + 4]
        group_cursor += 4
        batch_rows = [row for group in selected for row in group]
        row_start = min(row["row_id"] for row in batch_rows)
        row_end = max(row["row_id"] for row in batch_rows)
        is_last = group_cursor >= len(ordered_groups)
        if is_last:
            row_end = 9223372036854775807
        switch_at = f"2026-11-29T12:{29 + batch_no:02d}:00+08:00"
        before_mode = "LEGACY_POS_PROJECTION" if batch_no == 1 else f"TARGET_COMPAT_GEN_{batch_no - 1}"
        after_mode = f"TARGET_COMPAT_GEN_{batch_no}"
        batches.append(
            {
                "batch_no": batch_no,
                "source_table": "legacy_orders",
                "row_start": row_start,
                "row_end": row_end,
                "row_range_includes_future_legacy_rows": is_last,
                "initial_row_count": len(batch_rows),
                "order_ids": [
                    group[0]["order_id"] for group in selected if group[0]["order_id"]
                ],
                "switch_at": switch_at,
                "effective_at": "COMMIT",
                "transaction_boundary": (
                    "BEGIN IMMEDIATE -> migrate rows -> switch compatibility view -> "
                    "drain logical-time events through the new view -> checkpoint -> COMMIT "
                    "(single writer-critical-section)"
                ),
                "view_before": {
                    "mode": before_mode,
                    "pos_object": "pos_orders",
                    "pos_columns": v1_columns,
                    "kitchen_object": "orders + order_items",
                },
                "view_after": {
                    "mode": after_mode,
                    "pos_object": "pos_orders (v1-compatible projection)",
                    "pos_columns": v1_columns,
                    "kitchen_object": "orders + order_items (direct)",
                    "kitchen_columns": [
                        "order_id",
                        "item_id",
                        "dish_code",
                        "quantity",
                        "unit_price_cents",
                        "line_amount_cents",
                        "kitchen_batch",
                    ],
                },
                "gap_guard": (
                    "视图 DDL、位点、本批数据与逻辑时刻事件同事务提交；SQLite 写锁使切换窗内到达的"
                    "点单在提交后进入新视图，不存在旧/新视图各写一半的窗口。"
                ),
            }
        )
        batch_no += 1
    return batches


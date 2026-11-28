from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from .generator import event_item_id, historical_item_id


KITCHEN_DEFAULT = "KITCHEN-PENDING"
SIDELINE_COLUMNS = {
    "delivery_fee_yuan",
    "promo_code",
    "rider_note",
    "table_note",
}


class MoneyParseError(ValueError):
    pass


def yuan_to_cents(value: Any) -> int:
    if value is None or value == "":
        raise MoneyParseError("金额为空")
    if isinstance(value, bool):
        raise MoneyParseError("布尔值不是金额")
    if isinstance(value, int):
        decimal_value = Decimal(value)
    elif isinstance(value, float):
        decimal_value = Decimal(str(value))
    else:
        text = str(value).strip()
        text = text.replace("￥", "").replace("¥", "").replace(",", "")
        if text.endswith("元"):
            text = text[:-1].strip()
        try:
            decimal_value = Decimal(text)
        except InvalidOperation as exc:
            raise MoneyParseError(f"无法解析金额: {value!r}") from exc
    cents = (decimal_value * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(cents)


def int_value(value: Any) -> int:
    if value is None or value == "":
        raise ValueError("整数为空")
    if isinstance(value, bool):
        raise ValueError("布尔值不是整数")
    return int(value)


def _first_nonempty(row: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None and value != "":
            return value
    return None


def _quarantine_record(
    row: dict[str, Any],
    reason_code: str,
    reason: str,
    *,
    line_no: int | None = None,
    item_id: str | None = None,
) -> dict[str, Any]:
    raw = {
        key: value
        for key, value in row.items()
        if value is not None and key not in {"migrated_batch"}
    }
    order_id = row.get("order_id")
    item_hint = f"{row.get('dish_id') or row.get('dish_code') or '?'}:{row.get('dish_name') or '?'}"
    return {
        "quarantine_key": f"{row.get('source_version') or 'unknown'}:{row.get('row_id')}",
        "source_version": row.get("source_version") or "unknown",
        "source_row_id": row.get("row_id"),
        "order_id": order_id,
        "line_no": line_no,
        "item_hint": item_hint,
        "item_id": item_id,
        "reason_code": reason_code,
        "reason": reason,
        "raw_json": json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
    }


def _conflict_record(
    conflict_type: str,
    *,
    scope_type: str,
    source_version: str | None,
    source_row_id: int | None,
    order_id: str | None,
    line_no: int | None = None,
    item_id: str | None = None,
    field: str | None = None,
    source_values: list[Any] | None = None,
    resolution: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "conflict_type": conflict_type,
        "scope_type": scope_type,
        "source_version": source_version,
        "source_row_id": source_row_id,
        "order_id": order_id,
        "line_no": line_no,
        "item_id": item_id,
        "field": field,
        "source_values": source_values or [],
        "resolution": resolution,
        "reason": reason,
    }


def _normalize_group(order_id: str | None, rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(rows, key=lambda row: (row.get("row_id") is None, row.get("row_id") or 0))
    items: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    used_line_numbers: set[int] = set()
    source_row_ids: list[int] = []

    if not order_id:
        for row in rows:
            if row.get("row_id") is not None:
                source_row_ids.append(row["row_id"])
            quarantined.append(
                _quarantine_record(
                    row,
                    "ORPHAN_DETAIL",
                    "扁平行没有可归属的 order_id；拆分后无法建立 orders 外键，整行旁置。",
                )
            )
            conflicts.append(
                _conflict_record(
                    "ORPHAN_DETAIL",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=None,
                    line_no=row.get("line_no"),
                    item_id=None,
                    resolution="QUARANTINE",
                    reason="缺少订单归属，不允许写入非空 order_items.order_id。",
                )
            )
        return {
            "order": None,
            "items": items,
            "quarantine": quarantined,
            "conflicts": conflicts,
            "source_row_ids": source_row_ids,
        }

    derived_line_no = 0
    for row in rows:
        source_row_ids.append(row["row_id"])
        derived_line_no += 1
        explicit_line_no = row.get("line_no")
        try:
            line_no = int_value(explicit_line_no) if explicit_line_no is not None else derived_line_no
            if line_no <= 0:
                raise ValueError("行号必须为正")
        except (TypeError, ValueError):
            quarantined.append(
                _quarantine_record(row, "INVALID_LINE_NO", "明细行号不可解析或不为正数。")
            )
            conflicts.append(
                _conflict_record(
                    "INVALID_LINE_NO",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=None,
                    resolution="QUARANTINE",
                    reason="无法形成唯一 (order_id, line_no)。",
                )
            )
            continue
        if line_no in used_line_numbers:
            item_id = historical_item_id(order_id, line_no)
            quarantined.append(
                _quarantine_record(
                    row,
                    "DUPLICATE_LINE_NO",
                    f"订单内行号 {line_no} 重复，无法建立唯一明细。",
                    line_no=line_no,
                    item_id=item_id,
                )
            )
            conflicts.append(
                _conflict_record(
                    "DUPLICATE_LINE_NO",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=line_no,
                    item_id=item_id,
                    resolution="QUARANTINE",
                    reason="保留首行，重复行整行旁置，避免覆盖。",
                )
            )
            continue
        used_line_numbers.add(line_no)

        dish_code = _first_nonempty(row, ["dish_id", "dish_code", "sku_code"])
        dish_name = _first_nonempty(row, ["dish_name", "sku_name"])
        if not dish_code or not dish_name:
            quarantined.append(
                _quarantine_record(
                    row,
                    "MISSING_DISH_FIELDS",
                    "菜品编码或名称为空，无法形成完整明细。",
                    line_no=line_no,
                )
            )
            conflicts.append(
                _conflict_record(
                    "MISSING_DISH_FIELDS",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=line_no,
                    resolution="QUARANTINE",
                    reason="目标明细不允许缺失菜品编码/名称。",
                )
            )
            continue

        try:
            quantity = int_value(_first_nonempty(row, ["qty", "quantity"]))
            if quantity <= 0:
                raise ValueError("数量必须为正")
        except (TypeError, ValueError):
            quarantined.append(
                _quarantine_record(
                    row,
                    "INVALID_QUANTITY",
                    "数量不可解析或不大于零。",
                    line_no=line_no,
                )
            )
            conflicts.append(
                _conflict_record(
                    "INVALID_QUANTITY",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=line_no,
                    resolution="QUARANTINE",
                    reason="无法计算可信行金额。",
                )
            )
            continue

        unit_price_cents: int | None
        if row.get("unit_price_cents") is not None:
            try:
                unit_price_cents = int_value(row["unit_price_cents"])
            except (TypeError, ValueError):
                unit_price_cents = None
        else:
            try:
                unit_price_cents = yuan_to_cents(row.get("unit_price_yuan"))
            except MoneyParseError:
                unit_price_cents = None
        if unit_price_cents is None:
            quarantined.append(
                _quarantine_record(
                    row,
                    "INVALID_UNIT_PRICE",
                    "单价缺失或不可换算为分；不猜测价格。",
                    line_no=line_no,
                )
            )
            conflicts.append(
                _conflict_record(
                    "INVALID_UNIT_PRICE",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=line_no,
                    resolution="QUARANTINE",
                    reason="单价不可解析，整行不得半迁移。",
                )
            )
            continue

        line_amount_cents: int | None
        if row.get("line_total_cents") is not None:
            try:
                line_amount_cents = int_value(row["line_total_cents"])
            except (TypeError, ValueError):
                line_amount_cents = None
        else:
            try:
                line_amount_cents = yuan_to_cents(row.get("amount_yuan"))
            except MoneyParseError:
                line_amount_cents = None
        expected_amount = unit_price_cents * quantity
        if line_amount_cents is None:
            line_amount_cents = expected_amount
            conflicts.append(
                _conflict_record(
                    "RECOVERED_LINE_AMOUNT",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=line_no,
                    field="line_amount_cents",
                    source_values=[row.get("amount_yuan")],
                    resolution="RECOMPUTE_UNIT_PRICE_TIMES_QUANTITY",
                    reason="源行金额损坏但单价与数量可用，按单价×数量重建并按分取整。",
                )
            )
        elif line_amount_cents != expected_amount:
            conflicts.append(
                _conflict_record(
                    "LINE_AMOUNT_MISMATCH",
                    scope_type="item",
                    source_version=row.get("source_version"),
                    source_row_id=row.get("row_id"),
                    order_id=order_id,
                    line_no=line_no,
                    field="line_amount_cents",
                    source_values=[line_amount_cents, expected_amount],
                    resolution="RECOMPUTE_UNIT_PRICE_TIMES_QUANTITY",
                    reason="目标无折扣/附加费落点，统一按单价×数量消除金额歧义。",
                )
            )
            line_amount_cents = expected_amount

        event_seq = row.get("_event_seq")
        if event_seq is not None:
            item_id = event_item_id(int(event_seq))
        else:
            item_id = historical_item_id(order_id, line_no)
        item = {
            "item_id": item_id,
            "order_id": order_id,
            "line_no": line_no,
            "dish_code": str(dish_code),
            "dish_name": str(dish_name),
            "quantity": quantity,
            "unit_price_cents": unit_price_cents,
            "line_amount_cents": line_amount_cents,
            "kitchen_batch": KITCHEN_DEFAULT,
            "_source_version": row.get("source_version"),
            "_source_row_id": row.get("row_id"),
            "_source_event_seq": event_seq,
        }
        items.append(item)

    valid_rows = [row for row in rows if row["row_id"] in {item["_source_row_id"] for item in items}]
    header_candidates = [
        ("order_no", ["order_sn"]),
        ("channel", ["dining_type", "source_channel"]),
        ("table_no", ["table_code"]),
        ("status", ["status"]),
        ("created_at", ["order_time", "placed_at"]),
        ("note", ["order_note"]),
    ]
    header: dict[str, Any] = {"order_id": order_id}
    for target_field, keys in header_candidates:
        values = [
            (row.get("row_id"), _first_nonempty(row, keys))
            for row in valid_rows
            if _first_nonempty(row, keys) is not None
        ]
        nonempty_values = [entry for entry in values if entry[1] is not None]
        chosen: Any = None
        chosen_row: int | None = None
        for row_id, value in nonempty_values:
            chosen = value
            chosen_row = row_id
            break
        header[target_field] = chosen
        distinct: list[Any] = []
        for _, value in nonempty_values:
            if value not in distinct:
                distinct.append(value)
        if len(distinct) > 1:
            first_row = min(entry[0] for entry in nonempty_values)
            conflicts.append(
                _conflict_record(
                    "HEADER_FIELD_CONFLICT",
                    scope_type="order",
                    source_version=rows[0].get("source_version"),
                    source_row_id=first_row,
                    order_id=order_id,
                    field=target_field,
                    source_values=distinct,
                    resolution="LOWEST_SOURCE_ROW_ID_WINS",
                    reason=f"同一订单头字段出现多值；取 source row_id={chosen_row} 的值，冲突详情旁置。",
                )
            )

    explicit_totals: list[int] = []
    for row in rows:
        value: int | None = None
        if row.get("order_total_cents") is not None:
            try:
                value = int_value(row["order_total_cents"])
            except (TypeError, ValueError):
                value = None
        elif row.get("payable_amount_yuan") is not None:
            try:
                value = yuan_to_cents(row["payable_amount_yuan"])
            except MoneyParseError:
                value = None
        if value is not None:
            explicit_totals.append(value)

    line_sum = sum(item["line_amount_cents"] for item in items)
    if not items:
        return {
            "order": None,
            "items": [],
            "quarantine": quarantined,
            "conflicts": conflicts,
            "source_row_ids": source_row_ids,
        }
    if quarantined:
        total = line_sum
        if explicit_totals:
            conflicts.append(
                _conflict_record(
                    "ORDER_TOTAL_REDUCED_BY_QUARANTINE",
                    scope_type="order",
                    source_version=rows[0].get("source_version"),
                    source_row_id=rows[0].get("row_id"),
                    order_id=order_id,
                    field="total_amount_cents",
                    source_values=sorted(set(explicit_totals)),
                    resolution="REBUILD_FROM_VALID_ITEMS",
                    reason="订单含旁置明细，订单总额按已迁移有效明细重建，避免把旁置行算入目标金额。",
                )
            )
    elif explicit_totals and len(set(explicit_totals)) == 1:
        total = explicit_totals[0]
        if total != line_sum:
            conflicts.append(
                _conflict_record(
                    "ORDER_TOTAL_MISMATCH",
                    scope_type="order",
                    source_version=rows[0].get("source_version"),
                    source_row_id=rows[0].get("row_id"),
                    order_id=order_id,
                    field="total_amount_cents",
                    source_values=[total, line_sum],
                    resolution="SOURCE_TOTAL_KEPT",
                    reason="订单总额与明细合计不同；保留源订单总额并在报告中标记，不静默改写。",
                )
            )
    elif explicit_totals:
        total = line_sum
        conflicts.append(
            _conflict_record(
                "ORDER_TOTAL_CONFLICT",
                scope_type="order",
                source_version=rows[0].get("source_version"),
                source_row_id=rows[0].get("row_id"),
                order_id=order_id,
                field="total_amount_cents",
                source_values=sorted(set(explicit_totals)),
                resolution="REBUILD_FROM_VALID_ITEMS",
                reason="同订单源总额多值，按有效明细金额合计裁决。",
            )
        )
    else:
        total = line_sum

    header["total_amount_cents"] = total
    header["_provenance_row_id"] = min(item["_source_row_id"] for item in items)
    return {
        "order": header,
        "items": items,
        "quarantine": quarantined,
        "conflicts": conflicts,
        "source_row_ids": source_row_ids,
    }


def normalize_source_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        order_id = row.get("order_id") or ""
        grouped[order_id].append(row)
    orders: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    source_row_ids: list[int] = []
    for order_id, group_rows in sorted(
        grouped.items(), key=lambda pair: min(row["row_id"] for row in pair[1])
    ):
        normalized = _normalize_group(order_id or None, group_rows)
        if normalized["order"] is not None:
            orders.append(normalized["order"])
        items.extend(normalized["items"])
        quarantine.extend(normalized["quarantine"])
        conflicts.extend(normalized["conflicts"])
        source_row_ids.extend(normalized["source_row_ids"])
    return {
        "orders": orders,
        "items": items,
        "quarantine": quarantine,
        "conflicts": conflicts,
        "stats": {
            "source_rows": len(rows),
            "orders": len(orders),
            "items": len(items),
            "quarantine": len(quarantine),
            "conflicts": len(conflicts),
            "yuan_converted_rows": sum(
                1
                for row in rows
                if row.get("unit_price_yuan") is not None
                or row.get("amount_yuan") is not None
                or row.get("payable_amount_yuan") is not None
            ),
            "kitchen_default_rows": sum(
                1
                for row in rows
                if row.get("source_version") != "v3_redesign"
            ),
            "source_row_ids": sorted(source_row_ids),
        },
    }


def normalize_pos_event(event: dict[str, Any]) -> dict[str, Any]:
    payload = dict(event.get("payload") or {})
    sideline = [
        {
            "source_column": key,
            "raw_value": payload[key],
            "reason_code": "UNMIGRATABLE_COLUMN_TOUCHED",
            "reason": "旧版写入携带无目标落点的列；迁移可迁移字段，原值显式旁置。",
        }
        for key in sorted(SIDELINE_COLUMNS)
        if key in payload and payload[key] not in (None, "")
    ]
    row = {
        key: value
        for key, value in payload.items()
        if key not in SIDELINE_COLUMNS
    }
    row.update(
        {
            "row_id": None,
            "source_version": "pos_write_compat",
            "source_table": "pos_orders",
            "status": "POS_VIEW",
            "_event_seq": event["seq"],
        }
    )
    if not row.get("order_id"):
        return {
            "result": "REJECTED",
            "reason_code": "MISSING_ORDER_OWNERSHIP",
            "reason": "写入没有 order_id，无法确定订单头/明细归属；整条拒绝并进入 rejected_writes。",
            "sideline": sideline,
            "order": None,
            "items": [],
            "quarantine": [],
            "conflicts": [],
        }
    normalized = normalize_source_rows([row])
    if not normalized["orders"] or not normalized["items"]:
        reasons = "；".join(item["reason"] for item in normalized["quarantine"]) or "无法形成完整明细"
        return {
            "result": "REJECTED",
            "reason_code": normalized["quarantine"][0]["reason_code"] if normalized["quarantine"] else "INVALID_WRITE",
            "reason": f"写入无法安全归一：{reasons}",
            "sideline": sideline,
            "order": None,
            "items": [],
            "quarantine": normalized["quarantine"],
            "conflicts": normalized["conflicts"],
        }
    return {
        "result": "ACCEPTED_WITH_SIDELINE" if sideline else "ACCEPTED",
        "reason_code": None,
        "reason": "按旧版兼容视图映射到订单头/明细，金额统一为分。" if not sideline else "可迁移字段写入目标，无落点列显式旁置。",
        "sideline": sideline,
        "order": normalized["orders"][0],
        "items": normalized["items"],
        "quarantine": normalized["quarantine"],
        "conflicts": normalized["conflicts"],
    }


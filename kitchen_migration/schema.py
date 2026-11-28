from __future__ import annotations

import re
from collections import OrderedDict
from copy import deepcopy
from typing import Any

from . import SEED


TARGET_TABLES: "OrderedDict[str, dict[str, Any]]" = OrderedDict(
    [
        (
            "orders",
            {
                "description": "订单头；只保留订单级属性。",
                "fields": [
                    {"name": "order_id", "type": "TEXT", "nullable": False, "semantic": "order_id"},
                    {"name": "order_no", "type": "TEXT", "nullable": True, "semantic": "order_no"},
                    {"name": "channel", "type": "TEXT", "nullable": True, "semantic": "channel"},
                    {"name": "table_no", "type": "TEXT", "nullable": True, "semantic": "table_no"},
                    {"name": "status", "type": "TEXT", "nullable": True, "semantic": "status"},
                    {"name": "created_at", "type": "TEXT", "nullable": False, "semantic": "created_at"},
                    {"name": "note", "type": "TEXT", "nullable": True, "semantic": "note"},
                    {
                        "name": "total_amount_cents",
                        "type": "INTEGER",
                        "nullable": False,
                        "semantic": "order_total",
                        "unit": "分",
                    },
                ],
            },
        ),
        (
            "order_items",
            {
                "description": "订单菜品明细；出餐批次为必填。",
                "fields": [
                    {"name": "item_id", "type": "TEXT", "nullable": False, "semantic": "item_id"},
                    {"name": "order_id", "type": "TEXT", "nullable": False, "semantic": "order_id"},
                    {"name": "line_no", "type": "INTEGER", "nullable": False, "semantic": "line_no"},
                    {"name": "dish_code", "type": "TEXT", "nullable": False, "semantic": "dish_code"},
                    {"name": "dish_name", "type": "TEXT", "nullable": False, "semantic": "dish_name"},
                    {"name": "quantity", "type": "INTEGER", "nullable": False, "semantic": "quantity"},
                    {
                        "name": "unit_price_cents",
                        "type": "INTEGER",
                        "nullable": False,
                        "semantic": "unit_price",
                        "unit": "分",
                    },
                    {
                        "name": "line_amount_cents",
                        "type": "INTEGER",
                        "nullable": False,
                        "semantic": "line_amount",
                        "unit": "分",
                    },
                    {
                        "name": "kitchen_batch",
                        "type": "TEXT",
                        "nullable": False,
                        "semantic": "kitchen_batch",
                        "default": "KITCHEN-PENDING",
                    },
                ],
            },
        ),
    ]
)


SCHEMA_VERSION_ORDER = ["v1_opening", "v2_delivery", "v3_redesign"]


def _col(
    name: str,
    type_: str,
    description: str,
    *,
    nullable: bool = True,
    unit: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "name": name,
        "type": type_,
        "nullable": nullable,
        "description": description,
    }
    if unit:
        result["unit"] = unit
    return result


def build_schema_documents() -> dict[str, Any]:
    """Return the three deliberately inconsistent historical descriptions."""
    v1 = {
        "schema_version": "v1_opening",
        "label": "开业初期",
        "seed": SEED,
        "notes": "早期 POS 以一行一菜品的扁平订单写入，金额全部用分。",
        "tables": [
            {
                "name": "orders",
                "layout": "flat",
                "description": "POS 扁平订单表",
                "columns": [
                    _col("order_id", "TEXT", "订单主键", nullable=False),
                    _col("order_time", "TEXT", "下单时间", nullable=False),
                    _col("dining_type", "TEXT", "堂食、外带等渠道"),
                    _col("table_code", "TEXT", "桌台编号"),
                    _col("dish_id", "TEXT", "菜品编码", nullable=False),
                    _col("dish_name", "TEXT", "菜品名称", nullable=False),
                    _col("qty", "INTEGER", "数量", nullable=False),
                    _col("unit_price_cents", "INTEGER", "单价，人民币分", nullable=False, unit="分"),
                    _col("line_total_cents", "INTEGER", "行金额，人民币分", nullable=False, unit="分"),
                    _col("order_total_cents", "INTEGER", "订单金额，人民币分", nullable=False, unit="分"),
                    _col("order_note", "TEXT", "订单备注"),
                    _col("table_note", "TEXT", "旧版桌台备注"),
                ],
            }
        ],
    }

    v2 = {
        "schema_version": "v2_delivery",
        "label": "外卖接入期",
        "seed": SEED,
        "notes": "外卖接入后仍为扁平表；外卖金额以元保存，并增加配送字段。",
        "tables": [
            {
                "name": "orders_flat",
                "layout": "flat",
                "description": "外卖接入后的扁平行",
                "columns": [
                    _col("order_id", "TEXT", "订单主键", nullable=False),
                    _col("order_sn", "TEXT", "渠道订单号"),
                    _col("line_no", "INTEGER", "菜品行号", nullable=False),
                    _col("dish_code", "TEXT", "菜品编码", nullable=False),
                    _col("dish_name", "TEXT", "菜品名称", nullable=False),
                    _col("quantity", "INTEGER", "数量", nullable=False),
                    _col("unit_price_yuan", "DECIMAL(10,2)", "单价，人民币元", nullable=False, unit="元"),
                    _col("amount_yuan", "DECIMAL(10,2)", "行金额，人民币元", nullable=False, unit="元"),
                    _col("payable_amount_yuan", "DECIMAL(10,2)", "订单应付金额，人民币元", nullable=False, unit="元"),
                    _col("source_channel", "TEXT", "外卖渠道"),
                    _col("status", "TEXT", "订单状态"),
                    _col("placed_at", "TEXT", "下单时间", nullable=False),
                    _col("delivery_fee_yuan", "DECIMAL(10,2)", "配送费，目标模式无对应列", unit="元"),
                    _col("rider_note", "TEXT", "骑手备注"),
                    _col("promo_code", "TEXT", "渠道优惠码"),
                ],
            }
        ],
    }

    v3 = {
        "schema_version": "v3_redesign",
        "label": "本次改造",
        "seed": SEED,
        "notes": "订单头与菜品明细拆表；新增厨房出餐批次。此描述仍含若干无落点扩展列。",
        "tables": [
            {
                "name": "order_header",
                "layout": "header",
                "description": "改造后的订单头",
                "columns": [
                    _col("order_key", "TEXT", "订单主键", nullable=False),
                    _col("external_no", "TEXT", "外部订单号"),
                    _col("channel_code", "TEXT", "渠道编码"),
                    _col("table_label", "TEXT", "桌台标签"),
                    _col("state", "TEXT", "订单状态"),
                    _col("ordered_at", "TEXT", "下单时间", nullable=False),
                    _col("grand_total_cents", "BIGINT", "订单总额，人民币分", nullable=False, unit="分"),
                    _col("settlement_note", "TEXT", "结算备注，目标模式无对应列"),
                ],
            },
            {
                "name": "order_lines",
                "layout": "detail",
                "description": "改造后的菜品明细",
                "columns": [
                    _col("line_key", "TEXT", "明细主键", nullable=False),
                    _col("order_key", "TEXT", "所属订单", nullable=False),
                    _col("seq_no", "INTEGER", "明细序号", nullable=False),
                    _col("sku_code", "TEXT", "菜品编码", nullable=False),
                    _col("sku_name", "TEXT", "菜品名称", nullable=False),
                    _col("qty", "INTEGER", "数量", nullable=False),
                    _col("unit_price_cents", "BIGINT", "单价，人民币分", nullable=False, unit="分"),
                    _col("line_total_cents", "BIGINT", "行金额，人民币分", nullable=False, unit="分"),
                    _col("kitchen_batch", "TEXT", "厨房出餐批次", nullable=False),
                    _col("kitchen_station", "TEXT", "厨房工位，目标模式无对应列"),
                ],
            },
        ],
    }
    return {doc["schema_version"]: doc for doc in (v1, v2, v3)}


ALIASES: dict[str, set[str]] = {
    "order_id": {"orderid", "orderkey"},
    "order_no": {"orderno", "ordersn", "externalno"},
    "item_id": {"itemid", "linekey", "lineid"},
    "item_order_id": {"orderid", "orderkey"},
    "line_no": {"lineno", "seqno"},
    "dish_code": {"dishid", "dishcode", "skucode"},
    "dish_name": {"dishname", "skuname"},
    "quantity": {"qty", "quantity"},
    "unit_price": {"unitpricecents", "unitpriceyuan", "unitprice"},
    "line_amount": {"linetotalcents", "amountyuan", "lineamount", "linetotal"},
    "order_total": {"ordertotalcents", "payableamountyuan", "grandtotalcents", "ordertotal"},
    "channel": {"diningtype", "sourcechannel", "channelcode", "channel"},
    "table_no": {"tablecode", "tablelabel", "tableno"},
    "status": {"status", "state"},
    "created_at": {"ordertime", "placedat", "orderedat", "createdat"},
    "note": {"ordernote"},
    "kitchen_batch": {"kitchenbatch"},
}


NO_TARGET_REASONS = {
    ("v1_opening", "orders", "table_note"): (
        "NO_TARGET_LANDING",
        "旧版桌台备注在目标模式中被订单备注取代，且语义不等价；旁置于源快照与处置清单。",
    ),
    ("v2_delivery", "orders_flat", "delivery_fee_yuan"): (
        "NO_TARGET_LANDING",
        "配送费无目标列；目标订单总额按菜品行重建，配送费保留在源表并单列旁置。",
    ),
    ("v2_delivery", "orders_flat", "rider_note"): (
        "NO_TARGET_LANDING",
        "骑手备注只对配送履约可见，与订单备注语义/权限不同；不并入 note，保留源值并旁置。",
    ),
    ("v2_delivery", "orders_flat", "promo_code"): (
        "NO_TARGET_LANDING",
        "优惠码无目标列；保留源值并旁置，禁止静默拼接到备注。",
    ),
    ("v3_redesign", "order_header", "settlement_note"): (
        "NO_TARGET_LANDING",
        "结算备注属于结算域，目标订单头未定义该列；保留在设计描述并旁置。",
    ),
    ("v3_redesign", "order_lines", "kitchen_station"): (
        "NO_TARGET_LANDING",
        "厨房工位未被本次目标模式纳入，出餐批次不能替代工位；旁置。",
    ),
}


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", name.lower())


def _source_unit(column: dict[str, Any]) -> str | None:
    explicit = column.get("unit")
    if explicit:
        return explicit
    text = " ".join(
        str(column.get(key) or "") for key in ("name", "type", "description")
    ).lower()
    if "cents" in text or "分" in text:
        return "分"
    if "yuan" in text or "元" in text:
        return "元"
    return None


def _match_semantic(column_name: str) -> str | None:
    normalized = normalize_name(column_name)
    for semantic, aliases in ALIASES.items():
        if normalized in aliases:
            return semantic
    return None


def _conversion(target_field: dict[str, Any], column: dict[str, Any], source_unit: str | None) -> tuple[str, str | None]:
    target_unit = target_field.get("unit")
    if target_unit == "分" and source_unit == "元":
        return "YUAN_TO_CENTS_SCALE_100_ROUND_HALF_UP", "单位冲突：源为元、目标为分，自动乘 100 并四舍五入。"
    if target_unit == "分" and source_unit == "分":
        return "IDENTITY_CENTS", None
    if target_unit is None and source_unit is not None:
        return "DISCARD_SOURCE_UNIT", "目标字段无单位；源单位仅用于迁移判定。"
    return "IDENTITY", None


def build_schema_mapping(schema_docs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse source columns and normalize them to the target semantics."""
    docs = schema_docs or build_schema_documents()
    flattened: list[dict[str, Any]] = []
    for version in SCHEMA_VERSION_ORDER:
        doc = docs[version]
        for table in doc["tables"]:
            for column in table["columns"]:
                flattened.append(
                    {
                        "version": version,
                        "table": table["name"],
                        "layout": table["layout"],
                        "column": column["name"],
                        "column_obj": column,
                        "semantic": _match_semantic(column["name"]),
                        "unit": _source_unit(column),
                    }
                )

    mappings: list[dict[str, Any]] = []
    for table_name, table_spec in TARGET_TABLES.items():
        for field in table_spec["fields"]:
            sources: list[dict[str, Any]] = []
            semantic = field["semantic"]
            for source in flattened:
                if source["semantic"] != semantic:
                    continue
                conversion, note = _conversion(field, source["column_obj"], source["unit"])
                sources.append(
                    {
                        "version": source["version"],
                        "table": source["table"],
                        "column": source["column"],
                        "conversion": conversion,
                        "note": note,
                    }
                )

            derived: list[dict[str, Any]] = []
            if field["name"] == "item_id":
                derived.append(
                    {
                        "versions": ["v1_opening", "v2_delivery"],
                        "rule": "v1/v2 无明细主键；按 order_id + line_no 生成 ITM-*，POS 事件行按事件序号生成 POS-*。",
                        "reason": "MISSING_SOURCE",
                    }
                )
            if field["name"] == "line_no":
                derived.append(
                    {
                        "versions": ["v1_opening"],
                        "rule": "v1 无行号；按订单内源 row_id 顺序生成 1..n。",
                        "reason": "MISSING_SOURCE",
                    }
                )
            if field["name"] == "kitchen_batch":
                derived.append(
                    {
                        "versions": ["v1_opening", "v2_delivery"],
                        "rule": "旧版无出餐批次；写入默认值 KITCHEN-PENDING，后续由厨房应用直接更新。",
                        "reason": "DEFAULT_FILL",
                    }
                )
            if field["name"] in {"order_no", "table_no", "status", "note"}:
                missing = [
                    version
                    for version in SCHEMA_VERSION_ORDER
                    if not any(item["version"] == version for item in sources)
                ]
                if missing:
                    derived.append(
                        {
                            "versions": missing,
                            "rule": "该版本没有等价列，目标值保留 NULL，不臆造默认值。",
                            "reason": "MISSING_SOURCE",
                        }
                    )

            mappings.append(
                {
                    "target_table": table_name,
                    "target_field": field["name"],
                    "target_type": field["type"],
                    "target_unit": field.get("unit"),
                    "nullable": field["nullable"],
                    "sources": sources,
                    "derived": derived,
                }
            )

    unmigratable: list[dict[str, Any]] = []
    for source in flattened:
        key = (source["version"], source["table"], source["column"])
        reason = NO_TARGET_REASONS.get(key)
        if reason:
            unmigratable.append(
                {
                    "version": source["version"],
                    "table": source["table"],
                    "column": source["column"],
                    "reason_code": reason[0],
                    "reason": reason[1],
                    "disposition": "SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT",
                }
            )
            continue
        if source["semantic"] is None:
            unmigratable.append(
                {
                    "version": source["version"],
                    "table": source["table"],
                    "column": source["column"],
                    "reason_code": "NO_TARGET_SEMANTIC",
                    "reason": "未识别出可落地的目标语义。",
                    "disposition": "SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT",
                }
            )
            continue
        target_field = next(
            (
                field
                for table_spec in TARGET_TABLES.values()
                for field in table_spec["fields"]
                if field["semantic"] == source["semantic"]
            ),
            None,
        )
        if target_field is not None:
            conversion, note = _conversion(target_field, source["column_obj"], source["unit"])
            if conversion.startswith("YUAN_TO_CENTS"):
                unmigratable.append(
                    {
                        "version": source["version"],
                        "table": source["table"],
                        "column": source["column"],
                        "reason_code": "UNIT_CONVERSION_REQUIRED",
                        "reason": note,
                        "disposition": "AUTO_CONVERT_YUAN_TO_CENTS",
                    }
                )

    return {
        "seed": SEED,
        "source_versions": SCHEMA_VERSION_ORDER,
        "target_tables": deepcopy(TARGET_TABLES),
        "field_mappings": mappings,
        "unmigratable_columns": unmigratable,
        "relationship_mapping": [
            {
                "source": "v1_opening.orders / v2_delivery.orders_flat",
                "from": "一行同时包含订单头与菜品字段",
                "to": "orders 1 : N order_items",
                "key": "order_id",
                "rule": "按 order_id 去重订单头；源物理行逐行转换为明细，不丢行。",
            },
            {
                "source": "v3_redesign.order_header / order_lines",
                "from": "已拆分的描述",
                "to": "orders / order_items",
                "key": "order_key -> order_id",
                "rule": "字段语义映射，明细通过 order_id 保持归属。",
            },
        ],
    }


def mapping_markdown(mapping: dict[str, Any]) -> str:
    lines = [
        "# Schema 归一与关系映射",
        "",
        "三份描述按字段语义、类型和金额单位归一；金额目标单位统一为人民币分。",
        "",
        "## 目标字段来源",
        "",
        "| 目标表 | 目标字段 | 来源版本/列 | 换算 | 缺失或派生规则 |",
        "|---|---|---|---|---|",
    ]
    for item in mapping["field_mappings"]:
        sources = "<br>".join(
            f"{source['version']}.{source['table']}.{source['column']} ({source['conversion']})"
            for source in item["sources"]
        ) or "无直接来源列"
        derived = "<br>".join(
            f"{'/'.join(entry['versions'])}: {entry['rule']}" for entry in item["derived"]
        ) or "-"
        lines.append(
            f"| {item['target_table']} | {item['target_field']} | {sources} | "
            f"{item['target_unit'] or '-'} | {derived} |"
        )

    lines.extend(
        [
            "",
            "## 关系拆分",
            "",
            "| 来源 | 原关系 | 目标关系 | 键 | 规则 |",
            "|---|---|---|---|---|",
        ]
    )
    for item in mapping["relationship_mapping"]:
        lines.append(
            f"| {item['source']} | {item['from']} | {item['to']} | {item['key']} | {item['rule']} |"
        )

    lines.extend(
        [
            "",
            "## 无法直接迁移的列",
            "",
            "| 版本 | 表 | 列 | 原因码 | 处置 | 原因 |",
            "|---|---|---|---|---|---|",
        ]
    )
    for item in mapping["unmigratable_columns"]:
        lines.append(
            f"| {item['version']} | {item['table']} | {item['column']} | "
            f"{item['reason_code']} | {item['disposition']} | {item['reason']} |"
        )
    lines.append("")
    return "\n".join(lines)


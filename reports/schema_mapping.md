# Schema 归一与关系映射

三份描述按字段语义、类型和金额单位归一；金额目标单位统一为人民币分。

## 目标字段来源

| 目标表 | 目标字段 | 来源版本/列 | 换算 | 缺失或派生规则 |
|---|---|---|---|---|
| orders | order_id | v1_opening.orders.order_id (IDENTITY)<br>v2_delivery.orders_flat.order_id (IDENTITY)<br>v3_redesign.order_header.order_key (IDENTITY)<br>v3_redesign.order_lines.order_key (IDENTITY) | - | - |
| orders | order_no | v2_delivery.orders_flat.order_sn (IDENTITY)<br>v3_redesign.order_header.external_no (IDENTITY) | - | v1_opening: 该版本没有等价列，目标值保留 NULL，不臆造默认值。 |
| orders | channel | v1_opening.orders.dining_type (IDENTITY)<br>v2_delivery.orders_flat.source_channel (IDENTITY)<br>v3_redesign.order_header.channel_code (IDENTITY) | - | - |
| orders | table_no | v1_opening.orders.table_code (IDENTITY)<br>v3_redesign.order_header.table_label (IDENTITY) | - | v2_delivery: 该版本没有等价列，目标值保留 NULL，不臆造默认值。 |
| orders | status | v2_delivery.orders_flat.status (IDENTITY)<br>v3_redesign.order_header.state (IDENTITY) | - | v1_opening: 该版本没有等价列，目标值保留 NULL，不臆造默认值。 |
| orders | created_at | v1_opening.orders.order_time (IDENTITY)<br>v2_delivery.orders_flat.placed_at (IDENTITY)<br>v3_redesign.order_header.ordered_at (IDENTITY) | - | - |
| orders | note | v1_opening.orders.order_note (IDENTITY) | - | v2_delivery/v3_redesign: 该版本没有等价列，目标值保留 NULL，不臆造默认值。 |
| orders | total_amount_cents | v1_opening.orders.order_total_cents (IDENTITY_CENTS)<br>v2_delivery.orders_flat.payable_amount_yuan (YUAN_TO_CENTS_SCALE_100_ROUND_HALF_UP)<br>v3_redesign.order_header.grand_total_cents (IDENTITY_CENTS) | 分 | - |
| order_items | item_id | v3_redesign.order_lines.line_key (IDENTITY) | - | v1_opening/v2_delivery: v1/v2 无明细主键；按 order_id + line_no 生成 ITM-*，POS 事件行按事件序号生成 POS-*。 |
| order_items | order_id | v1_opening.orders.order_id (IDENTITY)<br>v2_delivery.orders_flat.order_id (IDENTITY)<br>v3_redesign.order_header.order_key (IDENTITY)<br>v3_redesign.order_lines.order_key (IDENTITY) | - | - |
| order_items | line_no | v2_delivery.orders_flat.line_no (IDENTITY)<br>v3_redesign.order_lines.seq_no (IDENTITY) | - | v1_opening: v1 无行号；按订单内源 row_id 顺序生成 1..n。 |
| order_items | dish_code | v1_opening.orders.dish_id (IDENTITY)<br>v2_delivery.orders_flat.dish_code (IDENTITY)<br>v3_redesign.order_lines.sku_code (IDENTITY) | - | - |
| order_items | dish_name | v1_opening.orders.dish_name (IDENTITY)<br>v2_delivery.orders_flat.dish_name (IDENTITY)<br>v3_redesign.order_lines.sku_name (IDENTITY) | - | - |
| order_items | quantity | v1_opening.orders.qty (IDENTITY)<br>v2_delivery.orders_flat.quantity (IDENTITY)<br>v3_redesign.order_lines.qty (IDENTITY) | - | - |
| order_items | unit_price_cents | v1_opening.orders.unit_price_cents (IDENTITY_CENTS)<br>v2_delivery.orders_flat.unit_price_yuan (YUAN_TO_CENTS_SCALE_100_ROUND_HALF_UP)<br>v3_redesign.order_lines.unit_price_cents (IDENTITY_CENTS) | 分 | - |
| order_items | line_amount_cents | v1_opening.orders.line_total_cents (IDENTITY_CENTS)<br>v2_delivery.orders_flat.amount_yuan (YUAN_TO_CENTS_SCALE_100_ROUND_HALF_UP)<br>v3_redesign.order_lines.line_total_cents (IDENTITY_CENTS) | 分 | - |
| order_items | kitchen_batch | v3_redesign.order_lines.kitchen_batch (IDENTITY) | - | v1_opening/v2_delivery: 旧版无出餐批次；写入默认值 KITCHEN-PENDING，后续由厨房应用直接更新。 |

## 关系拆分

| 来源 | 原关系 | 目标关系 | 键 | 规则 |
|---|---|---|---|---|
| v1_opening.orders / v2_delivery.orders_flat | 一行同时包含订单头与菜品字段 | orders 1 : N order_items | order_id | 按 order_id 去重订单头；源物理行逐行转换为明细，不丢行。 |
| v3_redesign.order_header / order_lines | 已拆分的描述 | orders / order_items | order_key -> order_id | 字段语义映射，明细通过 order_id 保持归属。 |

## 无法直接迁移的列

| 版本 | 表 | 列 | 原因码 | 处置 | 原因 |
|---|---|---|---|---|---|
| v1_opening | orders | table_note | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 旧版桌台备注在目标模式中被订单备注取代，且语义不等价；旁置于源快照与处置清单。 |
| v2_delivery | orders_flat | unit_price_yuan | UNIT_CONVERSION_REQUIRED | AUTO_CONVERT_YUAN_TO_CENTS | 单位冲突：源为元、目标为分，自动乘 100 并四舍五入。 |
| v2_delivery | orders_flat | amount_yuan | UNIT_CONVERSION_REQUIRED | AUTO_CONVERT_YUAN_TO_CENTS | 单位冲突：源为元、目标为分，自动乘 100 并四舍五入。 |
| v2_delivery | orders_flat | payable_amount_yuan | UNIT_CONVERSION_REQUIRED | AUTO_CONVERT_YUAN_TO_CENTS | 单位冲突：源为元、目标为分，自动乘 100 并四舍五入。 |
| v2_delivery | orders_flat | delivery_fee_yuan | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 配送费无目标列；目标订单总额按菜品行重建，配送费保留在源表并单列旁置。 |
| v2_delivery | orders_flat | rider_note | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 骑手备注只对配送履约可见，与订单备注语义/权限不同；不并入 note，保留源值并旁置。 |
| v2_delivery | orders_flat | promo_code | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 优惠码无目标列；保留源值并旁置，禁止静默拼接到备注。 |
| v3_redesign | order_header | settlement_note | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 结算备注属于结算域，目标订单头未定义该列；保留在设计描述并旁置。 |
| v3_redesign | order_lines | kitchen_station | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 厨房工位未被本次目标模式纳入，出餐批次不能替代工位；旁置。 |

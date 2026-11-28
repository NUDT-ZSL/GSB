# 不可迁移列与冲突行处置

| 范围 | 类型 | 订单/明细 | 冲突类型 | 处置 | 原因 |
|---|---|---|---|---|---|
| v1_opening.orders.table_note | column | - | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 旧版桌台备注在目标模式中被订单备注取代，且语义不等价；旁置于源快照与处置清单。 |
| v2_delivery.orders_flat.unit_price_yuan | column | - | UNIT_CONVERSION_REQUIRED | AUTO_CONVERT_YUAN_TO_CENTS | 单位冲突：源为元、目标为分，自动乘 100 并四舍五入。 |
| v2_delivery.orders_flat.amount_yuan | column | - | UNIT_CONVERSION_REQUIRED | AUTO_CONVERT_YUAN_TO_CENTS | 单位冲突：源为元、目标为分，自动乘 100 并四舍五入。 |
| v2_delivery.orders_flat.payable_amount_yuan | column | - | UNIT_CONVERSION_REQUIRED | AUTO_CONVERT_YUAN_TO_CENTS | 单位冲突：源为元、目标为分，自动乘 100 并四舍五入。 |
| v2_delivery.orders_flat.delivery_fee_yuan | column | - | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 配送费无目标列；目标订单总额按菜品行重建，配送费保留在源表并单列旁置。 |
| v2_delivery.orders_flat.rider_note | column | - | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 骑手备注只对配送履约可见，与订单备注语义/权限不同；不并入 note，保留源值并旁置。 |
| v2_delivery.orders_flat.promo_code | column | - | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 优惠码无目标列；保留源值并旁置，禁止静默拼接到备注。 |
| v3_redesign.order_header.settlement_note | column | - | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 结算备注属于结算域，目标订单头未定义该列；保留在设计描述并旁置。 |
| v3_redesign.order_lines.kitchen_station | column | - | NO_TARGET_LANDING | SIDELINE_IN_SOURCE_AND_DISPOSITION_REPORT | 厨房工位未被本次目标模式纳入，出餐批次不能替代工位；旁置。 |
| ORD-20261129-0003:5 | order | table_no | HEADER_FIELD_CONFLICT | LOWEST_SOURCE_ROW_ID_WINS | 同一订单头字段出现多值；取 source row_id=5 的值，冲突详情旁置。 |
| ORD-20261129-0014:24 | item | line_amount_cents | RECOVERED_LINE_AMOUNT | RECOMPUTE_UNIT_PRICE_TIMES_QUANTITY | 源行金额损坏但单价与数量可用，按单价×数量重建并按分取整。 |
| ORD-20261129-0015:28 | item | - | INVALID_UNIT_PRICE | QUARANTINE | 单价不可解析，整行不得半迁移。 |
| ORD-20261129-0015:27 | order | total_amount_cents | ORDER_TOTAL_REDUCED_BY_QUARANTINE | REBUILD_FROM_VALID_ITEMS | 订单含旁置明细，订单总额按已迁移有效明细重建，避免把旁置行算入目标金额。 |
| -:34 | item | - | ORPHAN_DETAIL | QUARANTINE | 缺少订单归属，不允许写入非空 order_items.order_id。 |
| event#5 | event | delivery_fee_yuan | UNMIGRATABLE_COLUMN_TOUCHED | SIDELINED | 旧版写入携带无目标落点的列；迁移可迁移字段，原值显式旁置。 |
| event#5 | event | promo_code | UNMIGRATABLE_COLUMN_TOUCHED | SIDELINED | 旧版写入携带无目标落点的列；迁移可迁移字段，原值显式旁置。 |
| event#7 | event | - | MISSING_ORDER_OWNERSHIP | REJECTED | 写入没有 order_id，无法确定订单头/明细归属；整条拒绝并进入 rejected_writes。 |

半迁移源行：0。目标模式仅在订单头与至少一条有效明细同时形成时写入；坏行整行进入 quarantine_items。

# 导入检查日记（场景 main，种子 20261207）

共 48 条记录（哈希链可校验，重跑同种子逐字段一致）。

## #1 `batch_begin`（批次 `B1-conflict-sample`）

- 说明：主样本：延迟校验与族级部分提交
- 条目哈希：`c99a54edfaea9b5b25d80ba8…`

## #2 `statement`（批次 `B1-conflict-sample`，语句序号 `1`，事件 `EV-MAIN-001`，类型 `catalog_version_upsert`）

- 说明：图册版本 CV-2024-A
- 处理状态：**applied**
- 执行语句：
  - `INSERT INTO "catalog_versions" ("version_id", "edition", "released_on", "change_note") VALUES (?, ?, ?, ?) ON CONFLICT ("version_id") DO UPDATE SET "edition"=excluded."edition", "released_on"=excluded."released_on", "change_note"=excluded."change_note"` 参数=['CV-2024-A', '2024 基础图册', '2024-03-01', '初始发布版本']
- 条目哈希：`df921cb0123f61ebfb6b2b86…`

## #3 `statement`（批次 `B1-conflict-sample`，语句序号 `2`，事件 `EV-MAIN-002`，类型 `catalog_version_upsert`）

- 说明：图册版本 CV-2025-B
- 处理状态：**applied**
- 执行语句：
  - `INSERT INTO "catalog_versions" ("version_id", "edition", "released_on", "change_note") VALUES (?, ?, ?, ?) ON CONFLICT ("version_id") DO UPDATE SET "edition"=excluded."edition", "released_on"=excluded."released_on", "change_note"=excluded."change_note"` 参数=['CV-2025-B', '2025 年度图册', '2025-03-15', '新增发动机与制动族条目']
- 条目哈希：`01042068ebb25e3ed15955d8…`

## #4 `statement`（批次 `B1-conflict-sample`，语句序号 `3`，事件 `EV-MAIN-003`，类型 `catalog_version_upsert`）

- 说明：图册版本 CV-2026-C
- 处理状态：**applied**
- 执行语句：
  - `INSERT INTO "catalog_versions" ("version_id", "edition", "released_on", "change_note") VALUES (?, ?, ?, ?) ON CONFLICT ("version_id") DO UPDATE SET "edition"=excluded."edition", "released_on"=excluded."released_on", "change_note"=excluded."change_note"` 参数=['CV-2026-C', '2026 春季图册', '2026-03-20', '新增电动族与适配链复核条目']
- 条目哈希：`4f3998658d49c2bb76a227ea…`

## #5 `statement`（批次 `B1-conflict-sample`，语句序号 `4`，事件 `EV-MAIN-004`，类型 `catalog_version_upsert`）

- 说明：图册版本 CV-2025-B
- 处理状态：**applied**
- 执行语句：
  - `INSERT INTO "catalog_versions" ("version_id", "edition", "released_on", "change_note") VALUES (?, ?, ?, ?) ON CONFLICT ("version_id") DO UPDATE SET "edition"=excluded."edition", "released_on"=excluded."released_on", "change_note"=excluded."change_note"` 参数=['CV-2025-B', '2025 年度图册（修订版）', '2025-03-15', '修订：校准制动片适配年份区间']
- 条目哈希：`614a9fd8b962a17e3112a0f0…`

## #6 `statement`（批次 `B1-conflict-sample`，语句序号 `5`，事件 `EV-MAIN-005`，类型 `register_part`）

- 说明：新部件登记 P-ENG-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：primary_fitment_id='FT-ENG-01'
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-ENG-01', 'F-ENGINE', 'ENG-C01', '正时链条张紧器', 'CV-2025-B', 'FT-ENG-01', 'active']
- 条目哈希：`be9a4337bf9e9fa268e4104d…`

## #7 `statement`（批次 `B1-conflict-sample`，语句序号 `6`，事件 `EV-MAIN-006`，类型 `add_fitment`）

- 说明：适配关系登记 FT-ENG-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-ENG-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-ENG-01'; vehicle_model='岚图-Free 纯电'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ENG-01', 'F-ENGINE', 'P-ENG-01', '岚图-Free 纯电', '2018-2021', 'OE', None, 'CV-2025-B']
- 条目哈希：`c96de17787ad9600f996b112…`

## #8 `statement`（批次 `B1-conflict-sample`，语句序号 `7`，事件 `EV-MAIN-007`，类型 `register_part`）

- 说明：新部件登记 P-ENG-02
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-ENG-02', 'F-ENGINE', 'ENG-C02', '涡轮增压器密封圈', 'CV-2026-C', None, 'active']
- 条目哈希：`23cc2f8eb6118f3657da9921…`

## #9 `statement`（批次 `B1-conflict-sample`，语句序号 `8`，事件 `EV-MAIN-008`，类型 `add_fitment`）

- 说明：适配关系登记 FT-ENG-02
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-ENG-02'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-ENG-02'; vehicle_model='岚图-Free 纯电'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ENG-02', 'F-ENGINE', 'P-ENG-02', '岚图-Free 纯电', '2023-2027', 'REPLACEMENT', None, 'CV-2026-C']
- 条目哈希：`43c4157b0594f8e22de27805…`

## #10 `statement`（批次 `B1-conflict-sample`，语句序号 `9`，事件 `EV-MAIN-009`，类型 `add_fitment`）

- 说明：线性替代链 FT-ENG-03 -> FT-ENG-02（不成环）
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-ENG-02'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：related_fitment_id='FT-ENG-02'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-ENG-02'; vehicle_model='问界-M7 增程'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ENG-03', 'F-ENGINE', 'P-ENG-02', '问界-M7 增程', '2020-2022', 'SUBSTITUTE', 'FT-ENG-02', 'CV-2026-C']
- 条目哈希：`b2f8e0adc34b02516d72271e…`

## #11 `statement`（批次 `B1-conflict-sample`，语句序号 `10`，事件 `EV-MAIN-010`，类型 `register_part`）

- 说明：新部件登记 P-BRK-01
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-BRK-01', 'F-BRAKE', 'BRK-C01', '前制动片组件', 'CV-2025-B', None, 'active']
- 条目哈希：`c521373121900e8e75e92759…`

## #12 `statement`（批次 `B1-conflict-sample`，语句序号 `11`，事件 `EV-MAIN-011`，类型 `add_fitment`）

- 说明：适配关系登记 FT-BRK-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BRK-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BRK-01'; vehicle_model='东风-A9 2.0T'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-BRK-01', 'F-BRAKE', 'P-BRK-01', '东风-A9 2.0T', '2018-2022', 'OE', None, 'CV-2025-B']
- 条目哈希：`ce0be2f5d714287afb8ee30b…`

## #13 `statement`（批次 `B1-conflict-sample`，语句序号 `12`，事件 `EV-MAIN-012`，类型 `register_part`）

- 说明：新部件登记 P-BRK-02
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-BRK-02', 'F-BRAKE', 'BRK-C02', '制动卡钳活塞', 'CV-2026-C', None, 'active']
- 条目哈希：`6139d91103350f5ae3f4c7e1…`

## #14 `statement`（批次 `B1-conflict-sample`，语句序号 `13`，事件 `EV-MAIN-013`，类型 `add_fitment`）

- 说明：适配关系登记 FT-BRK-02
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BRK-02'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BRK-02'; vehicle_model='岚图-梦想家'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-BRK-02', 'F-BRAKE', 'P-BRK-02', '岚图-梦想家', '2019-2022', 'REPLACEMENT', None, 'CV-2026-C']
- 条目哈希：`a6271ddf91181875de3458dc…`

## #15 `statement`（批次 `B1-conflict-sample`，语句序号 `14`，事件 `EV-MAIN-014`，类型 `add_fitment`）

- 说明：该适配关系随后在同一流中被删除
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BRK-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BRK-01'; vehicle_model='演示车型-待删除'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-DEL-DEMO', 'F-BRAKE', 'P-BRK-01', '演示车型-待删除', '2020-2022', 'OE', None, 'CV-2025-B']
- 条目哈希：`70005ac9bdf5dc7021a5bf0d…`

## #16 `statement`（批次 `B1-conflict-sample`，语句序号 `15`，事件 `EV-MAIN-015`，类型 `delete_fitment`）

- 说明：适配关系删除 FT-DEL-DEMO
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：parts.primary_fitment_id='FT-DEL-DEMO'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：fitments.related_fitment_id='FT-DEL-DEMO'
- 执行语句：
  - `DELETE FROM "fitments" WHERE "fitment_id"=?` 参数=['FT-DEL-DEMO']
- 条目哈希：`a8630340c0e75fe83898eb13…`

## #17 `statement`（批次 `B1-conflict-sample`，语句序号 `16`，事件 `EV-MAIN-016`，类型 `register_part`）

- 说明：新部件登记 P-STR-01
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-STR-01', 'F-STEER', 'STR-C01', '转向助力泵', 'CV-2025-B', None, 'active']
- 条目哈希：`64d30406435165f72eb5309d…`

## #18 `statement`（批次 `B1-conflict-sample`，语句序号 `17`，事件 `EV-MAIN-017`，类型 `add_fitment`）

- 说明：适配关系登记 FT-STR-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-STR-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-STR-01'; vehicle_model='东风-A9 2.0T'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-STR-01', 'F-STEER', 'P-STR-01', '东风-A9 2.0T', '2023-2026', 'OE', None, 'CV-2025-B']
- 条目哈希：`e79c383255dd4c440f60bb8c…`

## #19 `statement`（批次 `B1-conflict-sample`，语句序号 `18`，事件 `EV-MAIN-018`，类型 `register_part`）

- 说明：新部件登记 P-STR-02
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-STR-02', 'F-STEER', 'STR-C02', '方向机拉杆球头', 'CV-2026-C', None, 'active']
- 条目哈希：`692a736af0d993cb663b7109…`

## #20 `statement`（批次 `B1-conflict-sample`，语句序号 `19`，事件 `EV-MAIN-019`，类型 `add_fitment`）

- 说明：适配关系登记 FT-STR-02
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-STR-02'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-STR-02'; vehicle_model='极氪-001'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-STR-02', 'F-STEER', 'P-STR-02', '极氪-001', '2021-2024', 'REPLACEMENT', None, 'CV-2026-C']
- 条目哈希：`639c8dbef2017e4f4e74f8ae…`

## #21 `statement`（批次 `B1-conflict-sample`，语句序号 `20`，事件 `EV-MAIN-020`，类型 `register_part`）

- 说明：新部件登记 P-ELE-01
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-ELE-01', 'F-ELECTRIC', 'ELE-C01', '高压线束总成', 'CV-2026-C', None, 'active']
- 条目哈希：`f1dcbdbac57b99a8b7ab0fe3…`

## #22 `statement`（批次 `B1-conflict-sample`，语句序号 `21`，事件 `EV-MAIN-021`，类型 `add_fitment`）

- 说明：适配关系登记 FT-ELE-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-ELE-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-ELE-01'; vehicle_model='岚图-Free 纯电'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ELE-01', 'F-ELECTRIC', 'P-ELE-01', '岚图-Free 纯电', '2019-2022', 'OE', None, 'CV-2026-C']
- 条目哈希：`546e5ee88f2b1fc63bf5d4b2…`

## #23 `statement`（批次 `B1-conflict-sample`，语句序号 `22`，事件 `EV-MAIN-022`，类型 `register_part`）

- 说明：新部件登记 P-ELE-02
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-ELE-02', 'F-ELECTRIC', 'ELE-C02', '驱动电机逆变器', 'CV-2026-C', None, 'active']
- 条目哈希：`30d1e9af25478838b75d4158…`

## #24 `statement`（批次 `B1-conflict-sample`，语句序号 `23`，事件 `EV-MAIN-023`，类型 `add_fitment`）

- 说明：适配关系登记 FT-ELE-02
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-ELE-02'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-ELE-02'; vehicle_model='极氪-001'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ELE-02', 'F-ELECTRIC', 'P-ELE-02', '极氪-001', '2022-2027', 'OE', None, 'CV-2026-C']
- 条目哈希：`5364827f23bee1d38ebe6aa2…`

## #25 `statement`（批次 `B1-conflict-sample`，语句序号 `24`，事件 `EV-MAIN-024`，类型 `register_part`）

- 说明：与 P-ENG-01 的 (F-ENGINE, ENG-C01) 撞唯一约束 uq_parts_family_catalog
- 处理状态：**aborted_event**
- 立即检查结论：
  - 违规：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 与已有记录 ['P-ENG-01'] 冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 报错/中止原因：uq_parts_family_catalog parts.(family_id+catalog_code) 违规
- 条目哈希：`e9bf4410ba73e2c8fcd9de9c…`

## #26 `statement`（批次 `B1-conflict-sample`，语句序号 `25`，事件 `EV-MAIN-025`，类型 `register_part`）

- 说明：catalog_version_id=CV-GHOST-999 在 catalog_versions 中不存在
- 处理状态：**aborted_event**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 违规：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键 'CV-GHOST-999' 不存在
- 报错/中止原因：fk_parts_catalog_version parts.catalog_version_id -> catalog_versions.version_id 违规
- 条目哈希：`132ec5b37e6fd29a5f80ee5d…`

## #27 `statement`（批次 `B1-conflict-sample`，语句序号 `26`，事件 `EV-MAIN-026`，类型 `register_part`）

- 说明：反查字段指向循环链节点 FT-CYC-A
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：primary_fitment_id='FT-CYC-A'
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-BAD-01', 'F-BAD', 'BAD-C01', '循环链主部件甲', 'CV-2026-C', 'FT-CYC-A', 'active']
- 条目哈希：`2e7cfe1a75436c39ce14c90d…`

## #28 `statement`（批次 `B1-conflict-sample`，语句序号 `27`，事件 `EV-MAIN-027`，类型 `register_part`）

- 说明：反查字段指向循环链节点 FT-CYC-B
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：primary_fitment_id='FT-CYC-B'
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-BAD-02', 'F-BAD', 'BAD-C02', '循环链主部件乙', 'CV-2026-C', 'FT-CYC-B', 'active']
- 条目哈希：`7ea373a73059396e3c552d0e…`

## #29 `statement`（批次 `B1-conflict-sample`，语句序号 `28`，事件 `EV-MAIN-028`，类型 `add_fitment`）

- 说明：循环链边 A -> B
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BAD-01'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：related_fitment_id='FT-CYC-B'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BAD-01'; vehicle_model='循环车型-A'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-CYC-A', 'F-BAD', 'P-BAD-01', '循环车型-A', '2026-2030', 'OE', 'FT-CYC-B', 'CV-2026-C']
- 条目哈希：`231c3b52f6d8fca6a513d43d…`

## #30 `statement`（批次 `B1-conflict-sample`，语句序号 `29`，事件 `EV-MAIN-029`，类型 `add_fitment`）

- 说明：循环链边 B -> C
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BAD-02'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：related_fitment_id='FT-CYC-C'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BAD-02'; vehicle_model='循环车型-B'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-CYC-B', 'F-BAD', 'P-BAD-02', '循环车型-B', '2026-2030', 'OE', 'FT-CYC-C', 'CV-2026-C']
- 条目哈希：`78a1693905df4b989637fba8…`

## #31 `statement`（批次 `B1-conflict-sample`，语句序号 `30`，事件 `EV-MAIN-030`，类型 `add_fitment`）

- 说明：循环链闭合边 C -> A，构成双向引用循环适配链
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BAD-01'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：related_fitment_id='FT-CYC-A'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BAD-01'; vehicle_model='循环车型-C'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-CYC-C', 'F-BAD', 'P-BAD-01', '循环车型-C', '2026-2030', 'SUBSTITUTE', 'FT-CYC-A', 'CV-2026-C']
- 条目哈希：`88d9f5e100364b0cddc4439e…`

## #32 `statement`（批次 `B1-conflict-sample`，语句序号 `31`，事件 `EV-MAIN-031`，类型 `add_fitment`）

- 说明：唯一键 (P-BAD-01, 重复适配车型-DUP) 第一次出现
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BAD-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BAD-01'; vehicle_model='重复适配车型-DUP'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-DUP-1', 'F-BAD', 'P-BAD-01', '重复适配车型-DUP', '2026-2030', 'OE', None, 'CV-2026-C']
- 条目哈希：`d999a87fc2bcc0e7a683b24d…`

## #33 `statement`（批次 `B1-conflict-sample`，语句序号 `32`，事件 `EV-MAIN-032`，类型 `add_fitment`）

- 说明：同一唯一键第二次出现，提交前唯一冲突应记录两条发生序号
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BAD-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BAD-01'; vehicle_model='重复适配车型-DUP'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-DUP-2', 'F-BAD', 'P-BAD-01', '重复适配车型-DUP', '2026-2030', 'REPLACEMENT', None, 'CV-2026-C']
- 条目哈希：`6ec2a73cdcae18ea69f781b0…`

## #34 `statement`（批次 `B1-conflict-sample`，语句序号 `33`，事件 `EV-MAIN-033`，类型 `add_fitment`）

- 说明：part_id=P-GHOST-404 从未登记，构成指向不存在部件的孤儿适配记录
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-GHOST-404'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-GHOST-404'; vehicle_model='孤儿车型-GHOST'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ORPHAN', 'F-BAD', 'P-GHOST-404', '孤儿车型-GHOST', '2026-2030', 'OE', None, 'CV-2026-C']
- 条目哈希：`0d1a6151b5d47873204a251a…`

## #35 `deferred_validation`（批次 `B1-conflict-sample`）

- 统一校验结论：孤儿 1，循环组 2（硬冲突 1），唯一冲突 1，立即拒绝事件 2。
- 条目哈希：`b5ce84724e93e38d2066a2a6…`

## #36 `adjudication`（批次 `B1-conflict-sample`）

- 裁决：**PARTIAL_COMMIT**
  - 依据 `conflicts_isolated_to_single_family`：全部冲突仅出现在可隔离部件族 F-BAD 内，且该族与其他族无部件/适配跨族引用；回滚该族全部暂存行，提交其余族与图册版本数据。
- 回滚部件族：`F-BAD`
- 受影响记录：`fitments:FT-CYC-A`, `fitments:FT-CYC-B`, `fitments:FT-CYC-C`, `fitments:FT-DUP-1`, `fitments:FT-DUP-2`, `fitments:FT-ORPHAN`, `parts:P-BAD-01`, `parts:P-BAD-02`
- 条目哈希：`a216bd9aea9a9ccc53adc473…`

## #37 `family_rollback_executed`（批次 `B1-conflict-sample`）

- 说明：在事务内删除被隔离部件族的暂存行
- 执行语句：
  - `DELETE FROM "fitments" WHERE "family_id"=?` 参数=['F-BAD']
  - `DELETE FROM "parts" WHERE "family_id"=?` 参数=['F-BAD']
- 条目哈希：`ddff223a075766288ab11d8c…`

## #38 `commit`（批次 `B1-conflict-sample`）

- 说明：部分提交完成，回滚族 ['F-BAD']
- 提交版本号：`v1`，快照哈希 `314509372772ce12…`
- 条目哈希：`b6ecd2b8cd0fcacda3879f9a…`

## #39 `batch_begin`（批次 `B2-history-followup`）

- 说明：后续干净增量事务：版本 2 历史回看
- 条目哈希：`77968c6d3d1a0335c73822a7…`

## #40 `statement`（批次 `B2-history-followup`，语句序号 `1`，事件 `EV-FU-001`，类型 `catalog_version_upsert`）

- 说明：图册版本 CV-2027-D
- 处理状态：**applied**
- 执行语句：
  - `INSERT INTO "catalog_versions" ("version_id", "edition", "released_on", "change_note") VALUES (?, ?, ?, ?) ON CONFLICT ("version_id") DO UPDATE SET "edition"=excluded."edition", "released_on"=excluded."released_on", "change_note"=excluded."change_note"` 参数=['CV-2027-D', '2027 预测图册', '2027-03-01', '新增预测车型适配']
- 条目哈希：`1f4d36faabd8cc9b5210b9a6…`

## #41 `statement`（批次 `B2-history-followup`，语句序号 `2`，事件 `EV-FU-002`，类型 `register_part`）

- 说明：新部件登记 P-ENG-03
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：primary_fitment_id='FT-ENG-04'
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-ENG-03', 'F-ENGINE', 'ENG-C03', '可变气门正时执行器', 'CV-2027-D', 'FT-ENG-04', 'active']
- 条目哈希：`9c5858c71a67fa522bf788b5…`

## #42 `statement`（批次 `B2-history-followup`，语句序号 `3`，事件 `EV-FU-003`，类型 `add_fitment`）

- 说明：适配关系登记 FT-ENG-04
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-ENG-03'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-ENG-03'; vehicle_model='岚图-梦想家'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-ENG-04', 'F-ENGINE', 'P-ENG-03', '岚图-梦想家', '2025-2027', 'OE', None, 'CV-2027-D']
- 条目哈希：`edc07afea5355aadeac26248…`

## #43 `statement`（批次 `B2-history-followup`，语句序号 `4`，事件 `EV-FU-004`，类型 `register_part`）

- 说明：新部件登记 P-BRK-03
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-BRK-03', 'F-BRAKE', 'BRK-C03', '电子驻车执行器', 'CV-2027-D', None, 'active']
- 条目哈希：`8417763c40249cd9b65ab233…`

## #44 `statement`（批次 `B2-history-followup`，语句序号 `5`，事件 `EV-FU-005`，类型 `add_fitment`）

- 说明：适配关系登记 FT-BRK-03
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-BRK-03'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-BRK-03'; vehicle_model='岚图-梦想家'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-BRK-03', 'F-BRAKE', 'P-BRK-03', '岚图-梦想家', '2024-2027', 'REPLACEMENT', None, 'CV-2027-D']
- 条目哈希：`747c4e363afc916601d3882a…`

## #45 `statement`（批次 `B2-history-followup`，语句序号 `6`，事件 `EV-FU-006`，类型 `add_fitment`）

- 说明：为已提交部件 P-STR-01 增补适配
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-STR-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-STR-01'; vehicle_model='岚图-Free 纯电'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-STR-03', 'F-STEER', 'P-STR-01', '岚图-Free 纯电', '2026-2027', 'OE', None, 'CV-2027-D']
- 条目哈希：`6019c1762bb78464050badcc…`

## #46 `deferred_validation`（批次 `B2-history-followup`）

- 统一校验结论：孤儿 0，循环组 2（硬冲突 0），唯一冲突 0，立即拒绝事件 0。
- 条目哈希：`8824573084fcf8b0592ef48f…`

## #47 `adjudication`（批次 `B2-history-followup`）

- 裁决：**COMMIT_ALL**
  - 依据 `no_hard_conflict`：提交前统一校验未发现孤儿悬空外键、硬循环引用组或唯一冲突，整批提交并递增版本号。
- 条目哈希：`fa1c735b72ac0608dc769f3f…`

## #48 `commit`（批次 `B2-history-followup`）

- 说明：全部校验通过，事务提交
- 提交版本号：`v2`，快照哈希 `6fa122638ccde4da…`
- 条目哈希：`e249e23080a121d6f212fc9b…`

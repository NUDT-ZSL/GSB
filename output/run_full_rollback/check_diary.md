# 导入检查日记（场景 cross-rollback，种子 20261207）

共 14 条记录（哈希链可校验，重跑同种子逐字段一致）。

## #1 `batch_begin`（批次 `B1-cross-family-rollback`）

- 说明：跨族冲突：整体回滚且不消耗版本号
- 条目哈希：`b2855e17b099472fe4edec07…`

## #2 `statement`（批次 `B1-cross-family-rollback`，语句序号 `1`，事件 `EV-X-001`，类型 `catalog_version_upsert`）

- 说明：图册版本 CV-X-1
- 处理状态：**applied**
- 执行语句：
  - `INSERT INTO "catalog_versions" ("version_id", "edition", "released_on", "change_note") VALUES (?, ?, ?, ?) ON CONFLICT ("version_id") DO UPDATE SET "edition"=excluded."edition", "released_on"=excluded."released_on", "change_note"=excluded."change_note"` 参数=['CV-X-1', '跨族样本图册', '2026-01-10', '跨族裁决场景']
- 条目哈希：`915f2ea0860c2f7bfcba9406…`

## #3 `statement`（批次 `B1-cross-family-rollback`，语句序号 `2`，事件 `EV-X-002`，类型 `register_part`）

- 说明：新部件登记 P-CRA-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：primary_fitment_id='FT-CR-A'
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-CRA-01', 'F-CROSS-A', 'CRA-C01', '跨族循环部件甲', 'CV-X-1', 'FT-CR-A', 'active']
- 条目哈希：`8926a4a99d1525f71dc7c422…`

## #4 `statement`（批次 `B1-cross-family-rollback`，语句序号 `3`，事件 `EV-X-003`，类型 `register_part`）

- 说明：新部件登记 P-CRA-02
- 处理状态：**applied**
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-CRA-02', 'F-CROSS-A', 'CRA-C02', '跨族孤儿族部件', 'CV-X-1', None, 'active']
- 条目哈希：`412f90c69af7aea3c8c30e68…`

## #5 `statement`（批次 `B1-cross-family-rollback`，语句序号 `4`，事件 `EV-X-004`，类型 `register_part`）

- 说明：新部件登记 P-CRB-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_parts_primary_fitment` [DEFERRED] `parts.primary_fitment_id -> fitments.fitment_id`：primary_fitment_id='FT-CR-B'
- 立即检查结论：
  - 通过：`uq_parts_family_catalog` `parts.(family_id+catalog_code)` 唯一键无冲突
  - 通过：`fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "parts" ("part_id", "family_id", "catalog_code", "name", "catalog_version_id", "primary_fitment_id", "status") VALUES (?, ?, ?, ?, ?, ?, ?)` 参数=['P-CRB-01', 'F-CROSS-B', 'CRB-C01', '跨族循环部件乙', 'CV-X-1', 'FT-CR-B', 'active']
- 条目哈希：`cf6cdbfe7b818c2a71badf78…`

## #6 `statement`（批次 `B1-cross-family-rollback`，语句序号 `5`，事件 `EV-X-005`，类型 `add_fitment`）

- 说明：链边从 F-CROSS-A 的适配指向 F-CROSS-B 的适配
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-CRA-01'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：related_fitment_id='FT-CR-B'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-CRA-01'; vehicle_model='跨族循环车型A'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-CR-A', 'F-CROSS-A', 'P-CRA-01', '跨族循环车型A', '2026-2030', 'OE', 'FT-CR-B', 'CV-X-1']
- 条目哈希：`605e3bcdb25197812d4d14c1…`

## #7 `statement`（批次 `B1-cross-family-rollback`，语句序号 `6`，事件 `EV-X-006`，类型 `add_fitment`）

- 说明：闭合边跨族回到 FT-CR-A，循环组跨两个部件族
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-CRB-01'
  - `fk_fitments_related` [DEFERRED] `fitments.related_fitment_id -> fitments.fitment_id`：related_fitment_id='FT-CR-A'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-CRB-01'; vehicle_model='跨族循环车型B'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-CR-B', 'F-CROSS-B', 'P-CRB-01', '跨族循环车型B', '2026-2030', 'OE', 'FT-CR-A', 'CV-X-1']
- 条目哈希：`6bfca3cd6be28bc95ba5cfd6…`

## #8 `statement`（批次 `B1-cross-family-rollback`，语句序号 `7`，事件 `EV-X-007`，类型 `add_fitment`）

- 说明：适配关系登记 FT-XDUP-1
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-CRA-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-CRA-01'; vehicle_model='跨族重复车型'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-XDUP-1', 'F-CROSS-A', 'P-CRA-01', '跨族重复车型', '2026-2030', 'OE', None, 'CV-X-1']
- 条目哈希：`df7fe888bd96abdd5752e629…`

## #9 `statement`（批次 `B1-cross-family-rollback`，语句序号 `8`，事件 `EV-X-008`，类型 `add_fitment`）

- 说明：适配关系登记 FT-XDUP-2
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-CRA-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-CRA-01'; vehicle_model='跨族重复车型'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-XDUP-2', 'F-CROSS-A', 'P-CRA-01', '跨族重复车型', '2026-2030', 'REPLACEMENT', None, 'CV-X-1']
- 条目哈希：`182f2ec599405294f18d5182…`

## #10 `statement`（批次 `B1-cross-family-rollback`，语句序号 `9`，事件 `EV-X-009`，类型 `add_fitment`）

- 说明：适配关系登记 FT-XORPH
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-GHOST-X'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-GHOST-X'; vehicle_model='跨族孤儿车型'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-XORPH', 'F-CROSS-A', 'P-GHOST-X', '跨族孤儿车型', '2026-2030', 'OE', None, 'CV-X-1']
- 条目哈希：`c6d0da83eb22733c8923ea47…`

## #11 `statement`（批次 `B1-cross-family-rollback`，语句序号 `10`，事件 `EV-X-010`，类型 `add_fitment`）

- 说明：F-CROSS-B 的适配记录引用 F-CROSS-A 的冲突循环成员 P-CRA-01
- 处理状态：**applied**
- 待校验键集合：
  - `fk_fitments_part` [DEFERRED] `fitments.part_id -> parts.part_id`：part_id='P-CRA-01'
  - `uq_fitments_part_vehicle` [DEFERRED] `fitments.(part_id+vehicle_model)`：part_id='P-CRA-01'; vehicle_model='跨族干净引用记录'
- 立即检查结论：
  - 通过：`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` 被引用键存在
- 执行语句：
  - `INSERT INTO "fitments" ("fitment_id", "family_id", "part_id", "vehicle_model", "year_range", "relation_type", "related_fitment_id", "catalog_version_id") VALUES (?, ?, ?, ?, ?, ?, ?, ?)` 参数=['FT-CLEAN-CROSS', 'F-CROSS-B', 'P-CRA-01', '跨族干净引用记录', '2026-2030', 'OE', None, 'CV-X-1']
- 条目哈希：`f1c4b19008c4071bff47e9e0…`

## #12 `deferred_validation`（批次 `B1-cross-family-rollback`）

- 统一校验结论：孤儿 1，循环组 1（硬冲突 1），唯一冲突 1，立即拒绝事件 0。
- 条目哈希：`f2b0fecbc449883e4476b5ad…`

## #13 `adjudication`（批次 `B1-cross-family-rollback`）

- 裁决：**FULL_ROLLBACK**
  - 依据 `conflicts_span_multiple_families`：冲突记录跨越多个部件族 ['F-CROSS-A', 'F-CROSS-B']，无法隔离到单一族，按规则整体回滚。
  - 依据 `whole_transaction_rollback`：裁决为整体回滚：事务内全部变更撤销，回滚事务不消耗版本号，表状态恢复到事务前快照。
- 受影响记录：`fitments:FT-CR-A`, `fitments:FT-CR-B`, `fitments:FT-XDUP-1`, `fitments:FT-XDUP-2`, `fitments:FT-XORPH`, `parts:P-CRA-01`, `parts:P-CRB-01`
- 条目哈希：`587786797948b98e944be326…`

## #14 `rollback`（批次 `B1-cross-family-rollback`）

- 说明：裁决整体回滚，事务撤销且不消耗版本号
- 回滚后状态与事务前快照一致：**True**
- 条目哈希：`c1ffde8f7cb3e25fe5927732…`

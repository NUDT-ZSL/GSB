# 外键依赖图与拓扑校验顺序

Schema：`repair_parts_catalog`

## 0. 表定义与约束声明解析

| 表 | 主键 | 唯一约束（时机） | 外键引用方向（时机） |
| --- | --- | --- | --- |
| `catalog_versions` | `version_id` | — | — |
| `parts` | `part_id` | `uq_parts_family_catalog` ['family_id', 'catalog_code'] [IMMEDIATE] | `fk_parts_catalog_version` `parts.catalog_version_id -> catalog_versions.version_id` [IMMEDIATE]<br>`fk_parts_primary_fitment` `parts.primary_fitment_id -> fitments.fitment_id` [DEFERRED] |
| `fitments` | `fitment_id` | `uq_fitments_part_vehicle` ['part_id', 'vehicle_model'] [DEFERRED] | `fk_fitments_part` `fitments.part_id -> parts.part_id` [DEFERRED]<br>`fk_fitments_related` `fitments.related_fitment_id -> fitments.fitment_id` [DEFERRED]<br>`fk_fitments_catalog_version` `fitments.catalog_version_id -> catalog_versions.version_id` [IMMEDIATE] |

## 1. 外键边（引用方向）

| 约束 | 方向（owner → referenced） | 检查时机 | 标记 |
| --- | --- | --- | --- |
| `fk_parts_catalog_version` | `parts.catalog_version_id -> catalog_versions.version_id` | IMMEDIATE | — |
| `fk_parts_primary_fitment` | `parts.primary_fitment_id -> fitments.fitment_id` | DEFERRED | 反查字段 |
| `fk_fitments_part` | `fitments.part_id -> parts.part_id` | DEFERRED | — |
| `fk_fitments_related` | `fitments.related_fitment_id -> fitments.fitment_id` | DEFERRED | 自引用 |
| `fk_fitments_catalog_version` | `fitments.catalog_version_id -> catalog_versions.version_id` | IMMEDIATE | — |

## 2. 拓扑序（被引用表组在前）

1. `SCC-01`：`catalog_versions` — 普通表组
2. `SCC-02`：`fitments`, `parts` — 循环 SCC 组（提交前整体校验），依赖组 SCC-01

扁平表顺序：`catalog_versions → fitments → parts`

## 3. 循环/自引用外键组的提交前处理顺序

### SCC-02：fitments, parts

循环组 SCC-02 包含表 fitments, parts 与字段路径 fitments.part_id -> parts.part_id; fitments.related_fitment_id -> fitments.fitment_id; parts.primary_fitment_id -> fitments.fitment_id。由于 parts.primary_fitment_id 与 fitments.part_id 互相指向、fitments.related_fitment_id 存在自引用链，组内不存在合法的逐语句满足顺序；处理顺序为：先完成全部写入 → 提交前对组内所有边做集合级引用校验与 SCC 环枚举 → 按族隔离裁决 → （部分提交时）移除冲突族后重扫该组 → 提交。

1. 所有事件在同一事务内按语句序号依次执行，每条事件使用独立 SAVEPOINT。
2. 声明为 IMMEDIATE 的唯一约束与外键在语句后立即检查；失败则 ROLLBACK TO SAVEPOINT 中止该事件，其余事件继续。
3. 声明为 DEFERRED 的外键/唯一约束在语句后不检查，仅登记该语句影响的待校验键集合与语句序号。
4. 全部语句完成后，对最终候选表状态执行一次全量延迟校验（覆盖所有待校验键及其交互）。
5. 对循环外键组按 SCC 整体处理：同时扫描组内全部边，而不是按插入顺序逐条满足；行级环以环上成员与字段路径输出。
6. 依据冲突的部件族隔离范围裁决：可隔离单族且无跨族引用则删除该族暂存行后重校验并提交其余族；否则整体 ROLLBACK，不消耗版本号。
7. 部分提交后对保留集合再次执行统一校验，确认提交行无悬空引用、无硬循环、无唯一冲突，再 COMMIT 并递增版本号。

# 多版本配额声明归一与字段映射报告

- 固定种子：`20261203`
- 仪器声明 7 份；预约时段 4 个；任务 38 个；配额归一记录 12 条；规范事件 61 条
- 覆盖配额 schema 版本：v1, v2, v3（v1 小时/时钟遗留方言、v2 分钟/数组、v3 驼峰/统一能力标识）
- 统一计量：所有配额上限归一为占用分钟 `limit_min`；逻辑时刻以 08:00 为 `t=0`。
- 统一能力：原始别名经能力目录归一为 `CAP-MS/CAP-GC/CAP-NMR/CAP-SEM`。

## 字段映射总表

| 记录类型 | Schema | 原始路径 | 原始示例 | 统一字段 | 转换规则 | 说明 |
|---|---|---|---|---|---|---|
| instrument | - instrument-decl/v1 | `$.declaration_id` | INST-MS-A | `Instrument.instrument_id` | 直接映射 | 仪器唯一标识 |
| instrument | - instrument-decl/v1 | `$.device_name` | 高分辨质谱仪 A | `Instrument.name` | 直接映射 | 仪器名称 |
| instrument | - instrument-decl/v1 | `$.capability_tags[]` | ['MS','LC-MS'] | `Instrument.capabilities` | 别名表归一为 CAP-* 元组 | 仪器能力覆盖集合，调度时做能力覆盖校验 |
| instrument | - instrument-decl/v1 | `$.parallel_slots` | 2 | `Instrument.slots` | 整数映射 | 可并行测量槽位数 |
| reservation | - reservation/v1 | `$.reservation_id` | R-CHEM | `Reservation.reservation_id` | 直接映射 | 预约归属主键 |
| reservation | - reservation/v1 | `$.owner / $.owner_name` | PI_LI / 李韶涵 | `Reservation.owner_id/owner_name` | 直接映射 | 预约归属人 |
| reservation | - reservation/v1 | `$.window_start / $.window_end` | 60 / 300 | `Reservation.window_start/window_end` | 逻辑分钟（08:00 为 0） | 预约时间窗 |
| task | - measurement-task-list/v1 | `$.task_id` | T-Q02 | `Task.task_id` | 直接映射 | 任务主键 |
| task | - measurement-task-list/v1 | `$.measurement_file` | MF-anchor-Q02.raw | `Task.file_name` | 直接映射 | 测量文件 |
| task | - measurement-task-list/v1 | `$.booking_id` | R-CHEM | `Task.reservation_id` | 直接映射并校验预约存在 | 预约归属闭包依据 |
| task | - measurement-task-list/v1 | `$.priority` | P1 / high / 4 | `Task.priority_level` | PRIORITY_LEVELS 归一为 0..4 整数 | 优先级等级，越大越优先 |
| task | - measurement-task-list/v1 | `$.capability_needed` | NMR / 质谱 / CAP-MS | `Task.required_cap` | 能力别名表归一为 CAP-* | 所需仪器能力 |
| task | - measurement-task-list/v1 | `$.submitted_at` | 96 | `Task.submit_time` | 逻辑整数分钟 | 提交逻辑时刻，排队等待起点 |
| task | - measurement-task-list/v1 | `$.estimated_minutes` | 100 | `Task.duration_min` | 整数分钟，统一占用计量单位 | 预估占用时长与配额扣减量 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.doc_id` | QD-RC-R1 | `QuotaSpec.doc_id` | 直接映射 | 声明文档标识 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.revision` | 1 | `QuotaSpec.revision` | 整数映射 | 预约配额版本链序号 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.owner_booking` | R-CHEM | `QuotaSpec.reservation_id` | 字段改名 | 预约归属 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.effective_logical` | 0 | `QuotaSpec.effective_time` | 直接映射逻辑分钟 | 声明生效逻辑时刻 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.time_range.begin_clock` | 09:00 | `QuotaSpec.window_start` | HH:MM -> 相对 08:00 的分钟（-480） | 配额窗起点 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.time_range.end_clock` | 13:00 | `QuotaSpec.window_end` | HH:MM -> 相对 08:00 的分钟（-480） | 配额窗终点 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.budget_hours` | 2.0 | `QuotaSpec.limit_min` | 小时 × 60 四舍五入为整数分钟 | 配额上限（统一计量单位） |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.unit` | hour | `QuotaSpec.raw_unit / uom` | 保留原始单位，统一 uom=minute | 原始计量单位留痕 |
| quota_decl | 1 QUOTA/1.0-LEGACY | `$.cap_tag` | NMR / * | `QuotaSpec.cap_scope` | 能力别名归一；'*' 归一为空元组（全部能力） | 配额适用能力范围 |
| quota_decl | 2 quota-decl/v2 | `$.declaration_id` | QD-RC-R2 | `QuotaSpec.doc_id` | 字段改名 | 声明文档标识 |
| quota_decl | 2 quota-decl/v2 | `$.version` | 2 | `QuotaSpec.revision` | 字段改名 | 版本链序号 |
| quota_decl | 2 quota-decl/v2 | `$.booking_id` | R-CHEM | `QuotaSpec.reservation_id` | 字段改名 | 预约归属 |
| quota_decl | 2 quota-decl/v2 | `$.effective_time` | 40 | `QuotaSpec.effective_time` | 直接映射 | 生效逻辑时刻 |
| quota_decl | 2 quota-decl/v2 | `$.windows[].start_min / end_min` | 60 / 300 | `QuotaSpec.window_start/window_end` | 直接映射逻辑分钟 | 配额时间窗 |
| quota_decl | 2 quota-decl/v2 | `$.windows[].quota_min` | 180 | `QuotaSpec.limit_min` | 按 uom 系数归一为分钟（minute/min ×1） | 配额上限 |
| quota_decl | 2 quota-decl/v2 | `$.windows[].uom` | minute / min | `QuotaSpec.uom` | 统一归一为 'minute' | 计量单位 |
| quota_decl | 2 quota-decl/v2 | `$.windows[].capabilities[]` | ['GC','NMR'] | `QuotaSpec.cap_scope` | 别名归一为 CAP-*；'*' 表示全部 | 能力范围 |
| quota_decl | 3 quota/v3 | `$.doc_id` | QD-RC-R3 | `QuotaSpec.doc_id` | 直接映射 | 声明文档标识 |
| quota_decl | 3 quota/v3 | `$.revision` | 3 | `QuotaSpec.revision` | 直接映射 | 版本链序号 |
| quota_decl | 3 quota/v3 | `$.reservationId` | R-CHEM | `QuotaSpec.reservation_id` | 驼峰改名 | 预约归属 |
| quota_decl | 3 quota/v3 | `$.effectiveAt` | 95 | `QuotaSpec.effective_time` | 驼峰改名 + 逻辑分钟 | 生效逻辑时刻 |
| quota_decl | 3 quota/v3 | `$.allocations[].window[0] / [1]` | ['09:00','13:00'] | `QuotaSpec.window_start/window_end` | 时钟字符串 -> 逻辑分钟 | 配额时间窗 |
| quota_decl | 3 quota/v3 | `$.allocations[].amount` | 6.0 | `QuotaSpec.limit_min` | 小时 × 60 -> 360 分钟 | 配额上限 |
| quota_decl | 3 quota/v3 | `$.allocations[].unit` | hour | `QuotaSpec.raw_unit/uom` | 留痕原始单位，统一 uom=minute | 计量单位 |
| quota_decl | 3 quota/v3 | `$.allocations[].capabilityScope[]` | ['CAP-NMR'] | `QuotaSpec.cap_scope` | CAP-* 直通，兼容别名 | 能力范围 |

## 能力别名对照

| 统一能力 | 中文名 | 原始别名 |
|---|---|---|
| `CAP-GC` | 气相色谱 | GC, GAS_CHROMATOGRAPHY, GAS-CHROMATOGRAPHY, GC-MS, 气相色谱, 色谱 |
| `CAP-MS` | 质谱分析 | MS, MASS_SPEC, MASS-SPEC, LC-MS, LCMS, 质谱, 质谱分析 |
| `CAP-NMR` | 核磁共振 | NMR, NMR_SPECT, NMR-SPECT, 核磁共振, 核磁 |
| `CAP-SEM` | 扫描电镜 | SEM, ELECTRON_MICROSCOPY, ELECTRON-MICROSCOPY, TEM, 电镜, 扫描电镜, 电子显微 |

## 归一后的配额规格（统一模型）

| spec_id | 预约 | 时间窗(逻辑/时钟) | 上限(分钟) | 折合小时 | 能力范围 | schema | revision | 生效时刻 |
|---|---|---|---:|---:|---|---|---:|---:|
| `QD-RA-R1#W1` | R-ANALYTICS | 0-240 (08:00-12:00) | 900 | 15.00 | *全部 | v1 | r1 | 0 |
| `QD-RB-R1#W1` | R-BIO | 0-240 (08:00-12:00) | 600 | 10.00 | CAP-GC | v1 | r1 | 0 |
| `QD-RC-R1#W1` | R-CHEM | 60-300 (09:00-13:00) | 120 | 2.00 | CAP-NMR | v1 | r1 | 0 |
| `QD-RM-R1#W1` | R-MATERIALS | 60-260 (09:00-12:20) | 720 | 12.00 | CAP-SEM | v2 | r1 | 0 |
| `QD-RC-R2#W1` | R-CHEM | 60-300 (09:00-13:00) | 180 | 3.00 | CAP-NMR | v2 | r2 | 40 |
| `QD-RB-R2#W1` | R-BIO | 0-240 (08:00-12:00) | 900 | 15.00 | CAP-GC,CAP-NMR | v2 | r2 | 70 |
| `QD-RA-R2#W1` | R-ANALYTICS | 0-240 (08:00-12:00) | 1200 | 20.00 | *全部 | v2 | r2 | 80 |
| `QD-RC-R3#W1` | R-CHEM | 60-300 (09:00-13:00) | 360 | 6.00 | CAP-NMR | v3 | r3 | 95 |
| `QD-RM-R2#W1` | R-MATERIALS | 60-300 (09:00-13:00) | 720 | 12.00 | CAP-SEM | v1 | r2 | 110 |
| `QD-RB-R3#W1` | R-BIO | 0-240 (08:00-12:00) | 900 | 15.00 | CAP-GC,CAP-NMR | v3 | r3 | 150 |
| `QD-RA-R3#W1` | R-ANALYTICS | 0-240 (08:00-12:00) | 1500 | 25.00 | *全部 | v3 | r3 | 160 |
| `QD-RM-R3#W1` | R-MATERIALS | 60-300 (09:00-13:00) | 900 | 15.00 | CAP-SEM | v3 | r3 | 180 |

## 跨版本差异清单（40 条字段级差异）

每条差异定位到 `预约.窗口.字段`，并给出新旧来源的 schema 版本、revision 与原始路径。

| diff_id | 定位 | 字段 | 类型 | 旧来源 | 旧值 | 新来源 | 新值 |
|---|---|---|---|---|---|---|---|
| DIFF-001 | `R-ANALYTICS.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v1 QUOTA/1.0-LEGACY r1 `QD-RA-R1` | QUOTA/1.0-LEGACY | v2 quota-decl/v2 r2 `QD-RA-R2` | quota-decl/v2 |
| DIFF-002 | `R-ANALYTICS.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v1 QUOTA/1.0-LEGACY r1 `QD-RA-R1` | 1 | v2 quota-decl/v2 r2 `QD-RA-R2` | 2 |
| DIFF-003 | `R-ANALYTICS.W1.revision` | 声明版本号(`revision`) | version_bump | v1 QUOTA/1.0-LEGACY r1 `QD-RA-R1` | 1 | v2 quota-decl/v2 r2 `QD-RA-R2` | 2 |
| DIFF-004 | `R-ANALYTICS.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v1 QUOTA/1.0-LEGACY r1 `QD-RA-R1` | 0 | v2 quota-decl/v2 r2 `QD-RA-R2` | 80 |
| DIFF-005 | `R-ANALYTICS.W1.limit_min` | 配额上限（分钟）(`limit_min`) | quota_value_change | v1 QUOTA/1.0-LEGACY r1 `QD-RA-R1` | 900 | v2 quota-decl/v2 r2 `QD-RA-R2` | 1200 |
| DIFF-006 | `R-ANALYTICS.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v2 quota-decl/v2 r2 `QD-RA-R2` | quota-decl/v2 | v3 quota/v3 r3 `QD-RA-R3` | quota/v3 |
| DIFF-007 | `R-ANALYTICS.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v2 quota-decl/v2 r2 `QD-RA-R2` | 2 | v3 quota/v3 r3 `QD-RA-R3` | 3 |
| DIFF-008 | `R-ANALYTICS.W1.revision` | 声明版本号(`revision`) | version_bump | v2 quota-decl/v2 r2 `QD-RA-R2` | 2 | v3 quota/v3 r3 `QD-RA-R3` | 3 |
| DIFF-009 | `R-ANALYTICS.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v2 quota-decl/v2 r2 `QD-RA-R2` | 80 | v3 quota/v3 r3 `QD-RA-R3` | 160 |
| DIFF-010 | `R-ANALYTICS.W1.limit_min` | 配额上限（分钟）(`limit_min`) | quota_value_change | v2 quota-decl/v2 r2 `QD-RA-R2` | 1200 | v3 quota/v3 r3 `QD-RA-R3` | 1500 |
| DIFF-011 | `R-BIO.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v1 QUOTA/1.0-LEGACY r1 `QD-RB-R1` | QUOTA/1.0-LEGACY | v2 quota-decl/v2 r2 `QD-RB-R2` | quota-decl/v2 |
| DIFF-012 | `R-BIO.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v1 QUOTA/1.0-LEGACY r1 `QD-RB-R1` | 1 | v2 quota-decl/v2 r2 `QD-RB-R2` | 2 |
| DIFF-013 | `R-BIO.W1.revision` | 声明版本号(`revision`) | version_bump | v1 QUOTA/1.0-LEGACY r1 `QD-RB-R1` | 1 | v2 quota-decl/v2 r2 `QD-RB-R2` | 2 |
| DIFF-014 | `R-BIO.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v1 QUOTA/1.0-LEGACY r1 `QD-RB-R1` | 0 | v2 quota-decl/v2 r2 `QD-RB-R2` | 70 |
| DIFF-015 | `R-BIO.W1.limit_min` | 配额上限（分钟）(`limit_min`) | quota_value_change | v1 QUOTA/1.0-LEGACY r1 `QD-RB-R1` | 600 | v2 quota-decl/v2 r2 `QD-RB-R2` | 900 |
| DIFF-016 | `R-BIO.W1.cap_scope` | 能力范围(`cap_scope`) | scope_change | v1 QUOTA/1.0-LEGACY r1 `QD-RB-R1` | CAP-GC | v2 quota-decl/v2 r2 `QD-RB-R2` | CAP-GC,CAP-NMR |
| DIFF-017 | `R-BIO.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v2 quota-decl/v2 r2 `QD-RB-R2` | quota-decl/v2 | v3 quota/v3 r3 `QD-RB-R3` | quota/v3 |
| DIFF-018 | `R-BIO.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v2 quota-decl/v2 r2 `QD-RB-R2` | 2 | v3 quota/v3 r3 `QD-RB-R3` | 3 |
| DIFF-019 | `R-BIO.W1.revision` | 声明版本号(`revision`) | version_bump | v2 quota-decl/v2 r2 `QD-RB-R2` | 2 | v3 quota/v3 r3 `QD-RB-R3` | 3 |
| DIFF-020 | `R-BIO.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v2 quota-decl/v2 r2 `QD-RB-R2` | 70 | v3 quota/v3 r3 `QD-RB-R3` | 150 |
| DIFF-021 | `R-CHEM.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v1 QUOTA/1.0-LEGACY r1 `QD-RC-R1` | QUOTA/1.0-LEGACY | v2 quota-decl/v2 r2 `QD-RC-R2` | quota-decl/v2 |
| DIFF-022 | `R-CHEM.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v1 QUOTA/1.0-LEGACY r1 `QD-RC-R1` | 1 | v2 quota-decl/v2 r2 `QD-RC-R2` | 2 |
| DIFF-023 | `R-CHEM.W1.revision` | 声明版本号(`revision`) | version_bump | v1 QUOTA/1.0-LEGACY r1 `QD-RC-R1` | 1 | v2 quota-decl/v2 r2 `QD-RC-R2` | 2 |
| DIFF-024 | `R-CHEM.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v1 QUOTA/1.0-LEGACY r1 `QD-RC-R1` | 0 | v2 quota-decl/v2 r2 `QD-RC-R2` | 40 |
| DIFF-025 | `R-CHEM.W1.limit_min` | 配额上限（分钟）(`limit_min`) | quota_value_change | v1 QUOTA/1.0-LEGACY r1 `QD-RC-R1` | 120 | v2 quota-decl/v2 r2 `QD-RC-R2` | 180 |
| DIFF-026 | `R-CHEM.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v2 quota-decl/v2 r2 `QD-RC-R2` | quota-decl/v2 | v3 quota/v3 r3 `QD-RC-R3` | quota/v3 |
| DIFF-027 | `R-CHEM.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v2 quota-decl/v2 r2 `QD-RC-R2` | 2 | v3 quota/v3 r3 `QD-RC-R3` | 3 |
| DIFF-028 | `R-CHEM.W1.revision` | 声明版本号(`revision`) | version_bump | v2 quota-decl/v2 r2 `QD-RC-R2` | 2 | v3 quota/v3 r3 `QD-RC-R3` | 3 |
| DIFF-029 | `R-CHEM.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v2 quota-decl/v2 r2 `QD-RC-R2` | 40 | v3 quota/v3 r3 `QD-RC-R3` | 95 |
| DIFF-030 | `R-CHEM.W1.limit_min` | 配额上限（分钟）(`limit_min`) | quota_value_change | v2 quota-decl/v2 r2 `QD-RC-R2` | 180 | v3 quota/v3 r3 `QD-RC-R3` | 360 |
| DIFF-031 | `R-MATERIALS.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v2 quota-decl/v2 r1 `QD-RM-R1` | quota-decl/v2 | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | QUOTA/1.0-LEGACY |
| DIFF-032 | `R-MATERIALS.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v2 quota-decl/v2 r1 `QD-RM-R1` | 2 | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 1 |
| DIFF-033 | `R-MATERIALS.W1.revision` | 声明版本号(`revision`) | version_bump | v2 quota-decl/v2 r1 `QD-RM-R1` | 1 | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 2 |
| DIFF-034 | `R-MATERIALS.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v2 quota-decl/v2 r1 `QD-RM-R1` | 0 | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 110 |
| DIFF-035 | `R-MATERIALS.W1.window_end` | 时间窗终点(`window_end`) | window_change | v2 quota-decl/v2 r1 `QD-RM-R1` | 260 | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 300 |
| DIFF-036 | `R-MATERIALS.W1.schema_dialect` | 配额 schema 方言(`schema_dialect`) | schema_migration | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | QUOTA/1.0-LEGACY | v3 quota/v3 r3 `QD-RM-R3` | quota/v3 |
| DIFF-037 | `R-MATERIALS.W1.schema_version` | schema 版本号(`schema_version`) | field_change | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 1 | v3 quota/v3 r3 `QD-RM-R3` | 3 |
| DIFF-038 | `R-MATERIALS.W1.revision` | 声明版本号(`revision`) | version_bump | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 2 | v3 quota/v3 r3 `QD-RM-R3` | 3 |
| DIFF-039 | `R-MATERIALS.W1.effective_time` | 生效逻辑时刻(`effective_time`) | version_bump | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 110 | v3 quota/v3 r3 `QD-RM-R3` | 180 |
| DIFF-040 | `R-MATERIALS.W1.limit_min` | 配额上限（分钟）(`limit_min`) | quota_value_change | v1 QUOTA/1.0-LEGACY r2 `QD-RM-R2` | 720 | v3 quota/v3 r3 `QD-RM-R3` | 900 |

# 容量/配额变更增量重算与全量比对报告

对事件流中每个容量变化与配额声明事件，按交互图闭包推导受影响任务，执行检查点后缀重算并与全量重算逐任务逐时刻比对。

| 事件序号 | 时刻 | 类型 | 变更目标 | 闭包任务数 | 重算记录点 | 继承记录点 | 后缀一致 | 闭包完备 | 合并账目一致 | 闭包任务前后变化 |
|---:|---:|---|---|---:|---:|---:|:---:|:---:|:---:|---:|
| 0 | 0 | quota_decl | reservation:R-ANALYTICS/QD-RA-R1 | 13 | 32 | 202 | ✅ | ✅ | ✅ | 5 |
| 1 | 0 | quota_decl | reservation:R-CHEM/QD-RC-R1 | 25 | 202 | 32 | ✅ | ✅ | ✅ | 0 |
| 2 | 0 | quota_decl | reservation:R-BIO/QD-RB-R1 | 25 | 202 | 32 | ✅ | ✅ | ✅ | 0 |
| 3 | 0 | quota_decl | reservation:R-MATERIALS/QD-RM-R1 | 25 | 202 | 32 | ✅ | ✅ | ✅ | 0 |
| 6 | 40 | quota_decl | reservation:R-CHEM/QD-RC-R2 | 25 | 202 | 32 | ✅ | ✅ | ✅ | 0 |
| 14 | 60 | capacity_change | instrument:INST-MS-A | 13 | 25 | 202 | ✅ | ✅ | ✅ | 6 |
| 15 | 70 | quota_decl | reservation:R-BIO/QD-RB-R2 | 25 | 202 | 23 | ✅ | ✅ | ✅ | 0 |
| 17 | 80 | quota_decl | reservation:R-ANALYTICS/QD-RA-R2 | 13 | 21 | 202 | ✅ | ✅ | ✅ | 0 |
| 19 | 95 | quota_decl | reservation:R-CHEM/QD-RC-R3 | 25 | 201 | 21 | ✅ | ✅ | ✅ | 8 |
| 25 | 110 | quota_decl | reservation:R-MATERIALS/QD-RM-R2 | 25 | 195 | 21 | ✅ | ✅ | ✅ | 0 |
| 30 | 130 | capacity_change | instrument:INST-GC-A | 25 | 178 | 21 | ✅ | ✅ | ✅ | 8 |
| 34 | 150 | quota_decl | reservation:R-BIO/QD-RB-R3 | 25 | 160 | 21 | ✅ | ✅ | ✅ | 0 |
| 39 | 160 | quota_decl | reservation:R-ANALYTICS/QD-RA-R3 | 13 | 18 | 144 | ✅ | ✅ | ✅ | 0 |
| 45 | 170 | capacity_change | instrument:INST-SEM-A | 25 | 124 | 17 | ✅ | ✅ | ✅ | 6 |
| 49 | 180 | quota_decl | reservation:R-MATERIALS/QD-RM-R3 | 25 | 79 | 12 | ✅ | ✅ | ✅ | 0 |
| 56 | 200 | capacity_change | instrument:INST-NMR-A | 25 | 35 | 4 | ✅ | ✅ | ✅ | 4 |
| 58 | 210 | capacity_change | instrument:INST-MULTI | 25 | 25 | 2 | ✅ | ✅ | ✅ | 4 |

## 主场景闭包路径与前后对比


### 事件 #14 t=60 capacity_change -> INST-MS-A
- 闭包集合：任务 13 个（T-A01, T-A02, T-A03, T-B01, T-B02, T-F001, T-F002, T-F003, T-F005, T-F006, T-F012, T-F019...）；仪器 INST-MS-A, INST-MS-B；预约 R-ANALYTICS
- 影响路径样例：
  - `T-A01`：仪器 INST-MS-A（高分辨质谱仪 A） → 能力 CAP-MS（质谱分析） → 任务 T-A01
  - `T-A02`：仪器 INST-MS-A（高分辨质谱仪 A） → 能力 CAP-MS（质谱分析） → 任务 T-A02
  - `T-A03`：仪器 INST-MS-A（高分辨质谱仪 A） → 能力 CAP-MS（质谱分析） → 任务 T-A03
  - `T-B01`：仪器 INST-MS-A（高分辨质谱仪 A） → 能力 CAP-MS（质谱分析） → 任务 T-B01
  - `T-B02`：仪器 INST-MS-A（高分辨质谱仪 A） → 能力 CAP-MS（质谱分析） → 任务 T-B02
  - `T-F001`：仪器 INST-MS-A（高分辨质谱仪 A） → 能力 CAP-MS（质谱分析） → 任务 T-F001
- 后缀重算 vs 全量：matched=True，比较点 293，差异 0
- 闭包完备性（非闭包任务新旧生命周期不变）：通过
- 合并配额账目 vs 全量余额：一致，差异 0 条
- 变更前后闭包任务裁决对比：
  | 任务 | 字段 | 旧基线 | 新全量 |
  |---|---|---|---|
  | `T-B01` | admit_time | 75 | 60 |
  | `T-B01` | wait_min | 19 | 4 |
  | `T-B01` | end_time | 95 | 80 |
  | `T-F001` | admit_time | 191 | 181 |
  | `T-F001` | instrument_id | INST-MS-A | INST-MS-B |
  | `T-F001` | wait_min | 17 | 7 |
  | `T-F001` | end_time | 225 | 215 |
  | `T-F003` | admit_time | 225 | 215 |
  | `T-F003` | instrument_id | INST-MS-A | INST-MS-B |
  | `T-F003` | wait_min | 29 | 19 |
  | `T-F003` | end_time | 284 | 274 |
  | `T-F005` | admit_time | 214 | 196 |
  | `T-F005` | instrument_id | INST-MS-B | INST-MS-A |
  | `T-F005` | wait_min | 18 | 0 |
  | `T-F005` | end_time | 262 | 244 |
  | `T-F006` | admit_time | 225 | 191 |
  | `T-F006` | wait_min | 35 | 1 |
  | `T-F006` | end_time | 288 | 254 |
  | `T-F012` | admit_time | 181 | 160 |
  | `T-F012` | instrument_id | INST-MS-B | INST-MS-A |
  | `T-F012` | wait_min | 21 | 0 |
  | `T-F012` | end_time | 214 | 193 |

### 事件 #19 t=95 quota_decl -> QD-RC-R3
- 闭包集合：任务 25 个（T-F004, T-F007, T-F008, T-F009, T-F010, T-F011, T-F013, T-F014, T-F015, T-F016, T-F017, T-F018...）；仪器 INST-GC-A, INST-GC-B, INST-MULTI, INST-NMR-A, INST-SEM-A；预约 R-BIO, R-CHEM, R-MATERIALS
- 影响路径样例：
  - `T-F004`：预约 R-CHEM（李韶涵） → 配额声明 QD-RC-R1#W1 → 能力 CAP-NMR（核磁共振） → 任务 T-F004
  - `T-F007`：预约 R-CHEM（李韶涵） → 配额声明 QD-RC-R1#W1 → 能力 CAP-NMR（核磁共振） → 配额声明 QD-RB-R2#W1 → 能力 CAP-GC（气相色谱） → 任务 T-F007
  - `T-F008`：预约 R-CHEM（李韶涵） → 配额声明 QD-RC-R1#W1 → 能力 CAP-NMR（核磁共振） → 仪器 INST-MULTI（多模式表征平台） → 能力 CAP-SEM（扫描电镜） → 任务 T-F008
  - `T-F009`：预约 R-CHEM（李韶涵） → 配额声明 QD-RC-R1#W1 → 能力 CAP-NMR（核磁共振） → 配额声明 QD-RB-R2#W1 → 能力 CAP-GC（气相色谱） → 任务 T-F009
  - `T-F010`：预约 R-CHEM（李韶涵） → 配额声明 QD-RC-R1#W1 → 能力 CAP-NMR（核磁共振） → 配额声明 QD-RB-R2#W1 → 能力 CAP-GC（气相色谱） → 任务 T-F010
  - `T-F011`：预约 R-CHEM（李韶涵） → 配额声明 QD-RC-R1#W1 → 能力 CAP-NMR（核磁共振） → 仪器 INST-MULTI（多模式表征平台） → 能力 CAP-SEM（扫描电镜） → 任务 T-F011
- 后缀重算 vs 全量：matched=True，比较点 282，差异 0
- 闭包完备性（非闭包任务新旧生命周期不变）：通过
- 合并配额账目 vs 全量余额：一致，差异 0 条
- 变更前后闭包任务裁决对比：
  | 任务 | 字段 | 旧基线 | 新全量 |
  |---|---|---|---|
  | `T-F004` | admit_time | 200 | 196 |
  | `T-F004` | wait_min | 6 | 2 |
  | `T-F004` | end_time | 234 | 230 |
  | `T-F013` | admit_time | 216 | 238 |
  | `T-F013` | instrument_id | INST-NMR-A | INST-MULTI |
  | `T-F013` | wait_min | 17 | 39 |
  | `T-F013` | end_time | 270 | 292 |
  | `T-F016` | admit_time | 157 | 200 |
  | `T-F016` | wait_min | 0 | 43 |
  | `T-F016` | end_time | 186 | 229 |
  | `T-F020` | admit_time | 188 | 230 |
  | `T-F020` | instrument_id | INST-MULTI | INST-NMR-A |
  | `T-F020` | wait_min | 22 | 64 |
  | `T-F020` | end_time | 222 | 264 |
  | `T-F021` | instrument_id | INST-MULTI | INST-SEM-A |
  | `T-Q02` | status | waiting | completed |
  | `T-Q02` | admit_time |  | 96 |
  | `T-Q02` | instrument_id |  | INST-NMR-A |
  | `T-Q02` | wait_min |  | 0 |
  | `T-Q02` | end_time |  | 196 |
  | `T-Q03` | status | waiting | completed |
  | `T-Q03` | admit_time |  | 188 |
  | `T-Q03` | instrument_id |  | INST-MULTI |
  | `T-Q03` | wait_min |  | 91 |
  | `T-Q03` | end_time |  | 308 |
  | `T-Q04` | admit_time | 186 | 229 |
  | `T-Q04` | wait_min | 26 | 69 |
  | `T-Q04` | end_time | 216 | 259 |

## 首差异定位器自检（故障注入）

- 注入差异任务 `T-A03` @t=45 字段 `queue_position`；定位结果：✅ 成功定位
- 定位到：任务=`T-A03`，时刻=`45`，事件序号=`8`，字段=`queue_position`，期望=`999`，实际=`1`

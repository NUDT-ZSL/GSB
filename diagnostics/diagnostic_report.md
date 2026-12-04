# 渡轮靠泊组件启用顺序与断裂诊断报告

- 固定种子：`20261205`（相同种子重复运行结果完全一致）
- 本轮版本：`round_0002`，内容指纹 `8060a6ff82a9`
- 实体 7 个 / 组件 41 个 / 依赖边 33 条（有效 32，断裂 1）
- 循环依赖 1 组；E_CONFLICT 裁决记录 3 条；悬空来源链 12 条
- 增量重算 vs 全量重算：**一致 ✅**（比对 63 个实体-时刻对，序列差异 0 处）
- 版本比对：上一轮 `round_0001` → 本轮 `round_0002`，序列发生变化的实体 0 个

> 排序规则：拓扑约束优先；每一步在前置均已启用的候选中按启用代价 `cost` 升序，
> 代价相同按组件 `cid` 字典序；实体内序列为实体内部依赖的稳定拓扑序。

## 1. 实体 → 组件装配映射

| 实体 | 类型 | 名称 | 服务/归属登船口 | 挂载组件 cid |
| --- | --- | --- | --- | --- |
| C01 | 舱室 | 1号客舱·阳光舱 | G01 | C01.camera, C01.door, C01.indicator, C01.lock, C01.panel |
| C02 | 舱室 | 2号客舱·海景舱 | G02 | C02.camera, C02.door, C02.indicator, C02.lock, C02.panel |
| C03 | 舱室 | 3号客舱·标准舱 | G02 | C03.camera, C03.door, C03.indicator, C03.lock, C03.panel |
| C04 | 舱室 | 4号客舱·VIP贵宾舱 | G03 | C04.camera, C04.door, C04.indicator, C04.lock, C04.panel |
| G01 | 登船口 | 1号登船口·主栈桥口 | - | G01.barrier, G01.camera, G01.gangway, G01.ramp, G01.reader, G01.signal, G01.temp_bridge, G01.tide_sensor |
| G02 | 登船口 | 2号登船口·侧舷口 | - | G02.barrier, G02.camera, G02.gangway, G02.ramp, G02.reader, G02.signal, G02.tide_sensor |
| G03 | 登船口 | 3号登船口·VIP专用口 | - | G03.barrier, G03.camera, G03.reader, G03.signal, G03.vip_gangway, G03.vip_ramp |

## 2. 组件依赖有向图边清单（src 前置 → dst 后继）

| 边编号 | 前置 src | 后继 dst | 状态 |
| --- | --- | --- | --- |
| DEP-0001 | C01.lock（C01） | C01.door（C01） | 有效 |
| DEP-0002 | C01.door（C01） | C01.indicator（C01） | 有效 |
| DEP-0003 | C01.panel（C01） | C01.lock（C01） | 有效 |
| DEP-0004 | C02.lock（C02） | C02.door（C02） | 有效 |
| DEP-0005 | C02.door（C02） | C02.indicator（C02） | 有效 |
| DEP-0006 | C02.door（C02） | C02.lock（C02） | 有效 |
| DEP-0007 | C03.lock（C03） | C03.door（C03） | 有效 |
| DEP-0008 | C03.seal_sensor（未挂载） | C03.door（C03） | 缺失前置断裂 |
| DEP-0009 | C03.door（C03） | C03.indicator（C03） | 有效 |
| DEP-0010 | C03.panel（C03） | C03.lock（C03） | 有效 |
| DEP-0011 | C04.lock（C04） | C04.door（C04） | 有效 |
| DEP-0012 | C04.door（C04） | C04.indicator（C04） | 有效 |
| DEP-0013 | C04.panel（C04） | C04.lock（C04） | 有效 |
| DEP-0014 | G01.reader（G01） | G01.barrier（G01） | 有效 |
| DEP-0015 | C01.door（C01） | G01.gangway（G01） | 有效 |
| DEP-0016 | G01.barrier（G01） | G01.gangway（G01） | 有效 |
| DEP-0017 | C01.door（C01） | G01.ramp（G01） | 有效 |
| DEP-0018 | G01.barrier（G01） | G01.ramp（G01） | 有效 |
| DEP-0019 | G01.barrier（G01） | G01.signal（G01） | 有效 |
| DEP-0020 | C01.door（C01） | G01.temp_bridge（G01） | 有效 |
| DEP-0021 | G01.barrier（G01） | G01.temp_bridge（G01） | 有效 |
| DEP-0022 | G02.reader（G02） | G02.barrier（G02） | 有效 |
| DEP-0023 | C03.door（C03） | G02.gangway（G02） | 有效 |
| DEP-0024 | G02.barrier（G02） | G02.gangway（G02） | 有效 |
| DEP-0025 | C02.door（C02） | G02.ramp（G02） | 有效 |
| DEP-0026 | G02.barrier（G02） | G02.ramp（G02） | 有效 |
| DEP-0027 | G02.barrier（G02） | G02.signal（G02） | 有效 |
| DEP-0028 | G03.reader（G03） | G03.barrier（G03） | 有效 |
| DEP-0029 | G03.barrier（G03） | G03.signal（G03） | 有效 |
| DEP-0030 | C04.door（C04） | G03.vip_gangway（G03） | 有效 |
| DEP-0031 | G03.barrier（G03） | G03.vip_gangway（G03） | 有效 |
| DEP-0032 | C04.door（C04） | G03.vip_ramp（G03） | 有效 |
| DEP-0033 | G03.barrier（G03） | G03.vip_ramp（G03） | 有效 |

## 3. 依赖断裂归因与悬空表现来源

### 断裂归因 DEP-0008：缺失前置 `C03.seal_sensor`

- 断裂边：`C03.seal_sensor` → `C03.door`（边 `DEP-0008`）
- 受影响组件（降级禁用）：`C03.door`（实体 `C03`）
- 涉及实体：C03
- 下游受影响组件：C03.indicator, G02.gangway
- 受影响实体集合：C03, G02
- **阻挡登船口：G02**
- 降级依据：组件 C03.door 声明的前置 C03.seal_sensor 未在实体组件清单中挂载

### 断裂归因 CYC-01：循环依赖

- 环上组件：`C02.door`, `C02.lock`
- 环内边：DEP-0004 `C02.lock`→`C02.door`；DEP-0006 `C02.door`→`C02.lock`
- 涉及实体：C02
- 下游受影响组件：C02.indicator, G02.ramp
- 受影响实体集合：C02, G02
- **阻挡登船口：G02**
- 降级依据：环上组件互为前置，拓扑序无法建立，环内组件整体降级禁用

### 悬空表现来源链（舱门未开 / 授权不足却试图放桥的定位依据）

1. [事件#1 t2] 登船口 `G02` 的 `G02.ramp`（侧舷口舷梯）状态=`blocked`；链路：G02.ramp[blocked/PREREQUISITE_NOT_ENABLED](DEP-0025) → C02.door[disabled_defect/CYCLE_DEPENDENCY] → C02.lock[disabled_defect/CYCLE_DEPENDENCY]
    - 结论：登船口 G02 的接桥表现无法放下：依赖链命中循环依赖，环内组件已降级禁用
2. [事件#1 t2] 登船口 `G03` 的 `G03.vip_gangway`（VIP 专用跳板）状态=`mutex_conflict`；链路：G03.vip_gangway[mutex_conflict/MUTEX_PRIORITY_TIE]
    - 结论：登船口 G03 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用
3. [事件#1 t2] 登船口 `G03` 的 `G03.vip_ramp`（VIP 专用舷梯）状态=`mutex_conflict`；链路：G03.vip_ramp[mutex_conflict/MUTEX_PRIORITY_TIE]
    - 结论：登船口 G03 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用
4. [事件#2 t3] 登船口 `G01` 的 `G01.ramp`（岸侧舷梯）状态=`blocked`；链路：G01.ramp[blocked/PREREQUISITE_NOT_ENABLED](DEP-0018) → G01.barrier[ineligible/AUTH_REVOKED]
    - 结论：登船口 G01 授权未生效，挡杆/前置链路未启用，接桥被阻挡
5. [事件#2 t3] 登船口 `G02` 的 `G02.ramp`（侧舷口舷梯）状态=`blocked`；链路：G02.ramp[blocked/PREREQUISITE_NOT_ENABLED](DEP-0025) → C02.door[disabled_defect/CYCLE_DEPENDENCY] → C02.lock[disabled_defect/CYCLE_DEPENDENCY]
    - 结论：登船口 G02 的接桥表现无法放下：依赖链命中循环依赖，环内组件已降级禁用
6. [事件#2 t3] 登船口 `G03` 的 `G03.vip_gangway`（VIP 专用跳板）状态=`mutex_conflict`；链路：G03.vip_gangway[mutex_conflict/MUTEX_PRIORITY_TIE]
    - 结论：登船口 G03 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用
7. [事件#2 t3] 登船口 `G03` 的 `G03.vip_ramp`（VIP 专用舷梯）状态=`mutex_conflict`；链路：G03.vip_ramp[mutex_conflict/MUTEX_PRIORITY_TIE]
    - 结论：登船口 G03 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用
8. [事件#3 t4] 登船口 `G01` 的 `G01.gangway`（固定旅客跳板）状态=`blocked`；链路：G01.gangway[blocked/PREREQUISITE_NOT_ENABLED](DEP-0016) → G01.barrier[ineligible/AUTH_REVOKED]
    - 结论：登船口 G01 授权未生效，挡杆/前置链路未启用，接桥被阻挡
9. [事件#3 t4] 登船口 `G02` 的 `G02.gangway`（侧舷口跳板）状态=`blocked`；链路：G02.gangway[blocked/PREREQUISITE_NOT_ENABLED](DEP-0023) → C03.door[disabled_defect/MISSING_PREREQUISITE](DEP-0008) → C03.seal_sensor[disabled_defect/MISSING_PREREQUISITE]
    - 结论：登船口 G02 的接桥表现悬空：依赖链存在缺失前置组件，断裂边已归因
10. [事件#3 t4] 登船口 `G03` 的 `G03.vip_gangway`（VIP 专用跳板）状态=`mutex_conflict`；链路：G03.vip_gangway[mutex_conflict/MUTEX_PRIORITY_TIE]
    - 结论：登船口 G03 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用
11. [事件#3 t4] 登船口 `G03` 的 `G03.vip_ramp`（VIP 专用舷梯）状态=`mutex_conflict`；链路：G03.vip_ramp[mutex_conflict/MUTEX_PRIORITY_TIE]
    - 结论：登船口 G03 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用
12. [事件#6 t7] 登船口 `G02` 的 `G02.ramp`（侧舷口舷梯）状态=`blocked`；链路：G02.ramp[blocked/PREREQUISITE_NOT_ENABLED](DEP-0025) → C02.door[disabled_defect/CYCLE_DEPENDENCY] → C02.lock[disabled_defect/CYCLE_DEPENDENCY]
    - 结论：登船口 G02 的接桥表现无法放下：依赖链命中循环依赖，环内组件已降级禁用

## 4. 互斥规则裁决结果

| 时刻 | 互斥组 | 实体 | 规则 | 候选（优先级/代价/资格） | 裁决 |
| --- | --- | --- | --- | --- | --- |
| t1/#0 | G01.bridge | G01 | priority | G01.gangway(P10,cost6,候选), G01.ramp(P8,cost4,不满足:TIDE_MISMATCH), G01.temp_bridge(P3,cost2,候选) | 优先级裁决 → 胜出 `G01.gangway` |
| t2/#1 | G01.bridge | G01 | priority | G01.gangway(P10,cost6,不满足:TIDE_MISMATCH), G01.ramp(P8,cost4,候选), G01.temp_bridge(P3,cost2,候选) | 优先级裁决 → 胜出 `G01.ramp` |
| t2/#1 | G02.bridge | G02 | priority | G02.ramp(P6,cost3,候选), G02.gangway(P7,cost5,不满足:TIDE_MISMATCH) | 单一候选 → 启用 `G02.ramp` |
| t2/#1 | G03.vip_bridge | G03 | priority | G03.vip_gangway(P7,cost6,候选), G03.vip_ramp(P7,cost5,候选) | **E_CONFLICT** 冲突: G03.vip_gangway, G03.vip_ramp |
| t3/#2 | G01.bridge | G01 | priority | G01.gangway(P10,cost6,不满足:TIDE_MISMATCH), G01.ramp(P8,cost4,候选), G01.temp_bridge(P3,cost2,候选) | 优先级裁决 → 胜出 `G01.ramp` |
| t3/#2 | G02.bridge | G02 | priority | G02.ramp(P6,cost3,候选), G02.gangway(P7,cost5,不满足:TIDE_MISMATCH) | 单一候选 → 启用 `G02.ramp` |
| t3/#2 | G03.vip_bridge | G03 | priority | G03.vip_gangway(P7,cost6,候选), G03.vip_ramp(P7,cost5,候选) | **E_CONFLICT** 冲突: G03.vip_gangway, G03.vip_ramp |
| t4/#3 | G01.bridge | G01 | priority | G01.gangway(P10,cost6,候选), G01.ramp(P8,cost4,不满足:TIDE_MISMATCH), G01.temp_bridge(P3,cost2,候选) | 优先级裁决 → 胜出 `G01.gangway` |
| t4/#3 | G02.bridge | G02 | priority | G02.ramp(P6,cost3,不满足:TIDE_MISMATCH), G02.gangway(P7,cost5,候选) | 单一候选 → 启用 `G02.gangway` |
| t4/#3 | G03.vip_bridge | G03 | priority | G03.vip_gangway(P7,cost6,候选), G03.vip_ramp(P7,cost5,候选) | **E_CONFLICT** 冲突: G03.vip_gangway, G03.vip_ramp |
| t5/#4 | G01.bridge | G01 | priority | G01.gangway(P10,cost6,候选), G01.ramp(P8,cost4,不满足:TIDE_MISMATCH), G01.temp_bridge(P3,cost2,候选) | 优先级裁决 → 胜出 `G01.gangway` |
| t7/#6 | G02.bridge | G02 | priority | G02.ramp(P6,cost3,候选), G02.gangway(P7,cost5,不满足:TIDE_MISMATCH) | 单一候选 → 启用 `G02.ramp` |

## 5. 逐时刻实体组件启用序列快照

### t0（初始基线）初始基线（事件发生前，所有切换关闭、授权收回）

当前上下文：潮位 中潮（121cm）；授权 G01=否, G02=否, G03=否；切换 C01=关, C02=关, C03=关, C04=关, G01=关, G02=关, G03=关

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.tide_sensor → G02.tide_sensor → C01.camera → C04.camera → G01.camera → G02.camera → C02.camera → G03.camera`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C01.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C02 2号客舱·海景舱** 启用序列：C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C04.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G01 1号登船口·主栈桥口** 启用序列：G01.tide_sensor(cost1) → G01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.temp_bridge | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G03 3号登船口·VIP专用口** 启用序列：G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |

### t1（事件序号 0）首班靠泊：高潮位，G01 授权并切换 C01/G01

当前上下文：潮位 高潮（209cm）；授权 G01=是, G02=否, G03=否；切换 C01=开, C02=关, C03=关, C04=关, G01=开, G02=关, G03=关

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.reader → G01.tide_sensor → G02.tide_sensor → C01.camera → C01.panel → C01.lock → C04.camera → G01.camera → G02.camera → C02.camera → G03.camera → C01.door → C01.indicator → G01.barrier → G01.signal → G01.gangway`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2) → C01.panel(cost2) → C01.lock(cost1) → C01.door(cost5) → C01.indicator(cost1)
- **C02 2号客舱·海景舱** 启用序列：C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C04.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G01 1号登船口·主栈桥口** 启用序列：G01.reader(cost1) → G01.tide_sensor(cost1) → G01.camera(cost2) → G01.barrier(cost5) → G01.signal(cost1) → G01.gangway(cost6)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.ramp | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G01.temp_bridge | mutex_suppressed（互斥裁决落败抑制） | MUTEX_LOWER_PRIORITY | ；互斥组 G01.bridge；胜出 G01.gangway |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G03 3号登船口·VIP专用口** 启用序列：G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |

### t2（事件序号 1）同刻多实体切换：低潮下 G02/G03 与 C02/C03/C04 同时切换并授权

当前上下文：潮位 低潮（25cm）；授权 G01=是, G02=是, G03=是；切换 C01=开, C02=开, C03=开, C04=开, G01=开, G02=开, G03=开

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.reader → G01.tide_sensor → G02.tide_sensor → C01.camera → C01.panel → C01.lock → C04.camera → C04.panel → G01.camera → G02.camera → G02.reader → G03.reader → C02.panel → C04.lock → G02.barrier → G02.signal → C02.camera → C03.panel → C03.lock → G03.camera → C01.door → C01.indicator → G01.barrier → G01.signal → G01.ramp → G03.barrier → G03.signal → C04.door → C04.indicator`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2) → C01.panel(cost2) → C01.lock(cost1) → C01.door(cost5) → C01.indicator(cost1)
- **C02 2号客舱·海景舱** 启用序列：C02.panel(cost3) → C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
| C02.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0005（C02.door→C02.indicator） |
| C02.lock | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1) → C03.panel(cost4) → C03.lock(cost3)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | disabled_defect（依赖缺陷降级禁用） | MISSING_PREREQUISITE | ；边 DEP-0008 |
| C03.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0009（C03.door→C03.indicator） |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2) → C04.panel(cost2) → C04.lock(cost3) → C04.door(cost6) → C04.indicator(cost1)
- **G01 1号登船口·主栈桥口** 启用序列：G01.reader(cost1) → G01.tide_sensor(cost1) → G01.camera(cost2) → G01.barrier(cost5) → G01.signal(cost1) → G01.ramp(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.gangway | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G01.temp_bridge | mutex_suppressed（互斥裁决落败抑制） | MUTEX_LOWER_PRIORITY | ；互斥组 G01.bridge；胜出 G01.ramp |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2) → G02.reader(cost2) → G02.barrier(cost3) → G02.signal(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.gangway | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G02.ramp | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0025（C02.door→G02.ramp） |
- **G03 3号登船口·VIP专用口** 启用序列：G03.reader(cost2) → G03.camera(cost4) → G03.barrier(cost5) → G03.signal(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.vip_gangway | mutex_conflict（互斥无法裁决(E_CONFLICT)） | MUTEX_PRIORITY_TIE | ；互斥组 G03.vip_bridge |
| G03.vip_ramp | mutex_conflict（互斥无法裁决(E_CONFLICT)） | MUTEX_PRIORITY_TIE | ；互斥组 G03.vip_bridge |

### t3（事件序号 2）授权撤销：G01、G03 登船口授权同时收回

当前上下文：潮位 低潮（25cm）；授权 G01=否, G02=是, G03=否；切换 C01=开, C02=开, C03=开, C04=开, G01=开, G02=开, G03=开

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.reader → G01.tide_sensor → G02.tide_sensor → C01.camera → C01.panel → C01.lock → C04.camera → C04.panel → G01.camera → G02.camera → G02.reader → G03.reader → C02.panel → C04.lock → G02.barrier → G02.signal → C02.camera → C03.panel → C03.lock → G03.camera → C01.door → C01.indicator → C04.door → C04.indicator`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2) → C01.panel(cost2) → C01.lock(cost1) → C01.door(cost5) → C01.indicator(cost1)
- **C02 2号客舱·海景舱** 启用序列：C02.panel(cost3) → C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
| C02.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0005（C02.door→C02.indicator） |
| C02.lock | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1) → C03.panel(cost4) → C03.lock(cost3)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | disabled_defect（依赖缺陷降级禁用） | MISSING_PREREQUISITE | ；边 DEP-0008 |
| C03.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0009（C03.door→C03.indicator） |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2) → C04.panel(cost2) → C04.lock(cost3) → C04.door(cost6) → C04.indicator(cost1)
- **G01 1号登船口·主栈桥口** 启用序列：G01.reader(cost1) → G01.tide_sensor(cost1) → G01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.barrier | ineligible（当前时刻不满足激活条件） | AUTH_REVOKED |  |
| G01.gangway | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G01.ramp | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0018（G01.barrier→G01.ramp） |
| G01.signal | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0019（G01.barrier→G01.signal） |
| G01.temp_bridge | mutex_suppressed（互斥裁决落败抑制） | MUTEX_LOWER_PRIORITY | ；互斥组 G01.bridge；胜出 G01.ramp |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2) → G02.reader(cost2) → G02.barrier(cost3) → G02.signal(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.gangway | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G02.ramp | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0025（C02.door→G02.ramp） |
- **G03 3号登船口·VIP专用口** 启用序列：G03.reader(cost2) → G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | AUTH_REVOKED |  |
| G03.signal | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0029（G03.barrier→G03.signal） |
| G03.vip_gangway | mutex_conflict（互斥无法裁决(E_CONFLICT)） | MUTEX_PRIORITY_TIE | ；互斥组 G03.vip_bridge |
| G03.vip_ramp | mutex_conflict（互斥无法裁决(E_CONFLICT)） | MUTEX_PRIORITY_TIE | ；互斥组 G03.vip_bridge |

### t4（事件序号 3）潮位转高：G02 跳板分支激活，缺失前置断裂暴露

当前上下文：潮位 高潮（209cm）；授权 G01=否, G02=是, G03=否；切换 C01=开, C02=开, C03=开, C04=开, G01=开, G02=开, G03=开

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.reader → G01.tide_sensor → G02.tide_sensor → C01.camera → C01.panel → C01.lock → C04.camera → C04.panel → G01.camera → G02.camera → G02.reader → G03.reader → C02.panel → C04.lock → G02.barrier → G02.signal → C02.camera → C03.panel → C03.lock → G03.camera → C01.door → C01.indicator → C04.door → C04.indicator`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2) → C01.panel(cost2) → C01.lock(cost1) → C01.door(cost5) → C01.indicator(cost1)
- **C02 2号客舱·海景舱** 启用序列：C02.panel(cost3) → C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
| C02.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0005（C02.door→C02.indicator） |
| C02.lock | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1) → C03.panel(cost4) → C03.lock(cost3)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | disabled_defect（依赖缺陷降级禁用） | MISSING_PREREQUISITE | ；边 DEP-0008 |
| C03.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0009（C03.door→C03.indicator） |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2) → C04.panel(cost2) → C04.lock(cost3) → C04.door(cost6) → C04.indicator(cost1)
- **G01 1号登船口·主栈桥口** 启用序列：G01.reader(cost1) → G01.tide_sensor(cost1) → G01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.barrier | ineligible（当前时刻不满足激活条件） | AUTH_REVOKED |  |
| G01.gangway | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0016（G01.barrier→G01.gangway） |
| G01.ramp | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G01.signal | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0019（G01.barrier→G01.signal） |
| G01.temp_bridge | mutex_suppressed（互斥裁决落败抑制） | MUTEX_LOWER_PRIORITY | ；互斥组 G01.bridge；胜出 G01.gangway |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2) → G02.reader(cost2) → G02.barrier(cost3) → G02.signal(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.gangway | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0023（C03.door→G02.gangway） |
| G02.ramp | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
- **G03 3号登船口·VIP专用口** 启用序列：G03.reader(cost2) → G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | AUTH_REVOKED |  |
| G03.signal | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0029（G03.barrier→G03.signal） |
| G03.vip_gangway | mutex_conflict（互斥无法裁决(E_CONFLICT)） | MUTEX_PRIORITY_TIE | ；互斥组 G03.vip_bridge |
| G03.vip_ramp | mutex_conflict（互斥无法裁决(E_CONFLICT)） | MUTEX_PRIORITY_TIE | ；互斥组 G03.vip_bridge |

### t5（事件序号 4）同刻多实体复位：转中潮，恢复 G01/G03 授权并关停 G02/G03、C02/C04

当前上下文：潮位 中潮（121cm）；授权 G01=是, G02=是, G03=是；切换 C01=开, C02=关, C03=开, C04=关, G01=开, G02=关, G03=关

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.reader → G01.tide_sensor → G02.tide_sensor → C01.camera → C01.panel → C01.lock → C04.camera → G01.camera → G02.camera → C02.camera → C03.panel → C03.lock → G03.camera → C01.door → C01.indicator → G01.barrier → G01.signal → G01.gangway`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2) → C01.panel(cost2) → C01.lock(cost1) → C01.door(cost5) → C01.indicator(cost1)
- **C02 2号客舱·海景舱** 启用序列：C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1) → C03.panel(cost4) → C03.lock(cost3)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | disabled_defect（依赖缺陷降级禁用） | MISSING_PREREQUISITE | ；边 DEP-0008 |
| C03.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0009（C03.door→C03.indicator） |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C04.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G01 1号登船口·主栈桥口** 启用序列：G01.reader(cost1) → G01.tide_sensor(cost1) → G01.camera(cost2) → G01.barrier(cost5) → G01.signal(cost1) → G01.gangway(cost6)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.ramp | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G01.temp_bridge | mutex_suppressed（互斥裁决落败抑制） | MUTEX_LOWER_PRIORITY | ；互斥组 G01.bridge；胜出 G01.gangway |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G03 3号登船口·VIP专用口** 启用序列：G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |

### t6（事件序号 5）收班：转低潮，关停 C01/G01 并撤销 G01 授权

当前上下文：潮位 低潮（25cm）；授权 G01=否, G02=是, G03=是；切换 C01=关, C02=关, C03=开, C04=关, G01=关, G02=关, G03=关

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.tide_sensor → G02.tide_sensor → C01.camera → C04.camera → G01.camera → G02.camera → C02.camera → C03.panel → C03.lock → G03.camera`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C01.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C02 2号客舱·海景舱** 启用序列：C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1) → C03.panel(cost4) → C03.lock(cost3)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | disabled_defect（依赖缺陷降级禁用） | MISSING_PREREQUISITE | ；边 DEP-0008 |
| C03.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0009（C03.door→C03.indicator） |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C04.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G01 1号登船口·主栈桥口** 启用序列：G01.tide_sensor(cost1) → G01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.temp_bridge | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G03 3号登船口·VIP专用口** 启用序列：G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |

### t7（事件序号 6）复查复算：低潮下重新切换 C02/G02，循环依赖阻挡舷梯

当前上下文：潮位 低潮（25cm）；授权 G01=否, G02=是, G03=是；切换 C01=关, C02=开, C03=开, C04=关, G01=关, G02=开, G03=关

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.tide_sensor → G02.tide_sensor → C01.camera → C04.camera → G01.camera → G02.camera → G02.reader → C02.panel → G02.barrier → G02.signal → C02.camera → C03.panel → C03.lock → G03.camera`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C01.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C02 2号客舱·海景舱** 启用序列：C02.panel(cost3) → C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
| C02.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0005（C02.door→C02.indicator） |
| C02.lock | disabled_defect（依赖缺陷降级禁用） | CYCLE_DEPENDENCY |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1) → C03.panel(cost4) → C03.lock(cost3)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | disabled_defect（依赖缺陷降级禁用） | MISSING_PREREQUISITE | ；边 DEP-0008 |
| C03.indicator | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0009（C03.door→C03.indicator） |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C04.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G01 1号登船口·主栈桥口** 启用序列：G01.tide_sensor(cost1) → G01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.temp_bridge | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2) → G02.reader(cost2) → G02.barrier(cost3) → G02.signal(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.gangway | ineligible（当前时刻不满足激活条件） | TIDE_MISMATCH |  |
| G02.ramp | blocked（前置未启用而被阻挡） | PREREQUISITE_NOT_ENABLED | ；边 DEP-0025（C02.door→G02.ramp） |
- **G03 3号登船口·VIP专用口** 启用序列：G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |

### t8（事件序号 7）全部复位：中潮，所有切换关闭、授权收回

当前上下文：潮位 中潮（121cm）；授权 G01=否, G02=否, G03=否；切换 C01=关, C02=关, C03=关, C04=关, G01=关, G02=关, G03=关

全局启用顺序（跨实体拓扑+代价）：`C03.camera → G01.tide_sensor → G02.tide_sensor → C01.camera → C04.camera → G01.camera → G02.camera → C02.camera → G03.camera`

- **C01 1号客舱·阳光舱** 启用序列：C01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C01.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C01.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C02 2号客舱·海景舱** 启用序列：C02.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C02.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C02.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C03 3号客舱·标准舱** 启用序列：C03.camera(cost1)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C03.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C03.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **C04 4号客舱·VIP贵宾舱** 启用序列：C04.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| C04.door | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.indicator | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.lock | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| C04.panel | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G01 1号登船口·主栈桥口** 启用序列：G01.tide_sensor(cost1) → G01.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G01.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G01.temp_bridge | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G02 2号登船口·侧舷口** 启用序列：G02.tide_sensor(cost1) → G02.camera(cost2)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G02.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G02.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
- **G03 3号登船口·VIP专用口** 启用序列：G03.camera(cost4)

| 组件 | 状态 | 原因码 | 降级/阻挡依据 |
| --- | --- | --- | --- |
| G03.barrier | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.reader | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.signal | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_gangway | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |
| G03.vip_ramp | ineligible（当前时刻不满足激活条件） | SWITCH_OFF |  |

## 6. 依赖闭包增量重算与全量比对

比对结论：**完全一致**；首个差异：`None`

| 事件序号 | 事件 | 闭包受影响实体（重算） | 重算实体数 | 沿用实体数 | 闭包组件数 |
| --- | --- | --- | --- | --- | --- |
| 0 | 首班靠泊：高潮位，G01 授权并切换 C01/G01 | C01, G01, G02, G03 | 4 | 3 | 17 |
| 1 | 同刻多实体切换：低潮下 G02/G03 与 C02/C03/C04 同时切换并授权 | C02, C03, C04, G01, G02, G03 | 6 | 1 | 31 |
| 2 | 授权撤销：G01、G03 登船口授权同时收回 | G01, G03 | 2 | 5 | 9 |
| 3 | 潮位转高：G02 跳板分支激活，缺失前置断裂暴露 | G01, G02, G03 | 3 | 4 | 7 |
| 4 | 同刻多实体复位：转中潮，恢复 G01/G03 授权并关停 G02/G03、C02/C04 | C02, C04, G01, G02, G03 | 5 | 2 | 28 |
| 5 | 收班：转低潮，关停 C01/G01 并撤销 G01 授权 | C01, G01, G02, G03 | 4 | 3 | 17 |
| 6 | 复查复算：低潮下重新切换 C02/G02，循环依赖阻挡舷梯 | C02, G02 | 2 | 5 | 12 |
| 7 | 全部复位：中潮，所有切换关闭、授权收回 | C02, C03, C04, G01, G02, G03 | 6 | 1 | 31 |

## 7. 持久化轮次与版本变化

- 上一轮：`round_0001`；本轮：`round_0002`
- 内容指纹变化：`8060a6ff82a9` → `8060a6ff82a9`
- 重复运行同一固定种子：**所有实体在所有时刻的启用序列均未改变**。

## 8. 输出文件

- `data/sample_seed_{seed}.json`：固定种子生成的输入样本。
- `snapshots/rounds/<轮次>/`：每轮的装配映射、边清单、图诊断、快照、归因、增量比对、版本差异与报告。
- `diagnostics/diagnostic_report.md`：本报告最新版；`diagnostics/by_entity/<实体>.md`：逐实体诊断视图。
- `python3 run.py verify`：两次隔离运行哈希比对 + 验收测试。

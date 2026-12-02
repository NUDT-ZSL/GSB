# 港口夜间缆绳报警 · 跨区作业演练编排报告

- 固定种子：`20261203`；逻辑时刻步长：`1`；时间单位：逻辑时刻 tick
- 依赖图：6 个服务、8 条边、3 个泊位、6 类作业状态
- 参考核对：✅ 主流程与独立参考推进器逐事件、逐时刻、逐服务完全一致（核对事件 10 个、时刻 22 个、服务 6 个；时刻差异 0）
- 输入文件 SHA256：`695f204eaaec5b7b…` / `860edd623fac8b2d…` / `012ed41b76c34407…`

## 1. 输入校验与可识别性诊断

依赖登记表与窗口约束全部通过校验：引用服务均存在、窗口非零长且起止有序，拒绝清单为空。

不可识别引用诊断（仅中止对应事件，其余事件照常推进）：

| 事件标识 | 时刻 | 不可识别引用 | 处置 |
| --- | --- | --- | --- |
| `EVT-DIAG-01` | 15 | berth_id=B99 | abort_this_event_only |
| `EVT-DIAG-02` | 16 | state_id=S_GHOST_STATE | abort_this_event_only |

## 2. 各时刻受影响服务集合与不可用服务链

事件处理顺序：同一时刻先 `state_switch` 后 `recovery`，同类型按事件标识字典序。

| 序 | 事件 | 时刻 | 类型 | 受影响服务数 | 受影响集合 |
| --- | --- | --- | --- | --- | --- |
| 1 | `EVT-ST-01` | 3 | state_switch | 0 | （无） |
| 2 | `EVT-ALM-01` | 4 | cable_alarm | 1 | cable_monitor |
| 3 | `EVT-ST-02` | 5 | state_switch | 1 | cable_monitor |
| 4 | `EVT-ST-10` | 10 | state_switch | 6 | berth_plan、cable_monitor、crane_dispatch、loading_instruction、shore_power、vessel_track |
| 5 | `EVT-ST-05` | 12 | state_switch | 6 | berth_plan、cable_monitor、crane_dispatch、loading_instruction、shore_power、vessel_track |
| 6 | `EVT-RCV-01` | 12 | recovery | 5 | berth_plan、crane_dispatch、loading_instruction、shore_power、vessel_track |
| 7 | `EVT-RCV-02` | 13 | recovery | 0 | （无） |
| 8 | `EVT-ALM-03` | 18 | cable_alarm | 1 | cable_monitor |
| 9 | `EVT-ST-20` | 20 | state_switch | 2 | berth_plan、cable_monitor |
| 10 | `EVT-RCV-03` | 24 | recovery | 0 | （无） |

关键不可用服务链（以直接失能服务为根的活跃依赖链）：

- `EVT-ALM-01` @t=4：`cable_monitor`
- `EVT-ST-02` @t=5：`cable_monitor`
- `EVT-ST-10` @t=10：`cable_monitor`；`vessel_track`；`cable_monitor → berth_plan`；`cable_monitor → loading_instruction`；`cable_monitor → berth_plan → crane_dispatch`；`cable_monitor → berth_plan → loading_instruction`
- `EVT-ST-05` @t=12：`cable_monitor`；`vessel_track`；`cable_monitor → berth_plan`；`cable_monitor → loading_instruction`；`vessel_track → berth_plan`；`cable_monitor → berth_plan → crane_dispatch`
- `EVT-RCV-01` @t=12：`vessel_track`；`vessel_track → berth_plan`；`vessel_track → berth_plan → crane_dispatch`；`vessel_track → berth_plan → loading_instruction`；`vessel_track → berth_plan → shore_power`；`vessel_track → berth_plan → loading_instruction → crane_dispatch`
- `EVT-ALM-03` @t=18：`cable_monitor`
- `EVT-ST-20` @t=20：`cable_monitor`；`cable_monitor → berth_plan`

## 3. 失能区间合并表

受影响区间合并后的总跨度（停摆时长原始量）：**49 个逻辑时刻**。

| 服务 | 区域 | 等级 | 合并区间（首次波及 → 末次恢复） | 区间总跨度 |
| --- | --- | --- | --- | --- |
| 缆绳张力监测（`cable_monitor`） | mooring | P1 | [4 → 12]（跨度 8）；[18 → 24]（跨度 6） | 14 |
| 泊位计划（`berth_plan`） | berth | P1 | [6 → 13]（跨度 7）；[20 → 24]（跨度 4） | 11 |
| 船舶轨迹汇总（`vessel_track`） | track | P2 | [10 → 13]（跨度 3） | 3 |
| 装卸指令（`loading_instruction`） | cargo | P1 | [7 → 13]（跨度 6）；[21 → 24]（跨度 3） | 9 |
| 岸桥调度（`crane_dispatch`） | cargo | P2 | [8 → 13]（跨度 5）；[22 → 24]（跨度 2） | 7 |
| 岸电协同（`shore_power`） | utility | P3 | [9 → 13]（跨度 4）；[23 → 24]（跨度 1） | 5 |

## 4. 边界样本判定

边界策略：`closed_inclusive`——窗口为闭区间，恰好落在开始/结束时刻不算越窗。

| 判定编号 | 来源 | 服务 | 时刻 | 位置 | 结论 | 理由 |
| --- | --- | --- | --- | --- | --- | --- |
| `BND-END-BP` | declared_boundary_sample | `berth_plan` | 26 | window_end | inside_at_end_boundary | 时刻 26 恰好等于窗口结束时刻 26；按 window_policy.boundary=closed_inclusive，闭区间 [10,26] 包含端点，因此不算越窗（越窗结束要求 t > 26） |
| `BND-OUT-SP` | declared_boundary_sample | `shore_power` | 22 | outside_end | out_of_window_end | 时刻 22 > 窗口终点 21；闭区间策略下越出结束边界 1 个逻辑时刻，判定为越窗结束 |
| `BND-START-CM` | declared_boundary_sample | `cable_monitor` | 8 | window_start | inside_at_start_boundary | 时刻 8 恰好等于窗口开始时刻 8；按 window_policy.boundary=closed_inclusive，闭区间 [8,22] 包含端点，因此不算越窗（越窗开始要求 t < 8） |
| `BOUND-ALPHA-S01` | candidate_step_requested_time | `cable_monitor` | 8 | window_start | inside_at_start_boundary | 时刻 8 恰好等于窗口开始时刻 8；按 window_policy.boundary=closed_inclusive，闭区间 [8,22] 包含端点，因此不算越窗（越窗开始要求 t < 8） |
| `BOUND-ALPHA-S07` | candidate_step_requested_time | `crane_dispatch` | 33 | outside_end | out_of_window_end | 时刻 33 > 窗口终点 30；闭区间策略下越出结束边界 3 个逻辑时刻，判定为越窗结束 |
| `BOUND-ALPHA-S08` | candidate_step_requested_time | `shore_power` | 5 | outside_start | out_of_window_start | 时刻 5 < 窗口起点 9；闭区间策略下越出开始边界 4 个逻辑时刻，判定为越窗开始 |
| `BOUND-BETA-S01` | candidate_step_requested_time | `berth_plan` | 26 | window_end | inside_at_end_boundary | 时刻 26 恰好等于窗口结束时刻 26；按 window_policy.boundary=closed_inclusive，闭区间 [10,26] 包含端点，因此不算越窗（越窗结束要求 t > 26） |
| `BOUND-BETA-S06` | candidate_step_requested_time | `loading_instruction` | 10 | outside_start | out_of_window_start | 时刻 10 < 窗口起点 12；闭区间策略下越出开始边界 2 个逻辑时刻，判定为越窗开始 |

## 5. 演练步骤时间线（窗口约束求解后）

### 候选组 alpha · 全链路覆盖·依赖顺推

求解可行性：✅ 可行，求解后四类冲突残余为 0；窗口中心命中 5/8；相对候选请求时刻调整 7 步。

| 时序 | 建议序 | 步骤# | 步骤标识 | 服务 | 相位 | 请求时刻 | 求解时刻 | 窗口 | 中心 | 命中中心 | 窗口标注 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 4 | 5 | `ALPHA-VT-INJ` | 船舶轨迹汇总 | inject | 13 | **13** | [6,20] | 13 | 是 | center |
| 2 | 1 | 1 | `ALPHA-CM-INJ` | 缆绳张力监测 | inject | 8 | **15** | [8,22] | 15 | 是 | center |
| 3 | 2 | 2 | `ALPHA-CM-VER` | 缆绳张力监测 | verify | 9 | **18** | [8,22] | 15 | 否 | inside |
| 4 | 5 | 4 | `ALPHA-BP-INJ` | 泊位计划 | inject | 22 | **18** | [10,26] | 18 | 是 | center |
| 5 | 8 | 8 | `ALPHA-SP-INJ` | 岸电协同 | inject | 5 | **18** | [9,21] | 15 | 否 | inside |
| 6 | 6 | 6 | `ALPHA-LI-INJ` | 装卸指令 | inject | 13 | **20** | [12,28] | 20 | 是 | center |
| 7 | 3 | 3 | `ALPHA-CM-RES` | 缆绳张力监测 | restore | 16 | **22** | [8,22] | 15 | 否 | window_end |
| 8 | 7 | 7 | `ALPHA-CD-INJ` | 岸桥调度 | inject | 33 | **22** | [14,30] | 22 | 是 | center |

建议先后顺序（拓扑求解）：#1(cable_monitor) → #2(cable_monitor) → #3(cable_monitor) → #5(vessel_track) → #4(berth_plan) → #6(loading_instruction) → #7(crane_dispatch) → #8(shore_power)

### 候选组 beta · 高等级聚焦·分级注入

求解可行性：✅ 可行，求解后四类冲突残余为 0；窗口中心命中 4/8；相对候选请求时刻调整 7 步。

| 时序 | 建议序 | 步骤# | 步骤标识 | 服务 | 相位 | 请求时刻 | 求解时刻 | 窗口 | 中心 | 命中中心 | 窗口标注 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 1 | 2 | `BETA-CM-INJ` | 缆绳张力监测 | inject | 18 | **15** | [8,22] | 15 | 是 | center |
| 2 | 2 | 1 | `BETA-BP-INJ` | 泊位计划 | inject | 26 | **18** | [10,26] | 18 | 是 | center |
| 3 | 3 | 3 | `BETA-CM-VER` | 缆绳张力监测 | verify | 15 | **18** | [8,22] | 15 | 否 | inside |
| 4 | 4 | 4 | `BETA-CM-RES` | 缆绳张力监测 | restore | 12 | **20** | [8,22] | 15 | 否 | inside |
| 5 | 5 | 5 | `BETA-LI-INJ` | 装卸指令 | inject | 20 | **20** | [12,28] | 20 | 是 | center |
| 6 | 7 | 7 | `BETA-CD-INJ` | 岸桥调度 | inject | 24 | **22** | [14,30] | 22 | 是 | center |
| 7 | 6 | 6 | `BETA-LI-VER` | 装卸指令 | verify | 10 | **23** | [12,28] | 20 | 否 | inside |
| 8 | 8 | 8 | `BETA-CD-VER` | 岸桥调度 | verify | 25 | **26** | [14,30] | 22 | 否 | inside |

建议先后顺序（拓扑求解）：#2(cable_monitor) → #1(berth_plan) → #3(cable_monitor) → #4(cable_monitor) → #5(loading_instruction) → #6(loading_instruction) → #7(crane_dispatch) → #8(crane_dispatch)

## 6. 冲突清单与调整建议（原始候选序列）

### 候选组 alpha（5 项冲突）

| 冲突编号 | 类型 | 步骤 | 涉及服务 | 越界/重叠量(tick) | 说明 | 建议 |
| --- | --- | --- | --- | --- | --- | --- |
| `ALPHA-C001` | 窗口内步骤重叠 | #1、#2 | cable_monitor | 2 | 同服务 cable_monitor 的步骤#1（ALPHA-CM-INJ，区间 [8,11)）与步骤#2（ALPHA-CM-VER，区间 [9,13)）重叠 2 个逻辑时刻 | 按登记相位先后将#2顺延到#1动作结束之后（>= 11），或缩短其中一个步骤的占用时长 |
| `ALPHA-C002` | 依赖边逆序 | #4、#6 | berth_plan、loading_instruction | 9 | 依赖边 E_BP_LI（berth_plan → loading_instruction，阈值 1） 要求步骤#4（ALPHA-BP-INJ，berth_plan，时刻 22）不晚于步骤#6（ALPHA-LI-INJ，loading_instruction，时刻 13），实际逆序 9 个逻辑时刻 | 按建议拓扑顺序先执行 #4 再执行 #6，并将 #6 的切换时刻顺延至 >= 22 |
| `ALPHA-C003` | 依赖边逆序 | #4、#8 | berth_plan、shore_power | 17 | 依赖边 E_BP_SP（berth_plan → shore_power，阈值 3） 要求步骤#4（ALPHA-BP-INJ，berth_plan，时刻 22）不晚于步骤#8（ALPHA-SP-INJ，shore_power，时刻 5），实际逆序 17 个逻辑时刻 | 按建议拓扑顺序先执行 #4 再执行 #8，并将 #8 的切换时刻顺延至 >= 22 |
| `ALPHA-C004` | 越窗结束 | #7 | crane_dispatch | 3 | 步骤#7（ALPHA-CD-INJ，crane_dispatch）请求时刻 33 晚于窗口终点 30，越窗结束 3 个逻辑时刻 | 将步骤#7的切换时刻左移到窗口 [14,30] 内，建议取窗口中心 22 |
| `ALPHA-C005` | 越窗开始 | #8 | shore_power | 4 | 步骤#8（ALPHA-SP-INJ，shore_power）请求时刻 5 早于窗口起点 9，越窗开始 4 个逻辑时刻 | 将步骤#8的切换时刻右移到窗口 [9,21] 内，建议取窗口中心 15 |

求解器实际挪动：
- 步骤#1 `ALPHA-CM-INJ`（cable_monitor）：8 → 15（Δ=+7，center_anchor）
- 步骤#2 `ALPHA-CM-VER`（cable_monitor）：9 → 18（Δ=+9，precedence_propagate）
- 步骤#3 `ALPHA-CM-RES`（cable_monitor）：16 → 22（Δ=+6，precedence_propagate）
- 步骤#4 `ALPHA-BP-INJ`（berth_plan）：22 → 18（Δ=-4，center_anchor）
- 步骤#6 `ALPHA-LI-INJ`（loading_instruction）：13 → 20（Δ=+7，center_anchor）
- 步骤#7 `ALPHA-CD-INJ`（crane_dispatch）：33 → 22（Δ=-11，center_anchor）
- 步骤#8 `ALPHA-SP-INJ`（shore_power）：5 → 18（Δ=+13，precedence_propagate）

### 候选组 beta（7 项冲突）

| 冲突编号 | 类型 | 步骤 | 涉及服务 | 越界/重叠量(tick) | 说明 | 建议 |
| --- | --- | --- | --- | --- | --- | --- |
| `BETA-C001` | 依赖边逆序 | #1、#7 | berth_plan、crane_dispatch | 2 | 依赖边 E_BP_CD（berth_plan → crane_dispatch，阈值 2） 要求步骤#1（BETA-BP-INJ，berth_plan，时刻 26）不晚于步骤#7（BETA-CD-INJ，crane_dispatch，时刻 24），实际逆序 2 个逻辑时刻 | 按建议拓扑顺序先执行 #1 再执行 #7，并将 #7 的切换时刻顺延至 >= 26 |
| `BETA-C002` | 依赖边逆序 | #1、#5 | berth_plan、loading_instruction | 6 | 依赖边 E_BP_LI（berth_plan → loading_instruction，阈值 1） 要求步骤#1（BETA-BP-INJ，berth_plan，时刻 26）不晚于步骤#5（BETA-LI-INJ，loading_instruction，时刻 20），实际逆序 6 个逻辑时刻 | 按建议拓扑顺序先执行 #1 再执行 #5，并将 #5 的切换时刻顺延至 >= 26 |
| `BETA-C003` | 依赖边逆序 | #2、#3 | cable_monitor | 3 | 登记表声明的同服务相位先后 cable_monitor: inject -> verify 要求步骤#2（BETA-CM-INJ，cable_monitor，时刻 18）不晚于步骤#3（BETA-CM-VER，cable_monitor，时刻 15），实际逆序 3 个逻辑时刻 | 按建议拓扑顺序先执行 #2 再执行 #3，并将 #3 的切换时刻顺延至 >= 18 + 3（相位占用间隔） |
| `BETA-C004` | 依赖边逆序 | #3、#4 | cable_monitor | 3 | 登记表声明的同服务相位先后 cable_monitor: verify -> restore 要求步骤#3（BETA-CM-VER，cable_monitor，时刻 15）不晚于步骤#4（BETA-CM-RES，cable_monitor，时刻 12），实际逆序 3 个逻辑时刻 | 按建议拓扑顺序先执行 #3 再执行 #4，并将 #4 的切换时刻顺延至 >= 15 + 2（相位占用间隔） |
| `BETA-C005` | 依赖边逆序 | #5、#6 | loading_instruction | 10 | 登记表声明的同服务相位先后 loading_instruction: inject -> verify 要求步骤#5（BETA-LI-INJ，loading_instruction，时刻 20）不晚于步骤#6（BETA-LI-VER，loading_instruction，时刻 10），实际逆序 10 个逻辑时刻 | 按建议拓扑顺序先执行 #5 再执行 #6，并将 #6 的切换时刻顺延至 >= 20 + 3（相位占用间隔） |
| `BETA-C006` | 越窗开始 | #6 | loading_instruction | 2 | 步骤#6（BETA-LI-VER，loading_instruction）请求时刻 10 早于窗口起点 12，越窗开始 2 个逻辑时刻 | 将步骤#6的切换时刻右移到窗口 [12,28] 内，建议取窗口中心 20 |
| `BETA-C007` | 窗口内步骤重叠 | #7、#8 | crane_dispatch | 3 | 同服务 crane_dispatch 的步骤#7（BETA-CD-INJ，区间 [24,28)）与步骤#8（BETA-CD-VER，区间 [25,28)）重叠 3 个逻辑时刻 | 按登记相位先后将#8顺延到#7动作结束之后（>= 28），或缩短其中一个步骤的占用时长 |

求解器实际挪动：
- 步骤#1 `BETA-BP-INJ`（berth_plan）：26 → 18（Δ=-8，center_anchor）
- 步骤#2 `BETA-CM-INJ`（cable_monitor）：18 → 15（Δ=-3，center_anchor）
- 步骤#3 `BETA-CM-VER`（cable_monitor）：15 → 18（Δ=+3，precedence_propagate）
- 步骤#4 `BETA-CM-RES`（cable_monitor）：12 → 20（Δ=+8，precedence_propagate）
- 步骤#6 `BETA-LI-VER`（loading_instruction）：10 → 23（Δ=+13，precedence_propagate）
- 步骤#7 `BETA-CD-INJ`（crane_dispatch）：24 → 22（Δ=-2，center_anchor）
- 步骤#8 `BETA-CD-VER`（crane_dispatch）：25 → 26（Δ=+1，precedence_propagate）

## 7. 方案评分与区域动作优先级

影响范围原始指标：受影响服务 6/6，服务覆盖率 1.0，加权依赖边下游波及率 1.0（可达边：E_CM_BP、E_VT_BP、E_CM_LI、E_BP_LI、E_LI_CD、E_BP_CD、E_BP_SP、E_VT_LI）。

| 候选组 | 停摆得分(权重0.35) | 影响范围得分(权重0.35) | 切换成功率(权重0.30) | 总分 | 原始冲突 | 求解后残余 |
| --- | --- | --- | --- | --- | --- | --- |
| alpha（全链路覆盖·依赖顺推） | 0.1833 | 1.0000 | 0.6250 | **0.6017** | 5 | 0 |
| beta（高等级聚焦·分级注入） | 0.1833 | 1.0000 | 0.5000 | **0.5642** | 7 | 0 |

各区域可执行动作优先级（评分相同按业务等级升序、服务标识升序稳定决出）：

| 优先级 | 动作 | 区域 | 服务 | 等级 | 合并停摆跨度 | 下游边数 | 优先级分 | 计划切换时刻 | 窗口 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ACT-BERTH_PLAN` 在窗口内对 泊位计划 执行故障注入与切换验证 | 泊位作业区 | 泊位计划（`berth_plan`） | P1 | 11 | 3 | 72.0 | t=18 | [10,26] |
| 2 | `ACT-CABLE_MONITOR` 在窗口内对 缆绳张力监测 执行故障注入与切换验证 | 缆绳系泊区 | 缆绳张力监测（`cable_monitor`） | P1 | 14 | 2 | 67.5 | t=15 | [8,22] |
| 3 | `ACT-LOADING_INSTRUCTION` 在窗口内对 装卸指令 执行故障注入与切换验证 | 装卸作业区 | 装卸指令（`loading_instruction`） | P1 | 9 | 1 | 30.0 | t=20 | [12,28] |
| 4 | `ACT-VESSEL_TRACK` 在窗口内对 船舶轨迹汇总 执行故障注入与切换验证 | 船舶航迹区 | 船舶轨迹汇总（`vessel_track`） | P2 | 3 | 2 | 12.0 | t=13 | [6,20] |
| 5 | `ACT-CRANE_DISPATCH` 在窗口内对 岸桥调度 执行故障注入与切换验证 | 装卸作业区 | 岸桥调度（`crane_dispatch`） | P2 | 7 | 0 | 8.0 | t=22 | [14,30] |
| 6 | `ACT-SHORE_POWER` 在窗口内对 岸电协同 执行故障注入与切换验证 | 岸电保障区 | 岸电协同（`shore_power`） | P3 | 5 | 0 | 4.2 | t=18 | [9,21] |

## 8. 两组候选选型（三项构成差值）

- **downtime**：Alpha=0.183333，Beta=0.183333，Δ(Alpha-Beta)=+0.0000；两组候选共用同一次缆绳事件推演的合并区间，停摆总跨度均为 49 个逻辑时刻，停摆得分差值为 +0.0000
- **coverage**：Alpha=1.0，Beta=1.0，Δ(Alpha-Beta)=+0.0000；影响范围来自同一依赖推演：受影响服务 6/6，加权边波及率 1.0；覆盖得分差值为 +0.0000
- **switch_success**：Alpha=0.625，Beta=0.5，Δ(Alpha-Beta)=+0.1250；窗口中心命中：alpha 5/8 =0.625；beta 4/8 =0.500；成功率差值 +0.125，按权重 0.30 折算总分差 +0.0375

**推荐执行：`alpha`**

推荐执行 alpha（全链路覆盖·依赖顺推）：总分 0.6017 高于 beta 的 0.5642，差值 +0.0375；三项构成差值为 停摆 +0.0000、影响范围 +0.0000、切换成功率 +0.125（权重折算 +0.0375）。两组求解后残余冲突均为 0；alpha 的原始冲突 5 项、调整步骤 7 个。

## 9. 输出文件

- `output/validation_report.json`
- `output/identifiability_diagnostics.json`
- `output/affected_sets.json`
- `output/interval_table.json`
- `output/verification_report.json`
- `output/boundary_adjudications.json`
- `output/drill_timeline.json`
- `output/conflicts.json`
- `output/scores.json`
- `output/candidate_comparison.json`
- `output/run_summary.json`
- `output/summary.md`
- `output/run_manifest.json`


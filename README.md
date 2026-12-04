渡轮靠泊前，调度员切换舱室与登船口组件状态，客户端据此决定舱门、跳板、舷梯等表现组件的启用顺序；潮位与登船口授权同时变化时，常出现舱门未开却放下跳板的悬空表现，调度员无法判断是依赖声明缺失、循环依赖还是互斥裁决错误，也无法确定受影响的实体与阻挡登船口。舱室实体清单、组件依赖声明、互斥规则与潮位事件由固定种子生成，需要在本机反复运行核对。

任务环境与准备：
本机准备 Python 3 运行环境，仅使用标准库即可运行。
在空工作区创建程序入口，按固定种子生成舱室实体、组件依赖、互斥规则与潮位事件样本。
准备本地快照与诊断输出目录，确认重复运行产生相同结果。

业务要求：
1. 读取舱室与登船口实体清单、每个实体挂载的表现组件声明及组件间依赖关系，把实体与组件归一为组件依赖有向图，输出实体到组件的装配映射与依赖边清单。
2. 按拓扑序与组件启用代价生成逐时刻组件启用顺序快照，同一实体内的组件序列须稳定可复现，输出每个实体在每一时刻的组件启用序列。
3. 检测依赖图中的循环依赖与缺失前置组件，输出依赖断裂归因，标明断裂边、涉及实体与组件，并将受影响组件降级禁用而不影响其余组件启用。
4. 对同一实体上的互斥组件按互斥规则与优先级裁决，输出冲突裁决结果与最终启用集合，无法裁决时以 E_CONFLICT 业务码报告并列出冲突组件。
5. 潮位或登船口授权变化后，依依赖闭包推导受影响实体集合，仅重算该集合内的组件启用顺序，并与全量重算逐实体逐时刻比对，不一致时定位首个差异实体与事件序号。
6. 以固定种子生成覆盖同刻多实体切换、循环依赖、缺失前置组件与互斥冲突的舱室样本及潮位事件序列，使同一输入重复运行得到完全相同的启用快照与归因。
7. 输出逐实体的组件启用序列与断裂原因诊断视图，使调度员能查看每个被禁用组件对应的依赖边与降级依据，并据此定位悬空表现来源。
8. 把每轮启用快照与断裂归因持久化为本地文件，保留上一轮结果作为增量重算的比对基准，能识别版本变化并判断重算后哪些实体的启用序列发生改变。

验收：
以依赖图真值逐实体核对启用顺序与断裂归因，循环依赖、缺失前置与互斥冲突样本分支判定正确，增量重算与全量重算逐实体组件序列一致。

---

## 实现与运行指南（`ferrydiag`，仅 Python 3 标准库）

### 一键运行

```bash
python3 run.py                # 等价于 python3 run.py run，种子默认 20261205
python3 run.py run --seed 20261205 --root .
python3 run.py verify         # 两次隔离运行比对 17 个核心产物哈希 + 同根两轮版本比对 + 全部验收测试
python3 run.py test           # 运行 tests/test_acceptance.py（12 个用例，含独立预言机逐实体核对）
```

重复执行 `python3 run.py` 会生成 `snapshots/rounds/round_0001/`、`round_0002/`……每轮完整持久化；
同种子两轮的 `snapshots.json`、`attribution.json` 等内容产物逐字节一致，`version_diff.json` 报告“实体序列零变化”。

### 目录与产物

- `ferrydiag/generate.py`：固定种子样本生成器（`random.Random(seed)`），产出 7 个实体（C01–C04 舱室、G01–G03 登船口）、41 个组件、33 条依赖边、3 组互斥规则、8 个事件（含同刻多实体切换）。
- `ferrydiag/graph.py`：实体→组件装配映射、稳定编号依赖边（`DEP-0001…`）、Tarjan SCC 循环检测、缺失前置归因与下游闭包/阻挡登船口推导。
- `ferrydiag/schedule.py`：上下文（潮位 cm/等级、登船口授权、实体切换）资格判定、互斥优先级裁决、依赖闭包启用解析、实体局部与全局 Kahn 拓扑+代价排序。
- `ferrydiag/incremental.py`：事件变化→种子组件→沿依赖边下游闭包→受影响实体集合；仅重算该集合，其余实体沿用上一轮状态；`compare_timelines` 逐 tick 逐实体比对并定位首个差异实体与事件序号。
- `ferrydiag/attribution.py` / `report.py`：断裂归因、互斥裁决记录、悬空来源链（如 `G02.ramp → C02.door[CYCLE_DEPENDENCY] → C02.lock`）与 Markdown 诊断视图。
- `ferrydiag/persist.py` / `pipeline.py`：轮次落盘、`pointer.json`、`latest` 软链、跨轮版本差异。

输出位置：

- `data/sample_seed_<seed>.json`：生成的输入样本（含 `injections` 分支真值）。
- `snapshots/rounds/round_XXXX/`：`sample.json`、`assembly.json`、`edges.json`、`graph_diagnosis.json`、`snapshots.json`、`attribution.json`、`incremental_compare.json`、`version_diff.json`、`report.md`、`entity_views/<实体>.md`、`round_manifest.json`（含时间戳与产物哈希）。
- `snapshots/pointer.json`、`snapshots/latest -> rounds/round_XXXX`、`snapshots/version_diff_latest.json`。
- `diagnostics/diagnostic_report.md` 与 `diagnostics/by_entity/<实体>.md`：调度员可读诊断视图。

### 关键语义约定

- 边方向：`src（前置）→ dst（后继）`，来自 `dst.depends_on`；`src` 未挂载即 `MISSING_PREREQUISITE` 断裂边，`dst` 降级禁用并沿下游传播阻挡。
- 排序：拓扑约束优先；Kahn 每步在零未满足前置的候选中取 `(cost 升序, cid 字典序)`；实体序列是该实体组件在实体内部依赖上的稳定拓扑序，跨实体边决定启用/阻挡与 `global_enable_order`。
- 状态码：`enabled / ineligible / disabled_defect / mutex_suppressed / mutex_conflict / blocked`；原因码含 `SWITCH_OFF、TIDE_MISMATCH、AUTH_REVOKED、MISSING_PREREQUISITE、CYCLE_DEPENDENCY、MUTEX_LOWER_PRIORITY、MUTEX_PRIORITY_TIE、PREREQUISITE_NOT_ENABLED`。
- 互斥：同组候选按 `priority` 降序裁决；唯一最高优先者胜出，其余记 `mutex_suppressed`；最高优先并列且 `tie_policy=E_CONFLICT` 时输出业务码 `E_CONFLICT`、列出全部冲突组件且本组无启用组件。

### 种子覆盖的验收分支

| 分支 | 样本注入 | 关键观测 |
| --- | --- | --- |
| 同刻多实体切换 | 事件 #1（8 项变化覆盖全部 7 实体）、#4、#7 | 增量闭包分别重算 6/5/6 个实体，与全量一致 |
| 循环依赖 | `INJ-CYCLE-01`：`C02.door ↔ C02.lock`（`DEP-0004/DEP-0006`） | `CYC-01` 环内降级；事件 #1/#6 阻挡 `G02.ramp`，阻挡登船口 `G02` |
| 缺失前置 | `INJ-MISSING-01`：`C03.door` 依赖未挂载的 `C03.seal_sensor`（`DEP-0008`） | `C03.door` 禁用；事件 #3 阻挡 `G02.gangway`，阻挡登船口 `G02` |
| 互斥优先级裁决 | `INJ-MUTEX-PRIO-01`：`G01.bridge` 事件 #0 高潮位 `G01.gangway(P10)` 胜 `G01.temp_bridge(P3)` | `RESOLVED_PRIORITY`，序列含胜出跳板 |
| 互斥无法裁决 | `INJ-MUTEX-CONFLICT-01`：`G03.vip_bridge` 两组件同为 P7 | 事件 #1 起输出 `E_CONFLICT` 与冲突组件 `G03.vip_gangway/G03.vip_ramp` |

`tests/test_acceptance.py` 中的独立预言机从样本与时刻上下文重新推导每个实体的期望序列和全局顺序，
逐 tick、逐实体与落盘快照比对；并额外校验篡改后比对器能定位首个差异实体 `G02` 与事件序号 `3`。

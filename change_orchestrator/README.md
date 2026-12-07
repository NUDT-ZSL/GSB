# 变更窗口裁决内核（Change Window Arbiter）

面向“同一维护窗口内多团队并发提交服务/配置变更”的本机可反复运行裁决内核。
仅使用 Python 3 标准库（`sqlite3`、`http.server`、`json`、`argparse`、`unittest` 等），
无第三方依赖。

它针对复盘案例中的漏检模式：两个团队的变更互为上下游（且经依赖闭包间接关联）、
共用同一配置中心命名空间，仅凭窗口表“计划时段不重叠”就同时放行，导致配置版本落错。
内核在**窗口级**做结构冲突裁决（计划时段重叠仅作为依据字段），保留完整归因与判定记录，
并把结论持久化到 SQLite 供复盘与规则调整。

## 一键验收

```bash
cd change_orchestrator
bash scripts/acceptance.sh        # 生成样本 + demo 全检 + unittest
# 或分步：
python3 run.py generate           # 按固定种子重写 samples/ 下全部样本与标注（逐字节稳定）
python3 run.py demo              # 端到端验收，全部通过时退出码 0
bash scripts/run_tests.sh        # 26 个 unittest 用例
```

`python3 run.py demo` 会依次执行并自检：样本生成 → 主种子窗口裁决与 SQLite 落库 →
人工标注基准 7 项核对 → 新增/撤销增量 vs 全量逐变更比对 → 同输入重跑指纹一致 →
SQLite 按窗口+变更回读。结果写入 `outputs/demo_report.json`。

## 常用命令

```bash
# 对任意窗口目录（含 window.json/changes.json/dependencies.json/resources.json）裁决
python3 run.py adjudicate --window-dir samples/seed_window
# 核对人工标注小规模基准（冲突边/类型/最小批次数/参考批次与批内先后）
python3 run.py verify-baseline
# 运行新增/撤销增量一致性固定场景
python3 run.py incremental-demo
# 从 SQLite 回读某变更当初的冲突类型、批次归属与建议依据
python3 run.py query --window WIN-SEED-20261215 --change CHG-TRD-CFG-01
# 启动本机只读 HTTP 回读服务（默认 127.0.0.1:8765）
python3 run.py serve --port 8765
#   GET /api/windows
#   GET /api/readback?window_id=WIN-SEED-20261215&change_id=CHG-TRD-CFG-01
#   GET /api/report?window_id=WIN-SEED-20261215
```

## 目录结构

```
change_orchestrator/
├── run.py                         # 统一 CLI 入口
├── requirements.txt               # 零第三方依赖声明
├── scripts/
│   ├── generate_samples.py        # 独立样本生成脚本入口
│   ├── run_tests.sh               # 测试入口
│   └── acceptance.sh              # 一键验收
├── orchestrator/                  # 内核包
│   ├── models.py                  # 统一模型/冲突类型/建议动作常量
│   ├── loader.py                  # 清单解析、归一化、无效申请与字段来源
│   ├── dependency.py              # 服务依赖登记、传递闭包、环检测
│   ├── resources.py               # 共享资源清单与重叠（含命名空间别名）
│   ├── conflicts.py               # 同窗口冲突图、三类归因、偏序边、环检测
│   ├── solver.py                  # 精确最小有序批次（最大团下界+MRV 回溯）+ 容量切分
│   ├── ordering.py                # 批内拓扑排序与全局次序/独立性/容量校验
│   ├── advice.py                  # 逐变更延后/拆分/改期建议与依据条目
│   ├── incremental.py             # 受影响子图定位、局部重算、增量-全量逐变更比对
│   ├── storage.py                 # SQLite 持久化与回读
│   ├── server.py                  # http.server 只读 API
│   ├── samplegen.py               # 固定种子样本 + 人工标注基准生成
│   ├── baseline.py                # 标注基准核对
│   └── pipeline.py               # 端到端编排、报告与确定性指纹
├── samples/
│   ├── seed_window/               # 固定种子主样本（20 有效 + 6 无效，37 冲突对）
│   ├── baseline_small/            # 人工标注基准（9 条标注边、min_batches=4、参考批次）
│   ├── incremental_case/          # 新增/撤销一致性场景与 mutations.json
│   └── generated_manifest.json    # 种子与已知锚点清单
├── tests/test_kernel.py           # 26 个标准库 unittest 用例
├── data/orchestrator.db           # 运行后生成的 SQLite 凭证库
└── outputs/                       # 运行后生成的 JSON 报告
```

## 输入契约

每个窗口目录四份 JSON：

- `window.json`：`window_id`、`start`（ISO 带时区）、`window_minutes`、`rules`
  （`same_service_mutex` 默认 true、`conflict_scope="window"`、
  `capacity_accounting="serial_sum"`、`batch_capacity_minutes`）。
- `changes.json`：顶层列表或 `{"changes": [...]}`。每条申请含
  `change_id`、`team`、`change_type`、`service_id`（或 `affected_services` 列表）、
  `offset_minutes`（或 `planned_start` ISO）、`duration_minutes`，可选
  `planned_end_minute`（申报时段结束点，区别于执行时长）、`shared_resources: []`、
  `order_after: []`（显式前驱变更 id）。
- `dependencies.json`：`services: [{service_id, name, owner_team}]` 与
  `dependencies: [{downstream, upstream, relation}]`，方向语义为
  **downstream 依赖 upstream，故影响 upstream 的变更先执行**。
- `resources.json`：`resources: [{resource_id, kind, ref, namespace, owner_team}]`。

## 裁决语义（与业务要求逐条对应）

1. **归一化与无效申请**：统一变更表记录受影响服务、类型、计划窗口、资源声明与偏序；
   对 `change_id/service_id/duration/时间` 缺失、引用未登记服务、计划区间越界、
   `order_after` 指向不存在变更等硬错误标记无效，逐条输出错误码、字段与来源定位
   （如 `changes.json:changes[21].service_id`）。
2. **冲突图与三类归因**：同一窗口内逐对判定，可同时命中多类，全部保留，
   `primary_type` 按 `上下游 > 共享资源 > 同服务` 取主类型：
   - `upstream_downstream`：两变更服务在依赖图中存在（含传递闭包的间接）路径，
     依据含最短路径、是否间接、登记来源；
   - `shared_resource`：声明资源 id 相同，或 `config_namespace` 的逻辑 `namespace` 相同
     （复盘“同一配置中心命名空间”通道）；
   - `same_service`：窗口规则 `same_service_mutex` 下影响同一服务。
   同时记录计划时段是否重叠与重叠分钟数作为证据，但默认不作为窗口级结构冲突的门槛。
3. **互斥批次**：批次是冲突图独立集（同批无冲突边）。求解以批次数最少为目标：
   最大团（位掩码精确）与严格上下游链给出下界，MRV 回溯在 `[下界, 贪心可行上界]`
   上找首个可行 `k`，基准样本可证明最优；偏序边满足 `batch(前驱) <= batch(后继)`
   （冲突的上下游边收紧为严格小于）。批容量按批内串行累计时长保守口径校验
   `Σ duration <= window_minutes`，超限按批内顺序连续切分；单变更时长超窗则无法入批。
   偏序环上节点不参与编排并输出不可行原因。
4. **批内顺序与校验**：批内对仍成立的内部偏序做 Kahn 拓扑排序，无约束时按
   `(计划开始分钟, change_id)` 稳定排序；`verify_plan` 全量校验前驱在全局序列中
   严格在前、批次间序号单调、批内无冲突边、每批容量达标，输出违规清单。
5. **被裁决变更建议**：`adjudicated_changes` 覆盖全部有效变更（`scheduled` 带
   批次/位置，`unscheduled` 带动作）。无法入批者逐条给出
   `defer/split/reschedule` 建议、冲突度数、全部冲突对象及其类型、依据条目
   （冲突度、冲突对象、时长容量/环路径）与备选动作。动作矩阵：
   超窗且低度 → `split`（给出建议拆块数）；超窗且高度（≥3）→ `defer`；
   偏序环低度 → `reschedule`；环且高度 → `defer`。
6. **增量一致**：新增/撤销时定位受影响子图（新变更及其冲突/偏序邻居；撤销时还含
   原批次同批成员），用同一内核重算子图局部批次并留痕，再以稳定批次骨架做局部修复
   合并；随后对变异后全量输入重算，逐变更比较 `batch_index`、批次内容指纹
   `batch_uid`、`intra_position`、`global_position` 与成员签名，输出逐变更
  `match/differing_fields` 与 `first_diff`。固定场景 `add_isolated`、
  `revoke_isolated`、`add_connected_chain`（强连接 K4 子图）、`revoke_core_c3`
  四个场景均断言增量与全量逐变更完全一致，且增量计划通过完整图校验。
  任意变异可用 `python3 run.py incremental-run --window-dir samples/<dir>
  --mutation-file <mutation.json>` 运行；若局部修复与全量重优化出现差异，
  报告会逐变更列出差异并给出 `first_diff`（不伪造一致）。
7. **固定种子样本与人工基准**：`samplegen` 使用 `random.Random(20261208)` 并以显式
   锚点构造已知关系，重复生成逐字节一致；`baseline_small/annotations.json` 为人工
   标注（9 条冲突对及类型/依据、`min_batches=4`、参考批次、7 条先后期望、逐批顺序）。
8. **SQLite 凭证**：`data/orchestrator.db` 中 `windows/changes/invalid_applications/
   conflict_pairs/batches/batch_members/advice/adjudication_runs` 表保存全部结论；
   同窗口重跑按窗口清写当前结论并在 `adjudication_runs` 保留每次指纹报告；
   `query` 命令与 HTTP `/api/readback` 按窗口+变更回读当初的冲突类型、批次归属、
   建议依据与运行指纹。

## 验收对照

| 验收点 | 自动核验位置 |
| --- | --- |
| 三类冲突边与类型归因 | `tests/test_kernel.py::TestBaselineAnnotation`、`TestSeedKernel.test_three_conflict_classes_all_present`；`outputs/baseline_verification.json` |
| 最小批次数 | `test_min_batches_proven`（精确团下界=标注 4 且实际 4 批） |
| 批内先后 | `test_reference_order_exact`、`test_order_expectations`；基准 7 项核对 |
| 新增/撤销增量与全量一致 | `TestIncrementalConsistency`；`outputs/incremental_report.json`（`all_consistent=true`） |
| 固定输入重跑稳定 | `TestSampleGeneration.test_fixed_seed_regeneration_byte_stable`、`TestSeedKernel.test_deterministic_fingerprint`；demo 第 5 步 |
| SQLite 回读凭证 | `TestSQLiteReadback`、`TestHttpReadback`；`python3 run.py query ...` |
| 无效申请与字段来源 | `test_invalid_applications_with_sources`（6 条、错误码与来源齐全） |
| 无法入批逐条建议 | `test_advice_for_every_unscheduled_change`（拆分/改期各有依据与对象） |

## 设计说明与可调规则

- 冲突判定默认采用**窗口级结构口径**（同窗口内的依赖/资源/同服务关联即冲突），
  这是对复盘教训的直接修复；`window.rules.require_time_overlap=true` 可切换为
  仅时段重叠才计结构冲突的对照口径（代码已预留，当前样本默认关闭）。
- 批次容量默认用批内串行累计时长（保守，且让批内顺序参与容量核算）；
  `capacity_accounting="parallel_span"` 可改为并行跨度口径。
- 求解器对小规模图做精确最优证明；图规模过大触发节点预算时回退确定性贪心并在
  `batch_solve.optimal_proven=false` 与 `solver_notes` 中显式标注，不会静默声称最优。
- 所有输出排序与 tie-break 均为确定性键（id、计划分钟），报告不含运行时间戳，
  `result_fingerprint` 覆盖全部实质结论，便于逐字节/指纹复跑比对。

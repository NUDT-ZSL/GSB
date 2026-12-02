# 海藻养殖观测站 · 多通道遥测快照链合并与读路径裁剪

面向海藻养殖观测站（溶氧 `DO`、pH `PH`、水温 `TEMP`、盐度 `SAL`、流速 `FLOW`）的
本地键值存储快照链压缩工程。项目用确定性样本复现“数百层快照导致告警逐层回溯、
延迟升至秒级”的问题，实现相邻快照合并、零引用墓碑/数据块回收、裁剪读路径、
双路比对归因、SQLite 增量续作与诊断视图，并以全量逐层回溯结果为独立基准验收。

任务书原文保留在 [`TASK_SPEC.md`](TASK_SPEC.md)。

## 快速开始

```bash
# 环境：Python 3.10+（开发验证使用 Python 3.14 + NumPy 2.5.5，标准库 sqlite3）
python3 -m pip install -r requirements.txt   # 仅依赖 numpy

# 一键运行完整流水线：生成样本 -> 分析 -> 合并计划 -> 合并 -> 读路径 -> 比对 -> 诊断 -> 持久化
python3 run.py all

# 运行离线测试（17 个用例，覆盖全部验收点与故障注入）
python3 -m unittest discover -s tests -v
# 或：pytest -q

# 单独生成 / 校验场景
python3 run.py generate --seed 20261203 --out data/telemetry.json
python3 run.py validate data/telemetry.json
```

`python3 run.py all` 约 2 秒完成默认规模（6269 条写入、165 个快照版本、11 个删除事件、
775 个读请求），所有报告写入 `data/`，数据库写入 `state/chain.db`。

## 本次交付运行的关键结果

| 指标 | 合并前（未合并链） | 合并后（裁剪路径） | 降幅 |
| --- | --- | --- | --- |
| 链层数 | 166（HEAD + 165 快照层） | 2（HEAD + 最终合并层 `M-0164`） | 98.8% |
| 全部请求访问层数合计 | 63,603 | 1,545 | 97.57% |
| 全部请求数据块读取合计 | 61,420 | 775 | 98.74% |
| 单请求最深层数 | 166 | 2 | — |

- 775 个读请求（5 通道最新值 + 154 个存活快照版本 × 5 通道）与全量逐层回溯/区间表基准**逐键全部一致**，差异 0。
- 回收墓碑/数据块 5,518 个（53 个仅被已删除快照独占、5,465 个无任何快照固定）；
  751 个仍被存活快照或最新读数引用的原始块全部保留。
- 需求 7 专用样本：旧存活快照 `v10` 独占引用的盐度块 `blk-000004`（值 3012）合并后保留，
  `SAL@v10` 读取仍为 3012，引用计数 1 与存活快照数 1 吻合；误删注入准确触发 `E_BLOCK_MISSING`。
- 需求 6 续作演示：中断在第 3 个合并操作后恢复，最终状态与一次性全量合并
  **canonical hash 完全相同、逐块一致**；快照版本号递增（48→49）被指纹识别并触发重算。
- 需求 5 三类差异（合并误删 / 读路径裁剪错误 / 快照版本映射错误）均通过受控故障注入验证可被正确归因。

## 目录结构

```
run.py                  # 命令行入口（all / generate / validate）
requirements.txt        # numpy
TASK_SPEC.md             # 原始任务书
seaweed_chain/
  config.py             # 路径与默认参数、通道元数据
  errors.py              # BusinessError 与错误码 E_SNAPSHOT_INCONSISTENT / E_BLOCK_MISSING / E_MERGE_BLOCKED
  model.py              # 场景 JSON、规范化指纹、一致性校验（冲突位置）
  generator.py           # 固定种子确定性生成器 + 旧快照防误删样本 + 链增长扩展
  analysis.py           # NumPy 区间表/searchsorted 断面解析、快照引用表、块引用计数、初始链层
  planner.py             # 相邻快照边界分析、合并资格判定（删除独占块门禁）、操作调度
  merger.py              # 增量合并引擎（检查点）、归属表、墓碑回收、存活引用守护、续作状态导出
  reader.py              # 基线全量回溯路径 + 裁剪路径规划/执行与层数/块数代价模型
  compare.py             # 双路执行、逐键比对、三类差异归因
  persistence.py         # sqlite3 表结构与读写（元数据/块/引用/节点/操作/归属/墓碑/重定向/读计划/检查点）
  diagnostics.py         # 代价与归属诊断 JSON + 管理员 Markdown 视图
  pipeline.py            # 端到端编排、旧快照验证、续作等价演示、归因故障演示
  cli.py                 # argparse 命令行
tests/test_chain.py      # 17 个 unittest/pytest 用例
data/                    # 运行产物（JSON + diagnostics_report.md）
state/                   # SQLite 数据库（chain.db 主库 + 演示库）
```

## 核心模型与算法

### 1. 确定性场景

- 写入序列 `writes[]`：`{seq, key, value}`，`seq` 从 1 连续递增；`key` 为传感器标识，`value` 为整数读数。
- 快照事件 `snapshot_events[]`：`create {version, time, reason}` 与 `delete {version, time}`；
  `time` 即逻辑写入序号（逻辑时钟 = write seq），快照 `v` 在 `time=t` 的视图包含所有 `seq <= t` 的写入。
- 生成器使用独立 `random.Random(seed)`，同种子产出字节一致的 JSON（已用 `cmp` 验证）。
- 校验器拒绝：写入序号断裂、创建版本非严格单调/重复、事件时刻非递增、删除不存在/重复删除/删除早于创建；
  一律抛 `BusinessError(E_SNAPSHOT_INCONSISTENT)`，`details.location` 给出如 `snapshot_events[3].version` 的具体位置。

### 2. 区间表、引用表与引用计数（`analysis.py`，NumPy）

- 每个写入对应一个不可变数据块 `blk-{seq:06d}`。按通道用 NumPy 数组构建版本区间
  `[start_seq, end_seq]`（同一键下一个写入序号 − 1，末区间终止于写入总数）与读数统计。
- 用 `np.searchsorted(seqs, cutoffs, side="right")-1` 向量化解析每个快照在每个键上的有效块，
  得到快照引用表 `(version, key) -> block_id`。
- 每块维护：`live_refs`（存活快照引用数）、`deleted_refs`（已删除快照引用数）、
  `latest_ref`（是否为该键最新读数锚点）、`refcount = live_refs + latest_ref`；
  分类为 `live_pinned`（refcount>0，必须保留）、`deleted_exclusive`（refcount=0 且被删除快照引用）、
  `unreferenced`（无任何快照固定）。

### 3. 分层链与合并计划（`planner.py` / `merger.py`）

- 初始物理链：每个快照一个稀疏段层 `L{v}`，覆盖 `(上一快照 cutoff, 本快照 cutoff]`，
  层索引只保存段内每个键的最新块（段尾）；另有 `LATEST-HEAD` 覆盖最后快照之后的写入。
  读最新值从最新层向旧层首次命中即止；读历史版本则沿层下降到目标 cutoff。
- 对每对相邻快照做边界分析：边界阴影块（旧层段尾且在新段被同键写入覆盖）、
  作用域内全部条目的引用分类。资格规则严格落地为谓词：
  **作用域内不存在仍处于 active 状态的 `deleted_exclusive` 块时才允许合并**；
  回收前不满足的边界标记 `defer_pending_reclamation` 并列出冲突块。
- 执行顺序：先 `OP-RECLAIM` 回收全部 `refcount=0` 块并写墓碑（理由统一为
  “引用计数为零且无存活快照引用”，细分为 `deleted_snapshot_exclusive` / `unreferenced_version`）；
  随后确定性左折叠 `MERGE-0001 … MERGE-{m-1}`：每步合并最旧的两个活动层，
  生成新合并块 `MB-{op}-{KEY}`（值取较新侧胜者，`sources` 扁平化记录全部来源原块），
  输出合并归属表 `新块标识 -> 原块标识列表`；输入层标记 `merged`，中间世代合并块标记 `superseded`。
- 每次合并前引擎再次执行资格门禁（违例抛 `E_MERGE_BLOCKED`）；所有存活引用原块保持 active，
  并生成 `version_redirects (version,key) -> 保留原块`。合并结束执行
  `verify_live_references()`：任一存活快照/最新锚点块缺失即抛 `E_BLOCK_MISSING`，
  details 含 `block_id` 与所属 `snapshot_version`。

### 4. 裁剪读路径与代价模型（`reader.py`）

- 每个读请求生成逐跳计划 `hops[]`：每跳记录 `node_id / 段区间 / 入口块 / 决策 / 中文判定依据`，
  决策包括 `hit_latest`、`hit`、`fallback_miss`、`reject_too_new`、`jump_newer_miss`、
  `jump_newer_group`、`redirect_hit`。
- 代价口径（基线与裁剪一致）：每探测/跨越一个层计 1 次 `layers_visited`；
  每实际加载一个数据块记录计 1 次 `blocks_accessed`（历史下降中为版本边界而读取并拒绝的过新候选块也计数）。
- 裁剪链只含 `LATEST-HEAD` 与合并节点，**不含任何已合并掉的原始层**（测试断言）；
  目标版本若已并入合并层，路径跳跃到其所在合并组后，经 `version_redirects`（与归属表同源）
  直接读取保留原块，而非读取合并组顶端值。

### 5. 比对与归因（`compare.py`）

- 独立基准有两条：区间表直接解析的 `oracle_value`，以及未合并链全量逐层回溯执行结果；
  先确认二者一致，再与裁剪路径逐请求比对。
- 差异归因三类：`MERGE_DELETED_BLOCK`（裁剪路径访问块缺失/被回收，含 `E_BLOCK_MISSING`）、
  `PATH_PRUNING_ERROR`（路径命中错误层/引用已合并层/最新锚点错误）、
  `VERSION_MAPPING_ERROR`（重定向/归属映射到错误保留块）。
- 干净运行零差异；`data/difference_attribution_report.json` 用三组受控故障注入证明三类归因均可命中。

### 6. SQLite 持久化与续作（`persistence.py`）

`state/chain.db` 表：`chain_meta`（指纹/版本/阶段/重算次数）、`writes`、`snapshot_events`、
`snapshots`、`blocks`（含 status/sources）、`refcounts`、`snapshot_refs`、`chain_nodes`、
`merge_ops`（每操作检查点）、`ownership`、`tombstones`、`version_redirects`、
`read_plans`（路径 JSON + 前后代价 + 结果）、`checkpoints`。

续作语义：引擎按 `merge_ops`/`chain_nodes`/`checkpoints.merge_op_count` 从磁盘重建状态；
块与节点 ID 由确定性合并序号派生，因此“中断 3 步后续作”与“一次性全量合并”的
`canonical_state` 深相等且 SHA-256 相同（见 `data/resume_equivalence.json` 与测试
`test_interrupted_resume_matches_oneshot_block_for_block`）。
输入指纹变化且最大快照版本递增时，`detect_input_change` 返回 `version_increased`，
编排层清空压缩态并重算（演示 48→49 版本）。

### 7. 诊断视图（`diagnostics.py`）

`data/diagnostics.json` 含：总代价与降幅、按快照版本跨通道均值表、每个请求的前后
层数/块数/降幅、最终活跃归属表、全部原块的分类/引用计数/合并归属来源/合并后状态、
回收块与保留块清单、瓶颈结论；`data/diagnostics_report.md` 为管理员可读表格。
判读口径：合并前层数很深而合并后 ≤3 → 瓶颈是合并不充分；合并后仍深 → 应继续合并并检查裁剪。

## 产物清单

| 文件 | 内容 |
| --- | --- |
| `data/telemetry.json` | 固定种子生成的确定性输入（可复现） |
| `data/analysis_report.json` | 区间表、通道数值统计、快照引用表、每版本有效值矩阵、全块引用计数明细 |
| `data/merge_plan.json` | 合并规则、逐边界资格分析（含删除独占块）、回收计划、操作调度 |
| `data/merge_result.json` | 最终链节点、合并归属表（新块→原块）、墓碑回收清单（含理由）、版本重定向、存活引用校验 |
| `data/read_paths.json` | 每个读请求的裁剪路径逐跳计划与代价 |
| `data/read_results.json` | 各键最新值与全部存活快照版本值 |
| `data/comparison_report.json` | 775 请求逐键比对、代价、归因字段与差异清单 |
| `data/difference_attribution_report.json` | 三类差异归因的受控故障注入证据 |
| `data/diagnostics.json` / `data/diagnostics_report.md` | 代价与归属诊断视图 |
| `data/old_snapshot_verify.json` | 需求 7 旧快照防误删专项验证（含 `E_BLOCK_MISSING` 注入探针） |
| `data/resume_equivalence.json` | 需求 6 续作逐块一致 + 版本变化重算证据 |
| `data/overall_acceptance.json` | 三项总验收标志 |
| `state/chain.db` | 主运行 SQLite 库（元数据/进度/归属/引用计数/读计划） |

## 需求对照与验收

1. 确定性生成器与 JSON 复现：`seaweed_chain/generator.py`；测试 `GeneratorTests`；字节级 `cmp` 已验证。
2. 区间表/引用表/引用计数/版本有效值/`E_SNAPSHOT_INCONSISTENT`：`analysis.py`、`model.py`；测试 `ValidationErrorTests`。
3. 相邻快照合并计划、资格规则、归属表、墓碑理由：`planner.py`、`merger.py`；`data/merge_plan.json`、`data/merge_result.json`。
4. 裁剪读路径与逐跳依据/代价/重定向：`reader.py`；`data/read_paths.json`、SQLite `read_plans`。
5. 全量回溯基准逐键比对与三类归因：`compare.py`；`data/comparison_report.json`、`data/difference_attribution_report.json`；测试 `OldSnapshotSampleTests` 中三个归因用例。
6. SQLite 持久化、断点续作逐块一致、版本递增重算：`persistence.py`、`merger.py`；`data/resume_equivalence.json`；测试 `ResumePersistenceTests`。
7. 旧快照引用样本防误删与 `E_BLOCK_MISSING`：`build_old_snapshot_sample`、`verify_old_snapshot_sample`；`data/old_snapshot_verify.json`；测试 `test_old_live_snapshot_block_retained_and_read_identical`、`test_erroneous_deletion_raises_block_missing_with_owner`。
8. 代价与归属诊断视图：`diagnostics.py`；`data/diagnostics.json`、`data/diagnostics_report.md`。

最终验收命令：

```bash
python3 run.py all          # 退出码 0 且 data/overall_acceptance.json 三个标志均为 true
python3 -m unittest discover -s tests   # 17 tests OK
```

## 错误码

| 错误码 | 含义 | 触发位置 |
| --- | --- | --- |
| `E_SNAPSHOT_INCONSISTENT` | 快照版本非单调、写入序号断裂或事件非法 | `model.validate_scenario`（details 含 `location`） |
| `E_BLOCK_MISSING` | 仍被存活快照/最新读数引用的块缺失或被回收 | `reader.BlockStore`、`CompactionEngine.verify_live_references`（details 含 `block_id`、`snapshot_version`） |
| `E_MERGE_BLOCKED` | 合并门禁未通过：作用域仍有未回收的删除独占活动块 | `merger.CompactionEngine.apply_one_merge` |

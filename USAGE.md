# GSB 流动作业卡口异常级联筛选与分片重试记账

面向调度分析员的命令行工具：读取三版本表结构描述与按「列车号 + 作业阶段」组织的
列式卡口检测块，归一为统一模型；用 NumPy 选择向量在级联过滤链上按三值逻辑逐级
收缩；按可调批规模切批物化行号；汇总列车/阶段异常计数并附带批号、过滤级、行号
证据；对 Stage 分区任务做失败重试记账；用独立逐行实现交叉核对并定位首个不一致
批号与过滤级；全部账目持久化到 SQLite 可回看。

- 运行环境：Linux / WSL Ubuntu，Python 3.10+（本机验证 3.14.4），NumPy（本机 2.5.5），
  SQLite 3.46（Python 标准库 `sqlite3`）。
- 零第三方服务依赖；不安装包也可直接 `python3 run.py ...`（入口自动把 `src/` 加入路径）。

## 快速开始

```bash
bash scripts/setup_env.sh        # 可选：准备 .venv 并安装 numpy（依赖已就绪时自动跳过）
python3 run.py env-check         # 检查解释器/NumPy/SQLite 与数据库目录可写性
python3 run.py verify            # 15 项验收自检（固定种子样本 + 故障注入定位演练）
python3 run.py run               # 用 configs/sample_config.json 跑完整流水线并写 SQLite/报告
bash scripts/run_demo.sh         # 上面全部步骤 + 分析员回看视图
python3 -m pytest -q             # 12 个测试
```

也可安装为控制台命令：`pip install -e .` 后使用 `gsb-ckpt ...`（等价于 `python3 run.py ...`）。

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `python3 run.py env-check [--db PATH]` | 校验 Python/NumPy/SQLite，并探针数据库目录可写、连接可用 |
| `python3 run.py generate [--config C] [--out DIR] [--seed N]` | 固定种子生成 `blocks.json`（三版本列式块，块内联 `expect`）与 `expectations.json` |
| `python3 run.py run [--config C] [--blocks B] [--expectations E] [--db DB] [--report R] [--no-db] [--no-schedule]` | 端到端流水线：归一→选择率排序→逐级级联→切批→计数证据→独立比对→调度重试→SQLite→JSON 报告 |
| `python3 run.py verify [--workdir DIR]` | 内置验收：生成确定性样本并核对全部验收点，写 `verify_work/verify_report.json`，失败退出码 1 |
| `python3 run.py query --kind {counts,levels,batches,retries,attempts,diffs,rows} [--train T] [--stage S] [--batch-size N] [--partition-count P] [--json]` | 按列车/阶段回看账目 |
| `python3 run.py schedule [--config C] [--resume] [--no-db]` | 只跑 Stage 重切分与分片失败重试；`--resume` 从 SQLite 复用已成功分片 |

路径解析：配置中的相对路径（`schemas/`、`data/...`、`reports/...`）一律相对仓库根目录
（`run.py` 所在目录）解析，因此可在任意 CWD 调用。

## 样本配置 `configs/sample_config.json`

分析员通过配置提交三类可调输入：

- `seed`：确定性整数种子（默认 `20261208`）。
- `batch_sizes`：批规模序列 `[32, 64, 128]`。流水线对每一档分别切批求值，复用同一份
  归一化列数组，批规模是唯一解释变量；三档的命中行号集合必须完全一致（工具自动校验）。
- `predicates`：过滤谓词的历史参考台账 `reference_rows` / `matched_rows`，用于估算选择率
  并按升序决定级联顺序；运行时同时给出每谓词的实测选择率。
- `scheduling.partition_counts`：分区数变化序列 `[4, 8]`，每个分区数都重新切分 Stage。
- `scheduling.failure_events`：分片失败事件，支持 `partition`、`partitions`、
  `partition_range:[a,b]`、`fail_attempt`（第几次尝试失败）、`stage`、`reason`、
  `plan_partition_count`（仅作用于某个分区数计划）。
- `item_ranges`：检测项有效量程，用于测量值超量程判定。

## 统一模型与三版本差异

`schemas/table_v1.json`、`table_v2.json`、`table_v3.json` 是三版本表结构描述，
生成器产出的每个列式块带 `schema_version` 标记，加载时按对应描述解码：

| 规范字段 | V1 旧名 / 编码 | V2 名称 / 编码 | V3 名称 / 编码 |
| --- | --- | --- | --- |
| 列车号 | `train_no` | `train_id` | `train_num` |
| 作业阶段 | `work_phase` | `stage_code` | `job_stage` |
| 卡口编号 | `gate_no` | `checkpoint_code` | `ckpt_id` |
| 检测项 | `detect_item` | `item_code` | `detect_type` |
| 测量值 | `measure_val`（NaN 表空） | `meas_value` | `metric` |
| 来源标记 | `src_flag` 整型 `0/1/2/3` = UNK/RT/BF/MN | `source_code` 短字符 `X/R/B/M` | `origin_tag` 长词 `UNKNOWN/REALTIME/BACKFILL/MANUAL` |
| 空值位图 | `null_map` 整数位掩码，低比特在前（规范位 k→bit k） | `null_bits` 十六进制字节串，位序反转（规范位 k→bit 5−k） | `null_mask` 空值原始字段名数组，如 `["metric"]` |

归一后每个块得到统一列：`train_id/stage/checkpoint_id/item`（object，空为 `None`）、
`value`（float64，空为 `NaN`）、`source`（int8 规范码 0..3）、`null_mask`（uint8 规范位）、
`arrival_seq/event_seq/link_state/raw_source`，并派生 `is_backfill`（链路 `RECOVERED`
的补传证据）与 `source_conflict`（标记为 RT 但链路证据为补传）。

报告 `schema_diff` 给出三版本逐字段命名/编码/空值表达差异；`field_provenance`
（SQLite 表 `schema_field_map`）给出每个块 × 7 个字段的来源版本与原始列名。
跨版本污染标记（如 V1 块里出现 `"B"`）在该版本编码表中无法解码，规范来源为 `UNK`，
由 `L_SOURCE` 级收缩进隔离账目，而不是被猜测保留。

## 异常定义与级联链

最终「异常卡口记录」= 依次通过三个合取过滤级（顺序由估算选择率升序决定，
合取顺序不影响最终集合，工具另校验跨批规模/整块一致性）：

1. `L_SIGNAL` 异常信号成立（三值逻辑）：来源标记与补传链路冲突 → 真；
   测量值为空 → 真（空值缺失即异常）；测量值在量程外 → 真；量程内 → 假；
   检测项无量程定义 → 未知（UNKNOWN，不进入下一级并计入三值账目）。
2. `L_SOURCE` 来源标记可归一解析（规范码 > 0）。
3. `L_IDENTITY` 列车/阶段/卡口/检测项四要素非空。

每级只对上一级选择向量为真的行求值；结果只有 `TRUE` 进入下一级，`FALSE/UNKNOWN`
在该级收缩。每级输出：级后布尔行号位图的 packed hex（`np.packbits`，字节数
`ceil(n/8)`，同时记录 bool 向量字节数 `n`）、入级/真/假/未知计数、级后选择率、
收缩行号清单，以及补传行 `入级/存活/剔除` 追踪。

**补传不误清保证**：选择完全由块内列值与行下标驱动，不使用到达顺序/水位；
补传乱序只通过 `arrival_seq`（物理到达位置）与 `event_seq`（检测事件序）表达。
验收样本中 246 条「预期异常的补传行」在正确链路上全部保留（`backfill_preservation`）。
若某级被错误实现为按到达水位/错误编码清补传位，`verify` 的故障注入演练会在
独立逐行比对中定位到首个不一致批号与过滤级（样本中为
`...:bs32:BLK-01:b0002` 的 `L_SOURCE`）。

## 批次与状态

`batch_sizes` 每一档独立切批；零行块产生一个 `empty` 批；批内全部命中为
`all_selected`；零命中为 `none_selected`；其余 `partial`。每批输出
`batch_id`、行区间、`selection_sequence`（逐行 0/1 串）、级后位图 hex、
物化的全局行号清单与每级账目。切批只改变分块，列数据同一份；
`sweep_invariance` 校验各档批命中并集 == 整块级联终态。

## 计数证据与差异定位

`query --kind counts` 的每条列车/阶段计数在 `count_evidence.evidence_json`
（报告 `counts[*].evidence`）中附带：

- `level_contraction`：所属块每级的入级/存活/选择率/位图字节/补传追踪；
- `batch_evidence`：每档批规模下相关批号、行区间、状态、命中行号与各级计数；
- `hit_rows`：每条命中行的块、行号、规范来源、补传/冲突标记、异常类型与逐级别路径。

独立参考实现 `reference.py` 用纯 Python 逐行、逐级顺序过滤（不复用 NumPy 路径），
`compare_paths` 先比 10 个列车阶段计数，再按「批规模顺序 → 批号 → 级序」逐批逐级
比对位图，产出差异清单与 `first_mismatch`（含批号、过滤级、双方局部行号）。
主样本结果为 0 差异；`verify` 另跑变异故障证明定位能力。

## 调度、分区与重试

- 分区计划：块按 `(列车, 阶段, 块号)` 排序后按行数均衡做连续切分，得到 P 个分片，
  每个分片记录 `block_ids/key_from/key_to/row_count/range_label`。
- Stage 依赖 DAG：`normalize#p → cascade#p → aggregate#p → reduce#p00`
  （P 个分区各一条链，reduce 汇总全部分片）。
- 失败事件驱动尝试账本：任务第 `attempt` 次执行若命中事件则记 `failed` 并触发重试，
  否则记 `success` 并把分片结果 upsert 到 `shard_result`。
- 重试轮次按失败尝试号归组：首轮失败分片进第 1 轮重试（第 2 次尝试），
  第 2 次仍失败进第 2 轮（第 3 次尝试）；只重排受影响分片，未失败分片只有一次
  成功尝试。样本预期：P=4 时第 1 轮覆盖 `[1,2]`；P=8 时第 1 轮覆盖 `[2,5]`、
  第 2 轮覆盖 `[5]`（p05 共重试 2 次，p02 重试 1 次）。
- `schedule --resume`（或验收中的续跑检查）从 SQLite `task_attempt` 读取已成功任务，
  全部复用、不再执行。

## SQLite 回看

默认库 `data/gsb_ledger.db`（目录可写性由 `env-check` 与 `run` 启动时探针确认）。
主要表：`runs`、`schema_field_map`、`schema_diff`、`level_account`、
`batch_sequence`、`count_evidence`、`row_path`、`comparison_diff`、
`schedule_plan`、`task_attempt`、`retry_round`、`shard_result`。
`query` 默认取该 `job_id` 最新一次 run；也可用 `--json` 取原始行。

```bash
python3 run.py query --kind levels --train T-003 --stage TURN
python3 run.py query --kind batches --train T-003 --stage TURN --batch-size 64
python3 run.py query --kind rows --train T-003 --stage TURN
python3 run.py query --kind retries --partition-count 8
python3 run.py query --kind attempts
python3 run.py query --kind diffs --json
```

## 目录结构

```
run.py                     根目录可执行入口（sys.path 注入 src）
configs/sample_config.json 样本配置（种子/批规模序列/谓词参考台账/失败事件）
schemas/table_v1.json|v2.json|v3.json  三版本表结构与编码/空值表达描述
src/ckpt_cascade/
  schema_catalog.py        三版本读取、编码/位图解码、归一化、差异与来源记录
  model.py                 统一 ColumnBlock 内部模型
  generator.py             固定种子确定性生成器 + 内嵌预期 + 调度预期
  predicates.py            谓词注册表、三值逻辑、选择率排序、故障注入包装
  cascade.py               选择向量逐级收缩、位图/字节账目
  batching.py              批规模切批、状态分类、行号物化与跨档不变量
  aggregate.py              计数证据、行路径、补传保留/位图字节/批不变量核对
  reference.py             独立逐行重算 + 计数/位图差异定位
  scheduler.py             分区计划、DAG、失败事件、重试轮次与续跑
  storage.py               SQLite schema、写入与查询 API
  pipeline.py              端到端编排与故障演练
  acceptance.py            15 项验收自检
  cli.py                   命令行
tests/test_ckpt.py         12 个 pytest 用例
scripts/setup_env.sh       环境准备（venv 不可用时回退当前解释器）
scripts/run_demo.sh        一键演示
verify_work/               verify 产物与独立验收库（运行时生成，gitignore）
data/                      generate/run 产物与 SQLite（运行时生成，gitignore）
reports/latest_report.json 最近一次 run 的完整 JSON 报告
ACCEPTANCE.md              最近一次验收结果
```

## 验收口径

`python3 run.py verify` 与 `python3 -m pytest -q` 均应全绿。核心核对：
向量路径计数 == 独立逐行重算 == 生成器内嵌预期（840 行、482 异常、10 个列车阶段）；
空块/全选/全不选批次状态正确；32/64/128 三档命中集合一致；补传异常行 246/246 保留；
P=4/P=8 重试范围与内嵌调度预期一致且未受影响分片不重跑；SQLite 可回看；
故障注入在首个不一致批号 `bs32:BLK-01:b0002`、级 `L_SOURCE` 被捕获。

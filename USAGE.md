# 藏品借展多任务联合训练批次 — 装箱 / 位置重置 / 块对角掩码 / 一致性比对 / SQLite 快照

本项目在本机离线完成：固定种子生成借展指令样本与批预算 → 首次适配装箱与
延后重试 → 段内位置归零 → 块对角因果掩码（NumPy）→ 独立逐样本前向比对与
分歧定位 → SQLite 版本化快照（整体替换 / 回读还原）→ 一键验收。

仅依赖 Python 3.10+ 与 NumPy；SQLite 使用标准库 `sqlite3`，无需数据库服务、
网络或真实借展数据。已在 WSL Ubuntu（Python 3.14 + NumPy 2.5.5 + SQLite 3.46）
验证通过。

## 1. 环境准备

```bash
# 方式一：脚本（检测到 uv 时自动创建 ./venv 并安装 numpy；否则回退当前 python3）
bash scripts/setup_env.sh

# 方式二：手动
python3 -m venv venv          # 若系统缺少 ensurepip，可直接用已带 numpy 的 python3
venv/bin/python -m pip install -r requirements.txt
```

本仓库已用 `uv` 建好 `venv/`（含 NumPy），后续命令可直接用
`venv/bin/python`；若系统 `python3` 已安装 NumPy，直接 `python3 run_pipeline.py ...` 亦可。

## 2. 一键运行

```bash
bash scripts/run_all.sh        # 环境信息 -> 全管线 run -> 验收 verify -> 单元测试 -> 版本/回读
```

或分步执行：

```bash
venv/bin/python run_pipeline.py env          # 打印 Python/NumPy/SQLite 版本
venv/bin/python run_pipeline.py generate     # 仅生成 output/samples_manifest.json
venv/bin/python run_pipeline.py run         # 生成+装箱+掩码+比对+写 JSON/掩码/SQLite
venv/bin/python run_pipeline.py verify       # 全套验收，写 output/acceptance_report.json
venv/bin/python run_pipeline.py edge         # 仅边界/异常/故障注入场景
venv/bin/python run_pipeline.py versions     # 列出 SQLite 快照版本
venv/bin/python run_pipeline.py readback      # 回读最新版本并还原丢弃原因/段编号
venv/bin/python -m unittest discover -s tests -v
```

默认配置：`configs/default_config.json`（种子 `20261202`，60 个生成样本 +
8 条固定非法探针，16 个批次预算）。可用 `--config path/to.json` 换配置；
所有随机量只来自配置种子，同配置重复运行产物逐字节一致
（已用 sha256 比对验证）。

## 3. 目录与产物

```
loanpack/
  errors.py      整数业务码（E_DIFF_POS=4101 / E_DIFF_MASK=4102 等）
  config.py      配置模型、canonical JSON 与 sha256 配置摘要（版本标识）
  samples.py     固定种子样本/批预算生成、比例交错、非法条目校验
  packing.py     首次适配装箱 + 延后重试/终态丢弃状态机、打包表
  positions.py   段内归零位置编号、全局偏移、逐段核对
  mask.py        NumPy 块对角下三角掩码构造与逐块核对
  forward.py     确定性微型前向（特征 + 正弦位置编码 + 掩码注意力）
  reference.py   独立逐样本参考路径与逐段比对/首个分歧定位
  snapshot.py    SQLite 建表、版本整事务替换、版本共存、回读复核
  pipeline.py    编排与 JSON/掩码落盘
  verify.py      验收套件（20 项检查 + 7 个场景）
  cli.py         命令行入口
tests/test_loanpack.py        17 个 unittest
configs/default_config.json    默认确定性配置
scripts/setup_env.sh, run_all.sh
output/                        运行产物（自动生成）
  samples_manifest.json        样本真值清单（长度/任务类型/来源批次）+ 批预算
  samples_raw_input.json       实际装箱原始输入（含固定非法探针）
  run_report.json              完整结果：打包表/事件/清单/核对/比例/业务码
  positions.json               每批位置编号序列与全局下标及核对结果
  mask_checks.json             每批掩码逐块核对结论
  masks/BATCH-XX.npy           每批完整布尔掩码（NumPy 数组）
  consistency_report.json      逐段一致性核对表
  unpacked_lists.json          丢弃/延后清单 + 全部重试事件 + 覆盖核对
  edge_scenarios_report.json   7 个边界场景明细
  fault_injection_report.json  位置/掩码篡改后的分歧定位证据
  acceptance_report.json       验收总报告（ok=true，20/20，场景 7/7）
  loanpack_snapshot.db         SQLite 主快照（版本 v_ee70ec86a4e98494）
  snapshot_versions_demo.db    两配置版本共存 + 旧版本回读演示库
  readback_v_*.json            回读还原结果
```

SQLite 表：`snapshot_versions`、`batches`、`segments`（打包表：段起始/结束/
长度/样本/来源批次）、`positions`、`masks`（掩码 uint8 BLOB + sha256）、
`attempt_events`（每次失败的批次/当时剩余预算/样本长度/原因码/结果）、
`unpacked_samples`（`DROPPED_TERMINAL` 与 `DEFERRED_PENDING` 两份清单）、
`illegal_samples`、`consistency_results`、`consistency_summary`、`snapshot_meta`。

## 4. 关键语义

- **装箱（要求 2）**：批次按预算顺序处理；每批按清单规范顺序做首次适配扫描，
  能放入当前剩余预算即连续落段，段起始下标=当前已用长度；段长之和恒 ≤ 批预算。
  样本清单由目标比例做平衡交错（`appearance_diff` 短判别 / `handover_qa`
  中等等问答与超长交接记录），来源借展批次用种子置换循环分配，批次预算顺序
  也由种子洗牌，因此各批自然混合任务类型；报告给出每批计数/ token 比例与
  目标比例偏差。
- **位置编号（要求 3）**：每段 `position_ids = arange(segment_length)`，
  段首归零、段内连续；另存 `global_indices = 0..L-1` 与段 `start_index`
  （全局偏移），映射关系为 `打包下标 = 段 start + 段内位置`。
- **掩码（要求 4）**：`mask[i,j] = 同段(i,j) 且 j <= i`；对角块为下三角
  因果（含对角自关注），块外全 False；形状 `(L,L)`，L=批内段长之和。
  同时提供“段归属广播”和“逐块写入”两条独立构造路径并互相核对。
- **丢弃/延后（要求 5）**：每次装不进都写 `attempt_events`，区分
  `E_OVERSIZE=3001`（样本长度 > 整批预算，类别 A）与
  `E_REMAINING_INSUFFICIENT=3002`（长度 ≤ 预算但 > 当时剩余，类别 B），
  记录批次、`batch_budget`、`remaining_budget`、`sample_length`。
  失败样本进入延后队列在后续批次重试；达到 `max_retries+1` 次尝试，或样本
  长度超过计划内最大批预算（`PERMANENT_OVERSIZE`）时写终态丢弃清单；
  批处理结束仍在队列的写延后清单。两清单按样本 id 互不重叠，且与已装批
  三者并集恰好覆盖全部合法样本（`coverage_check`）。
- **一致性比对（要求 6）**：`reference.py` 对每个合法样本在不打包状态下
  独立构造位置/掩码/确定性前向输出；打包侧从批次数组切出段切片与批级
  前向输出逐字段比对，顺序为位置编号 → 掩码 → 段输出。分歧时输出
  批次、批序号、段序号、样本、段内位置（掩码为块内 row/col）与字段名，
  业务码 `E_DIFF_POS=4101`、`E_DIFF_MASK=4102`（输出数值为 `E_DIFF_OUTPUT=4103`）。
  干净运行 56/56 段全部 MATCH；故障注入证明定位准确。
- **快照版本（要求 7）**：`version_id = v_<sha256(canonical config)[:16]>`，
  并记录批预算计划与样本清单的 sha256。同配置重跑在一个事务内按版本
  删除全部子表行后整体重建（幂等替换，行数不变）；不同配置摘要生成不同
  版本共存于同一 DB，`readback` 可还原旧版本的位置序列、掩码、丢弃原因
  与延后清单并重新通过不变量复核。
- **异常边界（要求 8）**：非法条目（长度 0/负/非整数或布尔、未知任务类型、
  重复 sample_id、缺 id）分别给 `2001–2005` 业务码，记录原始条目与
  `skip_reason_stats` 后跳过，其余样本继续；预算为 0/过小给
  `E_BUDGET_EMPTY_CAPACITY=3003`，负/非整数预算给 `E_BUDGET_INVALID=3004`，
  全部为确定结果且不崩溃。默认运行即注入 8 条固定探针：7 条非法被跳过、
  1 条合法重复探针的首次出现正常装箱。

## 5. 本次默认配置的验收结果（种子 20261202）

```
version              : v_ee70ec86a4e98494
输入条目              : 68（60 生成样本 + 8 探针）；合法 61，非法跳过 7
批次                 : 16（13 个非空，6 个含两种任务类型）
装箱                 : 56 段全部入批；used ≤ budget 全部成立
未入批               : 终态丢弃 2（SMP-0007 len2016、SMP-0028 len2115，
                       均 E_OVERSIZE/PERMANENT_OVERSIZE，首批剩余分别 455/7）
                       延后待续 3（SMP-0031/0035/0042，各重试 16 次）
重试事件             : 243（E_OVERSIZE 70，E_REMAINING_INSUFFICIENT 173；
                       含 SMP-0012、SMP-0017、SMP-0024 等失败后后续批次装成功）
一致性               : 56/56 段 MATCH，reference 覆盖 61 个样本
验收                 : acceptance_report.json -> ok=true，20/20 检查通过；
                       7/7 边界场景通过；17/17 单元测试通过
重复运行             : 两次 run 的 run_report/manifest/positions sha256 完全相同；
                       同版本快照重跑后版本数仍为 1、各表行数不变
快照回读             : readback v_ee70ec86a4e98494 -> readback_all_ok=true，
                       2 条丢弃原因与 3 条延后记录完整还原；
                       snapshot_versions_demo.db 中两版本共存且旧版本可回读
```

边界场景（`output/edge_scenarios_report.json`）逐一覆盖验收口径：
恰好填满 60=10+20+30（段首在 10/30 归零）、单样本超长+后续批重试成功+
超计划最大预算终态丢弃、剩余 8 < 12 的类别 B 丢弃与重试恢复、
相邻段 [8,12,5] 的边界归零与跨段掩码全 False（并与旧的全序列因果掩码
对照证明越界关注已消除）、零/负/过小预算、7 类非法输入统计、
故障注入定位首个分歧（位置篡改 -> `E_DIFF_POS` 段内位置 2；
掩码篡改 -> `E_DIFF_MASK` 块内 (1,0)）。

## 6. 复现实验与扩展

- 改种子/档位/预算比例/`max_retries` 后运行 `verify`，会生成新的
  `version_id` 并在同一 SQLite 中与旧版本共存；用
  `venv/bin/python run_pipeline.py versions` 与 `--version <vid> readback`
  对比历史版本。
- 也可把自有输入写成 `{"entries": [...]}` JSON（字段 `sample_id`、
  `token_length`、`task_type`、`source_loan_batch`），用
  `loanpack.samples.validate_entries` + `loanpack.pipeline.execute_pipeline`
  接入；预算用 `loanpack.samples.BatchBudget` 显式给出。
- 业务码集中在 `loanpack/errors.py`，新增原因码只需在 `CODE_NAME` 注册。

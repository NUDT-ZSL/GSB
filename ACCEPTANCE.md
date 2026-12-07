# 验收自检结果

运行环境（本机实测）：Linux / WSL Ubuntu 26.04，Python 3.14.4
（`/home/liang/.feedback/python-base/bin/python3`），NumPy 2.5.5，SQLite 3.46.1，pytest 9.2.0。

复现命令（仓库根目录）：

```bash
bash scripts/setup_env.sh     # 依赖已就绪时直接跳过；否则建 .venv 安装 numpy
python3 run.py verify         # 15/15 项验收检查通过，退出码 0
python3 -m pytest -q          # 12/12 测试通过
bash scripts/run_demo.sh      # env-check → verify → generate → run → query 全链路，退出码 0
```

最近一次 `python3 run.py verify`：**15/15 项全部 PASS**，明细机器可读结果在
`verify_work/verify_report.json`；`python3 -m pytest -q`：**12 passed**。

## 验收点与结果

| 检查 | 内容 | 实测 | 结论 |
| --- | --- | --- | --- |
| ENV-01 | Python/NumPy/SQLite 环境 | 3.14.4 / 2.5.5 / 3.46.1 | 通过 |
| GEN-01 | 固定种子确定性生成 | seed=20261208，10 块；两次生成 JSON 与落盘文件 SHA 级一致（`diff -r` 无差异） | 通过 |
| GEN-02 | 样本规模与内嵌预期 | 840 行、482 异常、10 个列车阶段，计数与配方预期逐项相等 | 通过 |
| SCH-01 | 三版本差异读取与编解码 | `train_no/train_id/train_num`；`1/2/3`、`R/B/M`、`REALTIME/BACKFILL/MANUAL`；整型位图↔V2 反转十六进制 `"02"`↔V3 `["metric"]` 均归一到规范位 `1<<4`；跨版本污染 `"B"`@v1 → `UNK` | 通过 |
| GEN-03 | 特殊样本结构 | v1/v2/v3 全覆盖；`BLK-08` 空块 0 行；`BLK-02` 40 行全异常（全选）；`BLK-10` 40 行全正常（全不选）；空值段 112 行；补传乱序不变量 0 违例 | 通过 |
| CAS-01 | 选择率排序与初始向量 | 估算选择率 0.360 / 0.968 / 0.992，链序 `L_SIGNAL → L_SOURCE → L_IDENTITY`（升序） | 通过 |
| CAS-02 | 行号位图与字节数 | 每级 `bitmap_hex` 长度 = `2*ceil(n/8)`，`vector_bytes=ceil(n/8)`，反解位图与存活向量一致 | 通过 |
| CAS-03 | 向量路径 vs 独立逐行重算 | 10 个列车阶段计数 + 3 档批规模 × 全部批次 × 3 级位图，`diff_count=0`，无首个不一致 | 通过 |
| CAS-04 | 三向计数核对 | 向量 = 独立逐行 = 生成器内嵌预期，10/10 阶段 `OK`，`overall_ok=true` | 通过 |
| CAS-05 | 补传行不误清 | 预期异常补传行 246 条，正确链路上保留 246，误清 0（补传密集阶段 `T-003/TURN`：90 入级 → 信号级存活 78 → 来源/身份级 78/78） | 通过 |
| BAT-01 | 批次状态与批规模唯一变量 | bs=32 状态 `{empty:1, all_selected:10, none_selected:7, partial:14}`；bs=64 `{1,3,2,12}`；bs=128 `{1,1,2,9}`；空块恒为 `empty`、`BLK-02` 批恒 `all_selected`、`BLK-10` 批恒 `none_selected`；三档命中行号集合逐块相等 | 通过 |
| SCHD-01 | 分区重切与失败重试范围 | P=4：第 1 轮覆盖分片 `[1,2]`（p01=`T-002/ARR`、p02=`T-002/DEP`）；P=8：第 1 轮 `[2,5]`（p02=`T-002/ARR`、p05=`T-003/TURN` 补传密集块），第 2 轮 `[5]`；`cascade#p02` 重试 1 次、`cascade#p05` 重试 2 次；其余 6 个 cascade 分片均仅 1 次成功尝试 | 通过 |
| SCHD-02 | 断点续跑复用 | 同一 SQLite 以 `--resume` 重跑 P=4/P=8，复用已成功任务 13/13 与 25/25，无新增执行 | 通过 |
| DB-01 | SQLite 回看 | `count_evidence` 10 行；`level_account` 中 `T-003/TURN` 3 级账目含估算选择率/位图/补传追踪；P=8 `retry_round` 为 `[[2,5],[5]]`；`batch_sequence` 含 `T-004/DEPOT` 的 `empty` 批；`comparison_diff` 为空 | 通过 |
| DIFF-01 | 故障注入与首个不一致定位 | 注入「`L_SOURCE` 强制清补传位」缺陷后，独立比对捕获 86 处差异；首个不一致批号 `GSB-PEAK-20261208-MUT:bs32:BLK-01:b0002`、过滤级 `L_SOURCE`，差异行全部为补传行；故障路径下 `T-003/TURN` 计数 110 → 32，复现“补传密集阶段明显偏低且可定位收缩级” | 通过 |

## 列车-作业阶段异常计数（三向一致）

| 列车 | 作业阶段 | 向量选择传播 | 独立逐行重算 | 生成器内嵌预期 |
| --- | --- | ---: | ---: | ---: |
| T-001 | ARR 到达检查（v1） | 66 | 66 | 66 |
| T-001 | TURN 折返巡检（v2，全选块） | 40 | 40 | 40 |
| T-002 | ARR 到达检查（v2） | 78 | 78 | 78 |
| T-002 | DEP 始发检查（v3） | 94 | 94 | 94 |
| T-003 | TURN 折返巡检（v3，补传密集） | 110 | 110 | 110 |
| T-003 | ARR 到达检查（v1） | 42 | 42 | 42 |
| T-004 | TURN 折返巡检（v2） | 34 | 34 | 34 |
| T-004 | DEPOT 库内检修（v3，空块） | 0 | 0 | 0 |
| T-005 | DEP 始发检查（v1） | 18 | 18 | 18 |
| T-005 | ARR 到达检查（v3，全不选块） | 0 | 0 | 0 |
| 合计 | 10 个列车阶段 / 10 个列式块 / 840 行 | 482 | 482 | 482 |

实测谓词选择率（全量 840 行独立求值）：`L_SIGNAL` 真/假/未知 = 549/280/11
（11 条为「检测项为空」的身份脏行，三值逻辑返回 UNKNOWN 并在信号级显式收缩）；
`L_SOURCE` 真 = 801（39 条跨版本污染标记进隔离）；`L_IDENTITY` 真 = 801
（39 条身份不完整）。级联终态 549 − 39（来源级）− 28（身份级，检测项为空的 11 条
已在信号级以 UNKNOWN 收缩）= 482，与预期闭合。

## 调度重试账目（指定分片失败样本）

配置 `configs/sample_config.json` 的 `scheduling.failure_events` 内嵌 4 个事件，
生成器 `expectations.json -> schedule` 同步内嵌预期，验收逐项核对：

- 分区数 4 计划（块按行数均衡切 4 片）：事件 `partition_range:[1,2]` 首轮失败
  → 重试第 1 轮覆盖分片 `[1,2]`（`cascade#p01`、`cascade#p02`，各重试 1 次）→ 成功。
- 分区数 8 计划：`partition:2` 首轮失败（槽位不足）→ 第 1 轮；`partition:5`
  第 1 次失败（补传密集段数据问题）且第 2 次尝试再失败（槽位不足）→
  第 1 轮覆盖 `[2,5]`、第 2 轮覆盖 `[5]`（`cascade#p05` 共 2 次重试，第 3 次成功）。
- 已完成分片结果即时写入 `shard_result` 与 `task_attempt`；续跑时 25/25 任务复用。

## 工程与复现

- 测试：`tests/test_ckpt.py` 共 12 个用例，覆盖编解码、确定性、三向计数、
  批次状态/跨档不变量、补传保留、故障定位、调度重试/续跑、SQLite 查询与 CLI 子进程。
- 产物：`reports/latest_report.json` 为最近一次完整报告（含每级位图 hex、
  逐批序列、证据链、调度账本）；`data/gsb_ledger.db` 为 SQLite 账目库；
  `data/gsb-peak-20261208/blocks.json` 与 `expectations.json` 为生成样本；
  `verify_work/verify.db` 为验收独立库。运行产物目录已在 `.gitignore` 忽略，
  均可由上述命令确定性重建。
- CLI 回看示例：

```bash
python3 run.py query --kind counts
python3 run.py query --kind levels --train T-003 --stage TURN
python3 run.py query --kind batches --train T-001 --stage TURN --batch-size 32
python3 run.py query --kind retries --partition-count 8
python3 run.py query --kind diffs
```

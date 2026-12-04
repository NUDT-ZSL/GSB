# 零售门店终端限量回填内核 · 运行手册

本项目使用 Python 3 标准库（`argparse`、`sqlite3`、`json`、`pathlib`、`signal` 等），不需要联网、第三方包、外部数据库或 GPU。推荐在 WSL Ubuntu 中从项目根目录执行。

## 一键验收

```bash
cd /home/liang/feedback/uid42a8691e-default-910
python3 --version
python3 -m retail_backfill.cli --version
bash scripts/acceptance.sh
```

`scripts/acceptance.sh` 会依次执行编译、10 个单元测试、固定种子样本生成、持有视图/落后矩阵/批次计划、主流水线、诊断校验、故障注入、端到端验收，以及独立 SIGINT 中断恢复演示。成功末尾输出 `ALL_SCRIPT_CHECKS_OK`。

## 从零生成样本并运行

```bash
# 固定种子 20261205，生成 samples/generated/
python3 main.py generate-sample --out samples/generated --seed 20261205

# 可复核持有视图与落后矩阵
python3 main.py inspect --input samples/generated
python3 main.py analyze --input samples/generated --workdir runtime
python3 main.py plan --input samples/generated --output runtime/reports/batch_plan.json

# 完整执行：事件推进、排序、预算冻结、回填核对、SQLite/检查点落盘
python3 main.py run --input samples/generated --workdir runtime/main --restart

# 诊断与开门判定
python3 main.py diagnose --workdir runtime/main --validate
```

主要产物：

- `samples/generated/`：固定种子原始样本；内核只读取该目录，不写入。
- `runtime/main/state/backfill.db`：终端、分片、批次、结果、账目、事件和全局序号。
- `runtime/main/checkpoints/checkpoint.json`：版本化原子检查点。
- `runtime/main/reports/lag_matrix.json`、`lag_matrix.csv`：逐分片序号差量与落后矩阵。
- `runtime/main/reports/batch_plan.json`：带宽约束下的初始批次顺序。
- `runtime/main/reports/run_report.json`、`diagnosis.json`、`diagnosis.md`：批次依据、限速、冻结/释放、重试、最终一致性和开门结论。
- `runtime/acceptance/acceptance_report.json`：21 项端到端验收记录。

## SIGINT 与重启恢复复现

自动脚本：

```bash
bash scripts/interrupt_recovery_demo.sh
```

手动等价流程：

```bash
python3 main.py run --input samples/generated --workdir runtime/interrupt-demo \
  --restart --shard-delay 0.08 &
PID=$!

# 等 runtime/interrupt-demo/checkpoints/checkpoint.json 中
# last_committed_batch_seq >= 1 后：
kill -INT "$PID"
wait "$PID"   # 预期退出码 130

cat runtime/interrupt-demo/reports/recovery_summary.json

# 同一工作区续跑；已提交批次不重放，未提交当前批次整体回滚后幂等重试
python3 main.py run --input samples/generated --workdir runtime/interrupt-demo
python3 main.py diagnose --workdir runtime/interrupt-demo --validate
```

信号处理只在批次/分片安全点检查停止标志；SQLite 批次事务原子提交，全局批次序号在分片与终端状态之后更新。检查点使用 `rb-checkpoint/1` 与 SQLite `PRAGMA user_version=1`；版本不匹配时旧状态归档到 `archive/version-mismatch-*` 并整段重算。

## 故障注入稳定错误码

```bash
python3 main.py fault-check --workdir runtime/fault-check
```

覆盖并断言：

| 注入场景 | 稳定业务码 |
| --- | --- |
| 截断/损坏检查点 JSON | `E_CHECKPOINT_TRUNCATED` |
| 检查点版本或 schema 不匹配 | `E_CHECKPOINT_VERSION_MISMATCH` |
| 冻结金额超过预算上限 | `E_BUDGET_OVER_LIMIT` |
| 两终端互相声明对方为源站 | `E_DEPENDENCY_CYCLE`，返回 `TC1 -> TC2 -> TC1` 路径 |
| 清单重复 `shard_id` | `E_MANIFEST_DUPLICATE_SHARD` |
| 摘要长度非法 | `E_DIGEST_LENGTH_INVALID` |
| 同终端提交序号回退 | `E_SEQ_REGRESSION` |

也可直接对成环样本运行：

```bash
python3 main.py run --input runtime/fault-check/cycle_input --workdir runtime/cycle-demo
echo $?   # 2，且不会进入批次执行
```

## 业务规则实现口径

- 落后判定：对每个分片比较 `shard.commit_seq > terminal.last_commit_seq`，差量为二者之差；不使用终端编号或列表位置。
- 落后等级：`L4_CRITICAL >= 0.75`、`L3_HIGH >= 0.50`、`L2_MEDIUM >= 0.25`、`L1_LOW > 0`、`L0_CLEAR = 0`，比例为落后分片数/该终端分片总数。
- 排序键：`urgency_weight DESC, lag_count DESC, lag_level_rank DESC, terminal_id ASC`；同紧迫度严格先按落后分片数降序。
- 单批约束：批内分片总字节数不得超过 `policy.batch_bandwidth_bytes`；超限分片会报 `E_SHARD_EXCEEDS_BANDWIDTH`，不静默切分单个分片。
- 预算账目：批次开始按分片字节冻结；批次提交后释放冻结并结算为源站读取消耗；预算追加事件只提高后续上限，不改写旧账目。任意账目行均校验 `consumed + frozen <= cap_after`。
- 摘要核对：模拟接收摘要等于源期望才标记 `REPAIRED`；`DIGEST_MISMATCH` 与 `MISSING` 保持未修复并进入后续批次重试。
- 事件边界：`terminal_online`、`terminal_offline`、`budget_append` 均在批次提交后的下一边界生效；T07 初始离线并在逻辑时刻 1 接入，T05 在时刻 3 掉线、时刻 6 恢复，预算在时刻 2 追加。

## 验收结论位置

- 总验收：`runtime/acceptance/acceptance_report.json`，当前固定种子下 21 项全部通过。
- 主样本诊断：`runtime/main/reports/diagnosis.md`，开门判定为 `OPEN_FOR_MORNING_BRIEFING`。
- 自动化测试：`python3 -m unittest discover -s tests -v`，10 个测试全部通过。

# 油气管线 Outbox 内核

这是一个仅依赖 Python 标准库、可完全本地复现的 Outbox 演示项目。它把调度指令与对应输送事件放入同一个 SQLite 事务，提交后由独立发布器按出站表位点顺序发布；失败、中断、重复/乱序回执和事务回滚均有确定性故障注入与验收入口。

## 环境

- Linux / WSL Ubuntu
- Python 3.10+
- 仅使用 `sqlite3`、`json`、`argparse`、`random`、`unittest` 等标准库
- 不访问网络、真实站场或真实管线数据

## 快速开始

在工作目录执行：

```bash
chmod +x run_scenarios.sh
./run_scenarios.sh
python3 -m unittest discover -s tests -v
```

`run_scenarios.sh` 使用固定种子 `20260301`、固定条数 `8`，依次清空并重建四个场景数据库：

```text
artifacts/scenarios/normal.db
artifacts/scenarios/failure.db
artifacts/scenarios/duplicate.db
artifacts/scenarios/rollback.db
```

每个场景同时生成完整 JSON 报告：

```text
artifacts/scenarios/normal-report.json
artifacts/scenarios/failure-report.json
artifacts/scenarios/duplicate-report.json
artifacts/scenarios/rollback-report.json
```

报告包含生成指令流、原子写入对照、发布明细、位点推进、补偿清单、回执去重、三端核对和区段/站场摘要。

## 项目文件

| 文件 | 作用 |
| --- | --- |
| `generator.py` | 确定性指令流与回执生成器，也是 JSONL/SQLite 入库入口 |
| `receipts.py` | 从已发送事件单独生成并写入重复/乱序站场回执 |
| `schema.sql` | 指令表、出站事件表、发布位点表、发布尝试表和回执表建表脚本 |
| `outbox_db.py` | 原子事务写入、回滚注入、查询和对照报告 |
| `station.py` | 本地模拟站场终端，无网络访问 |
| `publisher.py` | 按位点顺序发布、失败/中断续发入口 |
| `verifier.py` | 回执去重、三端一致性核对、送达摘要入口 |
| `scenario_runner.py` | 固定种子四场景一键验收 |
| `tests/test_outbox.py` | 标准库 `unittest` 验收测试 |

## 确定性指令流契约

### 参数

- `seed`：`0..2147483647`
- `count`：`1..9999`
- 使用 `random.Random(seed)`

### 固定池及选择顺序

管线区段及站场，按以下顺序：

```text
0 "西气东输一线-甘宁段": "GS-101", "GS-102", "GS-103"
1 "西气东输二线-宁陕段": "NS-201", "NS-202", "NS-203"
2 "西部原油管道-河西段": "HX-301", "HX-302", "HX-303"
3 "川气东送-鄂西段": "EX-401", "EX-402", "EX-403"
```

动作类型顺序：

```text
"调峰增输", "分输", "流程切换", "压力平衡"
```

目标流量池为 `100, 125, 150, ..., 1200` 立方米/小时（步长 `25`，共 45 个值）。

操作员顺序：

```text
"调度员-张岚", "调度员-李轲", "调度员-王宁", "调度员-赵川"
```

对每个 `event_seq = 1..count`，严格按以下顺序从同一个 RNG 取值：

1. `section_index = randrange(4)`
2. `station_index = randrange(3)`
3. `action_index = randrange(4)`
4. `flow_index = randrange(45)`
5. `jitter_minutes = randrange(0, 10)`
6. `operator_index = randrange(4)`

### 字段公式

- `instruction_id = f"CMD-{seed:010d}-{event_seq:04d}"`
- `event_seq`：从 1 开始逐条加 1
- `effective_at = 2026-03-01T08:00:00+08:00 + 15*(event_seq-1) 分钟 + jitter_minutes`
- 时间使用 `datetime.isoformat(timespec="seconds")`

JSONL 输出示例：

```json
{"instruction_id":"CMD-0020260301-0001","event_seq":1,"pipeline_section":"西部原油管道-河西段","station_code":"HX-303","action_type":"分输","target_flow_m3h":325,"effective_at":"2026-03-01T08:04:00+08:00","operator":"调度员-赵川"}
```

JSONL 每条记录字段顺序固定，使用 UTF-8、`ensure_ascii=False`、紧凑分隔符 `,` 与 `:`。同一种子、条数下，逐行、逐字段相同。

### 字段含义

| 字段 | 含义 |
| --- | --- |
| `instruction_id` | 唯一调度指令号 |
| `event_seq` | 指令对应输送事件的显式递增序号 |
| `pipeline_section` | 管线区段 |
| `station_code` | 站场编码，必属于对应区段 |
| `action_type` | 调峰、分输、切换等动作类型 |
| `target_flow_m3h` | 目标流量，立方米/小时 |
| `effective_at` | 生效时刻，含 `+08:00` 时区 |
| `operator` | 操作员 |

出站事件负载为上述字段的 JSON，再加 `"event_type":"输送指令"`；数据库中使用排序键和紧凑分隔符保存为规范化 JSON。

## SQLite 结构

主要表：

- `instructions`：已提交调度指令，`instruction_id` 主键，`event_seq` 唯一。
- `outbox_events`：出站事件，`position` 自增位点；`event_seq`、`instruction_id` 唯一；`send_status` 初始为 `未发送`，成功后为 `已发送`。
- `publisher_state`：单行位点状态，`last_sent_position` 为最后成功发布的出站位点，初始为 0。
- `publish_attempts`：发布尝试审计记录，结果为 `成功` 或 `失败`。
- `station_receipts`：按到达顺序保存原始站场回执，允许同一 `(instruction_id, event_seq)` 重复出现。

注意：

- `position` 是出站表物理发布顺序。
- `event_seq` 是生成器给出的指令事件序号。
- 两者不能混用；发布器严格按 `position` 顺序推进。

## 原子写入与回滚

每条指令执行一个 `BEGIN IMMEDIATE ... COMMIT` 事务：

1. 写 `instructions`。
2. 写 `outbox_events`，状态固定为 `未发送`。
3. 任一步失败或注入回滚时整体 `ROLLBACK`。

SQLite 入库方式：

```bash
python3 generator.py \
  --seed 20260301 \
  --count 8 \
  --format sqlite \
  --db outbox.db \
  --reset
```

指定事件回滚：

```bash
python3 generator.py \
  --seed 20260301 \
  --count 8 \
  --format sqlite \
  --db outbox.db \
  --reset \
  --rollback-event-seq 2
```

提交后会打印指令与出站事件对照表，并核对条数和指令号集合完全一致。回滚场景还会单独证明目标指令号在两张表中均不存在，且发布位点不变。

## 发布器

```bash
python3 publisher.py --db outbox.db --seed 20260301
```

发布器每次只取全表 `position` 最小的一条 `未发送` 事件。成功后，在同一个事务中：

1. 将事件改为 `已发送`。
2. 将 `last_sent_position` 推进到该 `position`。
3. 写入成功尝试记录。

失败时只记录失败尝试，不推进位点并立即停止。若启动时发现存在 `position <= last_sent_position` 的未发送事件，发布器会拒绝运行，防止静默跳过。

失败注入：

```bash
python3 publisher.py \
  --db outbox.db \
  --seed 20260301 \
  --failure-event-seq 2 \
  --failure-attempts 1
```

`--failure-attempts 1` 表示仅首次尝试失败，下一次运行从失败位点继续并成功。

中断注入：

```bash
python3 publisher.py \
  --db outbox.db \
  --seed 20260301 \
  --interrupt-after 1
```

中断发生在成功事务提交之后、下一次发布之前，模拟发布器进程停止；再次启动时从最后已发送位点的下一条未发送事件继续。

发布器还有待发送事件时 CLI 返回码为 `1`，全部发完返回 `0`。

## 模拟站场终端

`station.py` 中的 `MockStationTerminal` 只在进程内运行：

- 正常模式全部成功并返回成功回执。
- `failure_plan` 可让指定 `event_seq` 在指定尝试次数失败。
- `failure_rate` 由 `seed + event_seq + attempt + station_code` 派生随机判定。
- 不打开 socket、不访问 URL、不连接真实调度终端。

失败续发场景由 `seed_transient_failure_plan()` 选一个中间事件，第一次尝试失败、续发成功，并保证失败前后都还有事件可推进。

单独生成回执：

```bash
python3 receipts.py \
  --db outbox.db \
  --seed 20260301 \
  --duplicates 3 \
  --shuffle \
  --duplicate-exec-result 失败
```

该入口只读取 `send_status='已发送'` 的出站事件，生成回执后写入 `station_receipts`；重复副本与乱序不影响去重规则。

## 回执去重与三端核对

```bash
python3 verifier.py --db outbox.db
python3 verifier.py --db outbox.db --section receipts
python3 verifier.py --db outbox.db --section consistency
python3 verifier.py --db outbox.db --section summary
python3 verifier.py --db outbox.db --json
```

去重键固定为 `(instruction_id, event_seq)`，按 `receipt_id` 到达顺序处理：

- 同一键只保留第一条到达的回执。
- 后续重复回执只记录为重复，不改变首次 `exec_result`。
- 输出保留回执 ID、被忽略回执 ID、首次结果和被忽略结果。

三端核对逐条检查已提交指令：

- 未发送：出站事件未标记 `已发送`。
- 发送无回执：已发送但不存在对应回执。
- 回执重复：同一 `(instruction_id, event_seq)` 到达超过一条回执。

报告输出未送达指令清单、全部不一致清单、各类计数、首个不一致指令号。`--fail-on-inconsistent` 可在存在不一致时返回 `1`；默认只输出报告并返回 `0`。

## 送达摘要

摘要按 `pipeline_section + station_code` 分组，统计：

- 已提交指令数
- 已发送事件数
- 去重后的已确认回执数

确认回执只统计已发送事件，从结构上保证：

```text
confirmed_receipt_count <= sent_event_count <= submitted_count
```

## 四场景验收

```bash
python3 scenario_runner.py \
  --seed 20260301 \
  --count 8 \
  --scenario all \
  --out-dir artifacts/scenarios
```

场景说明：

- `normal`：全部原子入库、全部成功发布、无重复回执，三端一致。
- `failure`：固定种子选中中间事件首次失败；第一次运行停在失败位点，第二次运行成功一条后模拟中断，第三次运行完成续发。报告包含补偿清单、失败位置、中断位置和全程成功位点序列，并验证不跳事件、不重复发布。
- `duplicate`：正常发布后注入 3 条结果冲突的重复回执并乱序到达。去重保留最先到达结果，三端报告标记 `回执重复`，摘要仍满足不变量。
- `rollback`：先提交并发布目标指令之前的记录，再对目标指令事务注入回滚。目标指令在两表中均不存在，发布位点不因该事务推进；之后继续写入和发布其余记录。

固定种子 `20260301`、`8` 条时，四场景检查全部通过。`duplicate` 场景按设计存在重复回执，因此其三端报告 `all_consistent=false`，这是该场景预期的不一致类型，不代表验收失败。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 固定种子逐字段确定性
- 指令/事件原子写入与目标事务回滚
- 失败、中断、续发不跳过且不重复
- 乱序重复回执首次结果保留
- 未发送、发送无回执、回执重复分类
- 摘要 `confirmed <= sent <= submitted`
- 四个固定种子场景完整验收

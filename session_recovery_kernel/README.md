# 开放制造实验室会话恢复内核

该项目是一个仅依赖 Python 标准库、可在 WSL/Linux 本地运行的共享加工设备
控制事件恢复内核。它用固定种子生成多设备、多会话的控制事件流和断线重连
脚本，将每个会话的未确认事件、累计确认位点、断线快照和恢复报告写入
SQLite，并在重连或进程重启后按事件序号续投。

## 快速开始

```bash
cd session_recovery_kernel

# 生成固定种子样本并完整运行、比对、输出报告
python3 main.py demo

# 单独生成样本
python3 main.py generate --seed 20261202

# 从空数据库运行
python3 main.py run --fresh --quiet

# 运行标准库验收测试
cd ..
python3 -m unittest discover -s session_recovery_kernel/tests -v
```

默认产物：

- `data/sample_stream.json`：固定种子事件流与断线/重连序列。
- `runtime/session_kernel.sqlite3`：SQLite 会话状态库。
- `reports/recovery_report.json`：每会话恢复位点、续投序列与异动报告。
- `reports/verification_report.json`：主内核与独立参考仿真的逐事件比对结果。

固定种子默认为 `20261202`。样本包含 4 个设备会话、72 条交错事件和 9 个
断线/重连操作；每个事件都有设备标识、会话标识、会话内严格递增的事件序号
及 JSON 控制指令载荷。

## 恢复语义

- 事件按全局 `stream_index` 消费，按会话内 `event_seq` 持久化。
- 正常连接期间，事件进入该会话未确认队列；带 `ack_requested=true` 的完成
  确认事件执行累计确认，删除所有 `event_seq <= last_ack_seq` 的未确认行。
- 断线操作在同一事务中冻结 `last_ack_seq` 与全局流位点
  `frozen_stream_index`，写入
  `session_snapshots(frozen_ack_seq, frozen_stream_index, frozen_at,
  skipped_after_freeze)`。断线期间总线上的后续事件只进入独立
  `event_catalog` 并增加跳过计数，不进入未确认队列，也不推进确认位点。
- 重连时从 SQLite 读回确认位点和完整未确认队列。队列先按持久化位置检查
  重复或倒序；同时从 `event_catalog` 按冻结流位点补齐断线期间的总线事件，
  使层状态不会因断线被遗漏。若存在异动，则按 `event_seq` 重排、保留每个
  序号的一条事件，并把 `DUPLICATE_EVENT_SEQ` /
  `OUT_OF_ORDER_EVENT_SEQ` 写入恢复报告。
- 续投只取 `event_seq > last_ack_seq` 且尚未续投的行，并严格按
  `event_seq` 升序返回。续投后置 `replay_state=1`，因此重复断线/重连不会
  再次下发同一序号。
- 每个事件的读取、入队、确认、断线、重连、操作日志和流游标更新都在同一
  SQLite 事务中提交，数据库使用 WAL 与 `synchronous=FULL`。进程被
  `SIGKILL` 或 `os._exit` 强制终止后，重启只从最后完整提交的游标继续。

## 常用命令

```bash
# 查看全部会话或指定会话的持久化状态
python3 main.py inspect
python3 main.py inspect --session job-1002

# 重启后打印持久化恢复计划；默认同时重连仍处于断开状态的会话
python3 main.py recover --plan-only
python3 main.py recover

# 诊断操作
python3 main.py disconnect --session job-1002
python3 main.py reconnect --session job-1002

# 重新生成结构化报告 / 执行参考比对
python3 main.py report
python3 main.py verify

# 模拟进程被强制终止
set +e
python3 main.py run --fresh --crash-at-index 30 --quiet
echo $?    # 137
set -e
python3 main.py run --quiet    # 从已提交游标 30 之后继续
```

`--crash-at-index` 在当前事件及同位置操作提交完成后调用 `os._exit(137)`，
用于验证重启恢复，不执行报告收尾。

## 持久化表

- `sessions`：设备、会话、`last_ack_seq`、连接状态、冻结位点/时间、
  `frozen_stream_index`、`last_ingested_seq`、重连次数等。
- `unacked_events`：`event_seq`、`command_json`、载荷类型、持久化位置、
  `replay_state`。事件序号与指令 JSON 分列保存。
- `event_catalog`：按全局流位点保存全部已观测总线事件；断线期间的事件
  暂存在此，重连时按冻结流位点补齐，不提前进入未确认队列。
- `session_snapshots`：冻结确认位点、冻结流位点、冻结时刻、冻结期间跳过
  数量和原因。
- `recovery_episodes`：每次重连的恢复位点、续投序号 JSON、续投数量、
  去重数量和顺序校验结论。
- `recovery_anomalies`：按会话和具体 `event_seq` 保存的修复异动。
- `applied_operations` / `runtime_state`：流操作幂等记录与最后提交的全局
  流位点。
- `diagnostic_operations`：HTTP/CLI 诊断断线与重连操作，供参考仿真按相同
  位点重放，避免接口操作造成伪差异。

`unacked_events` 故意不设置 `(session_id, event_seq)` 唯一约束，以便
`corrupt` 命令或测试直接注入重复/倒序持久化行；正常写入路径通过事务内
查重保证幂等，重连前还会执行一次规范化修复。

## 恢复报告

每个会话报告包含：

- `session_id`、`device_id`、`recovery_point`、`replay_from`。
- `frozen_point`、`frozen_stream_index`、`frozen_at`、
  `skipped_while_frozen`。
- `pending_queue`、`pending_event_count`。
- `replay_sequence`、`replay_event_count`（别名 `replay_count`）。
- `deduplicated_count`、`order_check`、`event_anomalies`。
- `episodes`：每次重连的明细。
- `consistency.checks`：报告、状态表、队列与续投序列的一致性自检。

`order_check` 为 `PASS`（持久化顺序本来就正确）、`REPAIRED`（修复了重复
或倒序）或 `FAIL`（当前队列仍有顺序问题）。

## 独立参考仿真

`reference_sim.py` 不导入主内核，仅用内存列表和集合逐事件重算每个会话的
期望续投序列，并输出与主内核相同结构的事件序号序列。主内核完成运行后：

```bash
python3 main.py verify
# 或单独生成参考结果
python3 reference_sim.py --stream data/sample_stream.json \
  --out reports/reference.json
```

`reports/verification_report.json` 逐会话比较恢复位点、最终未确认队列和每次
重连续投序列。任何差异均记录 `session_id`、`attempt_no`、位置以及
`kernel_event_seq` / `reference_event_seq`。

## 重复/倒序修复演示

固定样本中 `job-1002` 在全局事件 12 后断线、事件 23 后重连。可先只运行到
断线点，注入队列损坏，再继续运行：

```bash
python3 main.py run --fresh --until-index 12 --quiet
python3 main.py corrupt --session job-1002 --duplicate-seq 1 --reverse
python3 main.py run --quiet
```

最终 `job-1002` 的报告中 `deduplicated_count=1`、`order_check="REPAIRED"`，
异动条目会列出重复序号 1 和乱序序号，且续投序列与参考仿真仍逐项一致。

## HTTP 诊断接口

```bash
python3 main.py serve --host 127.0.0.1 --port 8765
```

接口只监听本机，所有响应均在请求时直接从 SQLite 读取：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/health` | 服务、数据库与最后流位点 |
| `GET` | `/sessions` | 所有会话摘要 |
| `GET` | `/sessions/{id}` | 会话完整持久化状态与重连明细 |
| `GET` | `/sessions/{id}/queue` | 当前未确认队列与确认位点 |
| `GET` | `/sessions/{id}/report` | 指定会话恢复报告 |
| `GET` | `/reports` | 全量恢复报告 |
| `POST` | `/sessions/{id}/disconnect` | 冻结指定会话，返回快照后状态 |
| `POST` | `/sessions/{id}/reconnect` | 修复并续投，返回序号序列和报告状态 |

示例：

```bash
curl http://127.0.0.1:8765/sessions/job-1002/queue
curl -X POST -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:8765/sessions/job-1002/disconnect
curl -X POST -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:8765/sessions/job-1002/reconnect
```

诊断断线和重连会写入 `diagnostic_operations`。后续 `verify` 会把它们按当时
的流位点加入参考仿真，因此不会把合法的接口操作误判为续投顺序差异。

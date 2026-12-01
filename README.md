# 航空维修资料分发屏障内核

这是一个只依赖 Python 标准库和 `sqlite3` 的本地确定性内核。它按逻辑时刻重放检验终端加入、退出、心跳和资料确认回执，逐个屏障代次裁定“等待、放行或超时降级”，并生成下一阶段资料下发计划与可追溯的 SQLite 账目。

## 快速运行

需要 Python 3.10 或更高版本，无需安装第三方包。

```bash
python3 main.py \
  --input samples/input.json \
  --events samples/events.jsonl \
  --db barrier_ledger.sqlite3 \
  --report report.json
```

也可以使用模块入口：

```bash
python3 -m barrier -i samples/input.json -e samples/events.jsonl -d ledger.sqlite3
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--input`, `-i` | 固定种子配置 JSON |
| `--events`, `-e` | JSONL 事件流，也接受 JSON 数组或 `{"events": [...]}` |
| `--db`, `-d` | SQLite 账目文件 |
| `--report`, `-r` | 输出完整逐帧 JSON 报告 |
| `--json` | 直接向标准输出打印完整 JSON 报告 |
| `--quiet` | 不打印逐帧文本，仅打印摘要 |
| `--max-events N` | 本次最多再处理 N 条事件，用于演示中断续算 |
| `--reset` | 删除现有账目并从头重放 |

重复使用同一个 `--db` 会自动从已提交的事件游标续算。输入配置或事件流发生变化时，内核会拒绝续算，要求显式使用 `--reset`，避免把两套账目混在一起。

## 固定样本

`samples/input.json` 固定了终端清单、四个资料阶段和 20 个逻辑时间单位的超时阈值。初始在线终端为 `T01/T02/T03`，`T04/T05` 通过事件加入。

`samples/events.jsonl` 覆盖以下人工验收场景：

- 同一逻辑时刻内的退出和回执按 `seq` 逐条重放；
- 首份回执计为到达，重复回执被忽略并输出其 `event_id`；
- 屏障等待中加入当前代次，或仅登记到下一待建代次；
- 退出后未到达成员数归零，立即以退出为触因放行；
- 超过超时阈值后降级放行，只向已确认终端下发下一阶段任务；
- 落后终端迟到补确认，只销账待补记录，不重复下发任务；
- 分两次处理同一数据库，最终结果与一次连续运行完全一致。

样本的确定性结果：

| 代次 | 阶段 | 放行时刻 | 触因 | 落后终端 |
| --- | --- | --- | --- | --- |
| `S01-G001` | 图纸 | 2 | `all_confirmed` | 无 |
| `S02-G002` | 检测规程 | 4 | `member_exit` | 无 |
| `S03-G003` | 放行单 | 24 | `timeout_degraded` | `T04` |
| `S04-G004` | 复检放行 | 26 | `all_confirmed` | 无 |

最终共生成 10 条下发任务，`T04` 不会被下发阶段 4 任务。

## 输入格式

### 配置

```json
{
  "seed": 20261202,
  "start_time": 0,
  "timeout_ticks": 20,
  "terminals": [
    {"id": "T01", "name": "一号检验终端", "online": true},
    {"id": "T04", "name": "四号检验终端", "online": false}
  ],
  "stages": [
    {"no": 1, "code": "DRAWING", "name": "图纸"},
    {"no": 2, "code": "PROCEDURE", "name": "检测规程"},
    {"no": 3, "code": "RELEASE", "name": "放行单"}
  ]
}
```

约束：

- `terminals` 至少包含一台初始在线终端；
- `stages[].no` 必须从 1 开始连续递增；
- `timeout_ticks` 是正数，屏障从打开时刻起计算 `opened_at + timeout_ticks`；
- 逻辑时刻为 JSON 数字，可用整数或小数。

### 事件

事件文件每行一个 JSON 对象：

```json
{"event_id":"E001","logical_time":1,"seq":1,"type":"ack","terminal_id":"T01","stage_no":1}
{"event_id":"E002","logical_time":1,"seq":2,"type":"join","terminal_id":"T04","stage_position":"current"}
{"event_id":"E003","logical_time":2,"seq":1,"type":"leave","terminal_id":"T02"}
{"event_id":"E004","logical_time":3,"seq":1,"type":"heartbeat","terminal_id":"T01","status":"online"}
```

事件先按 `(logical_time, seq, 文件行号)` 排序，再以 1 为起始编号重放。同一时刻 `seq` 不能重复。`event_id` 也必须唯一；省略时会自动生成 `E000001` 形式编号。

支持的事件类型：

| `type` | 关键字段 | 行为 |
| --- | --- | --- |
| `join` | `stage_position`, `stage_no` | 加入当前代次，或登记到下一待建代次 |
| `leave` | 无 | 从参与集合和待建队列移除 |
| `heartbeat` | `status` | 正常心跳只更新在线时间；`lost/offline/timeout` 按掉线退出处理 |
| `ack` | `stage_no` 可选 | 记录当前阶段首份回执；显式旧阶段用于迟到补确认 |

`stage_position` 支持：

- `current`：加入当前开放代次，状态重置为待确认；重连终端也必须重新确认；
- `next`：只登记到下一待建代次队列，当前代次的参与集合、到达记录和落后清单均不变。

不写 `stage_position` 时，`stage_no` 等于当前阶段则加入当前代次；大于当前阶段则进入待建队列。`stage_no` 超过下一阶段时也会排队，等推进到该阶段再并入。

## 屏障与下发语义

### 代次

代次编号格式为 `S{阶段号}-G{全局代次序号}`，例如 `S03-G003`。每个代次独立维护：

- 参与成员及 `pending/arrived/exited` 状态；
- 每个成员的首份回执事件和到达时刻；
- 重复回执标识；
- 放行触因、放行时刻和落后终端清单；
- 下一阶段任务下发计划。

### 首份回执与重复回执

只有当前代次参与集合内的成员能累计到达。一个成员针对当前阶段的第一份回执被接受；后续同阶段回执只记录为被忽略的重复回执，不改变到达数。

### 退出与重连

成员退出后立刻从当前参与集合移除，并重新裁定：

- 若待确认成员数变为 0，立刻以 `member_exit` 放行；
- 若仍有待确认成员，则继续保持 `waiting` 并刷新落后终端清单。

掉线终端重连并重新加入当前代次时，会以 `pending` 状态补录，避免“掉线又重连后旧放行条件仍被误用”。

### 超时边界

超时按事件驱动处理：

- 若下一事件的逻辑时刻严格晚于截止时刻，内核先在该截止时刻生成超时降级帧，再处理事件；
- 若事件恰好发生在截止时刻，先按 `seq` 处理完该时刻全部事件；仍未满足全确认时才在时刻末尾降级；
- 时间流结束于截止时刻之前时，不会凭空推进时钟。

降级放行帧会冻结落后终端清单。下一阶段任务只发给该代次中已到达的终端；若存在声明加入下一阶段的排队成员，该成员会随下一阶段代次建立并收到对应阶段任务，但它不会回写当前代次到达记录。

逐帧 `state` 取值为 `waiting / released / degraded`；SQLite 中未完成代次的内部状态仍记为 `open`，便于续算。

### 迟到补确认

超时降级后，落后终端可携带原 `stage_no` 发送回执。迟到回执只更新原代次的待补确认记录：

- 原代次保持 `degraded`；
- `pending_confirmations.resolved_at` 与 `late_ack_event_id` 被写入；
- 不重新生成该阶段任务，也不影响已完成的下一阶段任务；
- 再次回执会作为重复回执忽略。

### 任务幂等

`dispatch_tasks` 对 `(terminal_id, stage_no)` 建唯一约束。即使终端多次加入、重连或回执迟到，同一终端的同一阶段最多下发一次。

## SQLite 账目

主要表：

| 表 | 内容 |
| --- | --- |
| `meta` | 输入/事件流指纹、运行态快照、schema 版本 |
| `generations` | 每个代次的参与成员、到达/退出明细、放行依据、触因、时刻、落后清单 |
| `generation_members` | 每个代次成员的最新状态和完整明细 JSON |
| `dispatch_tasks` | 去重后的下发计划 |
| `pending_confirmations` | 降级后的待补确认与销账记录 |
| `frames` | 每个事件或超时裁定后的状态快照 JSON |
| `processed_events` | 已提交的事件游标，用于中断续算 |

每个事件在一个 SQLite 事务中完成“状态变更、帧写入、任务/补确认写入、运行态保存”。进程在任意位置中断时，要么该事件完整提交，要么完整回滚。

## 中断续算演示

第一次只处理 7 条事件：

```bash
python3 main.py \
  --input samples/input.json \
  --events samples/events.jsonl \
  --db demo.sqlite3 \
  --max-events 7
```

再次使用同一个 `--db` 和相同输入即可续算：

```bash
python3 main.py \
  --input samples/input.json \
  --events samples/events.jsonl \
  --db demo.sqlite3 \
  --report demo-report.json
```

测试会把“一次连续运行”与“7 条后中断再续算”的完整报告做深度相等比较。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖内容：

- 固定样本四代次的参与集合、放行时刻和触因；
- 同刻退出与回执的逐事件帧顺序；
- 重复回执只计一次；
- 退出触发立即放行；
- 加入下一待建代次不影响当前代次；
- 超时降级、只向已确认终端下发和迟到补确认；
- 心跳掉线后重连必须重新确认；
- 中断续算与一次连续运行结果一致；
- 已完成账目重复运行不重复写事件或任务。

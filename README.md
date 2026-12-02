# 射箭训练复盘内核

这是一个只依赖 Python 标准库（含 `sqlite3`）的确定性复盘工具。它在工作区内生成固定种子的队员参数、动作声明和教练叫停/抢射事件，逐时刻推进整数行动值队列，持久化参数版本快照，并对参数修订后的局部重算与全量重算逐单元、逐时刻比对。

## 快速运行

```bash
python3 main.py
```

首次运行会创建：

- `data/members_v1.json`：基线队员参数
- `data/members_v2.json`：修订后的队员参数
- `data/actions.json`：动作声明表
- `data/events.json`：教练叫停与抢射事件
- `data/config.json`、`data/revision.json`
- `data/replay.sqlite3`：参数版本和快照数据库
- `outputs/`：文本诊断报告、局部重算报告、版本差异和 JSON 结果

常用参数：

```bash
python3 main.py --regenerate --seed 42
python3 main.py --reset-db
python3 main.py --data-dir data --output-dir outputs --db data/replay.sqlite3
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 数据格式

队员参数示例：

```json
{
  "member_id": "A01",
  "prep_duration": 3,
  "aim_duration": 1,
  "recovery_amount": 4,
  "initial_action_value": 6,
  "priority": 1,
  "overflow_threshold": 12
}
```

动作声明示例：

```json
{
  "action_id": "ACT-A01-TIE",
  "member_id": "A01",
  "declared_at": 2,
  "required_action_value": 10,
  "prerequisite": null,
  "interruptible": true,
  "rush_priority": null
}
```

事件示例：

```json
[
  {
    "event_id": "EV-STOP-CRITICAL",
    "type": "coach_stop",
    "time": 8,
    "member_id": "A02",
    "note": "叫停落在出手前一时刻"
  },
  {
    "event_id": "EV-RUSH-A02",
    "type": "rush",
    "time": 6,
    "member_id": "A02",
    "note": "并列时刻抢射声明"
  }
]
```

`priority`、`overflow_threshold` 和 `rush_priority` 可省略。`member_id` 为空的事件表示全队叫停。所有整数字段都不会把字符串静默转成整数；缺字段、非整数、重复编号和未知引用都会产生 `E_PARAM` 行级错误，其余合法行继续装载。

## 行动值与队列公式

每个动作声明形成一个待行动单元：

1. `available = initial_action_value + recovery_amount`
2. 溢出严格按“超过阈值才折算”：

   ```text
   while available > threshold:
       available -= threshold
       extra_shot_rights += 1
   ```

3. `deficit = max(0, required_action_value - available)`
4. 队列行动值：

   ```text
   action_value = declared_at + prep_duration + aim_duration + deficit
   ```

5. 若公式得到不大于声明时刻的值，则最小修正到 `declared_at + 1`，保证“先推进再到站”的顺序有意义。

每个单元都保存 `declared_at`、准备/瞄准时长、初始行动值、恢复量、折算前/后行动值、赤字和公式等来源字段。初始队列排序键为：

```text
(action_value, declared_at, rush_priority, member_priority,
 action_id, shot_ordinal)
```

因此输入 JSON 的行序不会改变出手顺序。抢射优先级数值越小越优先；队员优先级数值越小越优先。

## 时间推进与裁决

- 在时刻 `t`，先推进所有已激活且行动值已到站的单元，再处理该时刻到达的声明、抢射、叫停事件。
- 同一时刻只产生一个实际出手者。胜者按队列键唯一选出；其余候选记录为并列落败，保留原行动值并在下一时刻重新比较。
- 并列裁决严格按上述队列键：行动值 → 声明时刻 → 抢射优先级 → 队员优先级 → 动作编号 → 出手序号。抢射事件和/或动作的 `rush_priority` 参与其中。
- 可打断动作在拉弓/瞄准阶段遇到教练叫停会立即取消，记录教练事件编号、打断时刻、打断前状态、剩余行动值和裁决依据。
- `interruptible=false` 的动作从声明起处于不可打断帧；叫停保留原出手结果。已到出手时刻的并列落败者也保留原结果。
- 每次叫停都保存重排前/后队列。被取消单元从队列移除，其他单元保留行动值并重新排序。
- 溢出产生的额外出手权为 `extra_shot_rights`，总出手次数为 `extra_shot_rights + 1`。额外出手权在当前出手后下一时刻进入队列，并单独记录为 `overflow_extra`。

## 局部重算

程序比较 `members_v1.json` 与 `members_v2.json` 的队员参数：

- 找到发生变化的队员；
- 取这些队员最早的动作声明时刻作为 `cutoff`；
- 复用 `cutoff` 之前的基线结果；
- 从 `cutoff` 起重算需要重新裁决的行动单元及其交互；
- 与从头全量重算的结果逐动作、逐时刻比对，输出受影响队员、不一致单元编号和首个不一致时刻。

默认修订会缩短 `A01` 的准备时长，并调整 `B01` 的恢复量和溢出阈值，因此两个方面都能看到版本差异，同时局部结果与全量结果一致。

## SQLite 快照

`data/replay.sqlite3` 中包含以下主要表：

- `parameter_versions`：参数版本、指纹、种子、快照变更状态
- `snapshot_meta`：每个版本的完整结果快照
- `firing_snapshots`：实际出手顺序、行动值和锁定时刻
- `interrupt_snapshots`：叫停取消/保留裁决
- `queue_snapshots`：初始队列及每次叫停前后的队列
- `tie_snapshots`：并列抢射裁决
- `overflow_snapshots`：溢出折算
- `diagnostic_snapshots`：时间轴诊断行

保存某个版本时先删除该版本旧快照，再整体写入新快照；其他版本保留，因此修订后仍能回看版本 1。版本号不变但参数指纹变化时会报告“识别到版本参数变化”。版本差异按轮次比较出手序列，并在 `outputs/version_diff.txt` 中列出发生变化的轮次。

## 输出

- `outputs/replay_v1.txt`、`outputs/replay_v2.txt`：完整复盘诊断，文件末尾是每名队员的出手次数、取消次数和被打断平均行动值
- `outputs/local_recompute.txt`：受影响队员、`cutoff`、复用前缀、不一致单元和首个不一致时刻
- `outputs/version_diff.txt`：按版本号的轮次差异
- `outputs/*.json`：结构化的完整结果、局部重算结果和版本差异

默认生成器固定覆盖：并列行动值、抢射声明、叫停恰好落在可打断动作出手前一时刻、不可打断帧内叫停，以及同一动作的多次溢出折算。

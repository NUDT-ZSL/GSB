# 客房设备巡检状态裁决内核

这是一个纯本地、纯标准库的 Python 3 项目。它读取固定种子生成的设备清单、巡检影像元数据、状态消息流和终端确认流，使用 SQLite 持久化处理位点、逐设备状态、去重/补发账目和归档结果。

## 快速开始

要求 Python 3.10+，不需要安装第三方依赖。

```bash
# 一次运行全量重放、同刻中断续算，并逐字段比较两个结果
./run_demo.sh

# 或直接使用包入口；不带参数时同样执行演示
python3 -m inspection_kernel demo
```

常用命令：

```bash
# 重新生成固定种子输入；默认种子为 20261205
python3 -m inspection_kernel generate --out data --seed 20261205

# 从事件起点全量运行
python3 -m inspection_kernel run --reset --json

# 在指定处理序号中断
python3 -m inspection_kernel run --reset --interrupt-after 8 --json

# 从 sqlite 位点续算
python3 -m inspection_kernel resume --json

# 查询单个设备；只读取已持久化的处理结果
python3 -m inspection_kernel query --device room-404-valve --json

# 不存在设备键：E_KEY_UNKNOWN
python3 -m inspection_kernel query --device room-999-absent --json

# 单元测试
python3 -m unittest discover -s tests -v
```

`main.py` 与 `python3 -m inspection_kernel` 等价；`run_demo.sh` 是演示入口。

## 目录

- `data/`：固定种子样本。`devices.json` 含保留窗口和补发延迟，`inspection_images.json` 是影像元数据，两个 `.jsonl` 是消息与确认流。
- `inspection_kernel/loader.py`：输入读取与内容指纹。
- `inspection_kernel/validation.py`：字段校验、拒绝记录和确定性时间线。
- `inspection_kernel/generator.py`：固定种子场景与全部验收分支样本。
- `inspection_kernel/engine.py`：窗口裁决、补发、撤销、确认、归档和断点续算。
- `inspection_kernel/storage.py`：SQLite 表结构与事务封装。
- `inspection_kernel/query.py`：逐设备查询与全量快照。
- `inspection_kernel/cli.py`：本地命令入口。
- `tests/test_kernel.py`：标准库 `unittest` 验收测试。

## 时间与裁决语义

输入记录同时包含：

- `logical_time`：消息/确认进入逻辑时间线的时刻，要求同一物理流内不倒退；倒退记录以 `E_MSG_FIELD` 拒绝。
- `produced_at`：状态实际产生时刻，可以早于 `logical_time`，用于表达“旧状态晚到”。它不能是未来时刻。

时间线按 `logical_time` 升序归并。同一刻内确认事件先于消息；消息再按设备键、版本、目标终端和稳定输入序号排序。每条消息获得全局 `message_seq`，账本和补发条目均以该序号追溯。

每个设备的保留窗口截止于 `produced_at + retention`。同一逻辑时刻内的确认和消息先参与裁决，该时刻全部事件处理完后再统一执行窗口过期：

- 更高版本且产生时刻不早于当前可见状态、自身窗口尚未过期，裁决为 `VISIBLE`。
- 版本更低、同版本重复、产生时刻早于当前可见状态、或候选自身窗口已过期，裁决为 `SUPPRESSED`。
- 同刻多终端重复投递同版本时，第一条成为可见状态，其余记录 `DUPLICATE_SAME_LOGICAL_TIME`。
- 当前窗口已经结束而出现更晚的新版本时，允许新版本开启新的窗口，避免设备状态永久冻结。
- 抑制记录保存 `trigger_window_end`、`current_visible_version`、`current_visible_message_seq` 与原因。

补发计划只包含 `status=pending` 且窗口仍有效的条目。出现更高版本时，旧版本条目记为 `REVOKED`，原因是 `SUPERSEDED_BY_HIGHER_VERSION`；终端确认时改为 `acknowledged`。窗口过期时条目改为 `expired`，同时写一条 `REVOKED / RESEND_WINDOW_EXPIRED` 账目。已确认、已撤销或已过期条目不会再出现在 `pending_resends`。

窗口到期后，过期历史状态按设备批量写入 `archives` 并从 `state_history` 压缩删除；最近可见状态保留。归档记录包含版本区间、消息序号区间、归档逻辑时刻、保留版本，以及当时仍可补发的版本/窗口边界快照。

## 拒绝码

- `E_MSG_FIELD`：缺失或类型错误字段、未知设备键、未知终端、逻辑时间倒退、未来产生/确认时刻、载荷不是对象等。
- `E_MSG_VERSION`：版本不是整数、为负或超过清单中的 `max_state_version`。

拒绝记录保存流名、输入行号、原始 JSON、业务码和原因；被拒绝记录不进入时间线，其他事件继续处理。

## 查询结果

`query --json` 返回：

- `visible_state`：当前可见版本、产生/可见逻辑时刻、消息序号、载荷、窗口截止与影像元数据。
- `suppressed_records`：该设备全部抑制裁决及窗口依据。
- `pending_resends`：当前可补发计划；`resend_account` 同时保留撤销/确认/过期历史。
- `archives` 与 `archive_summary`：归档区间、归档时刻和可补发边界。
- `ledger`：该设备按 `ledger_seq` 严格有序的 `VISIBLE`、`SUPPRESSED`、`RESEND`、`REVOKED`、`ACKNOWLEDGED`、`ARCHIVED` 动作。
- `processed_through`：查询只反映该逻辑时刻及之前已提交的事件。

未知设备返回：

```json
{
  "ok": false,
  "error": {
    "code": "E_KEY_UNKNOWN",
    "message": "unknown device_key: room-999-absent"
  }
}
```

## 中断续算与校验

每个已接受时间线事件与处理位点在同一 SQLite 事务提交。`run_state` 保存 `processed_event_seq`、`processed_message_seq` 和 `processed_logical_time`，`processed_events` 保存已处理前缀。`resume` 先校验输入指纹和时间线摘要，再从下一条事件继续；如果中断发生在同一逻辑时刻内部，续算仍在该时刻继续并只在该时刻末尾执行窗口过期。

`demo` 会：

1. 从事件流起点执行全量重放。
2. 在同一逻辑时刻内部中断后从 sqlite 位点续算。
3. 对可见状态、抑制记录、全部补发账目、归档、账本、拒绝记录和处理前缀做规范化逐字段比较。
4. 输出两个快照的 SHA-256；只有在 `MATCH` 时退出码为 0。

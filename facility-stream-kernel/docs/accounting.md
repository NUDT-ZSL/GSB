# 生命周期账目与容量曲线复算说明

## 逻辑时钟

- `event_seq`：所有 `FragmentEvent` 与 `CancelEvent` 在时间线上的密集序号，从 0 开始。
- `fragment_seq`：仅片段事件的密集序号，包含 `tool_name`、`arguments` 和 `finish` 片段。
- `allocated_event_seq/allocated_fragment_seq`：槽位分配或排队调用获准接入时的两个逻辑时钟。
- 不把墙钟写入核心账目，因此同种子重复运行和暂停恢复可以逐字段一致。

## 单调用账目

每个 `CallAccount` 维护：

- `state`：`queued`、`active`、`completed`、`cancelled`、`cancel_after_completion`、`queued_cancelled`。
- `slot`：当前持有槽位编号（1-based）；释放后为 `null`。
- `rendered_fragment_count`：该调用已进入渲染路径的片段块数，每个片段恰好一个 `RenderStep`。
- `rendered_bytes`：所有 `RenderStep.bytes` 之和；对字节协议即片段 UTF-8 载荷长度。
- `render_steps`：`[fragment_seq, call_fragment_index, stage, bytes, processed_event_seq]`。
- `depth/depth_path`：增量 JSON 扫描器在最后一个片段后的容器深度和路径。
- `release_seq`：对应 `releases.jsonl` 中的释放记录序号。

## 释放恒等式

对于任意一次槽位释放：

```text
release.blocks == account.rendered_fragment_count
release.bytes  == Σ render_step.bytes == account.rendered_bytes
live_buffer_bytes_after == live_buffer_bytes_before - release.bytes
```

撤回活动调用时，撤回事件在同一个 `process_event()` 调用中完成分类、释放、落账和队列准入。因此释放发生在撤回所在事件周期，排队准入的 `allocated_fragment_seq - release.fragment_seq = 0`，满足“不晚于释放账目落账后的下一个片段周期”。

`after_finish` 是特殊但正常的撤回类别：finish 片段先把调用置为 `completed`；若撤回在下一事件立即到达，内核将其分类为 `cancel_after_completion`，并以 `cancel_after_finish` 原因释放仍由该调用持有的渲染租约，释放量等于完整已渲染量。普通未撤回的 completed 调用会在下一个片段周期开始时回收，或在 `kernel.close()` 时统一回收。

## 容量曲线复算

`capacity_curve.jsonl` 的每个点包含：

```json
{
  "event_seq": 123,
  "event_type": "fragment",
  "fragment_seq": 120,
  "used_slots": 8,
  "slot_numbers": [1, 2, 3, 4, 5, 6, 7, 8],
  "queued_calls": 32,
  "buffer_bytes": 18432
}
```

仅使用落盘记录时，可构造三类转移：

1. `admissions.jsonl`：在 `allocated_event_seq` 加入 `slot`。
2. `call_accounts.jsonl.render_steps`：在 `processed_event_seq` 增加 `bytes`。
3. `releases.jsonl`：在 `event_seq` 移除 `slot` 并扣减 `bytes`。

同一事件内按 release → admission → render 的顺序应用，然后与曲线点比较 `used_slots`、`slot_numbers`、`buffer_bytes`；`queued_calls` 由 `was_queued=true` 且 `arrival_event_seq <= event_seq < admitted_event_seq` 的调用数复算。`stream_render_kernel.accounting.recompute_curve()` 已实现该过程，Canonical 与 Capacity 两次复算的 mismatch 均为 0。

## 跨班次复核问题

- “某次撤回释放了多少？”：查 `cancel_classifications.jsonl` 中 `release_seq`，再到 `releases.jsonl` 读取 `blocks/bytes`，并与 `call_accounts.jsonl` 的 `render_steps` 求和。
- “排队调用何时接入？”：查 `admissions.jsonl` 中 `was_queued=true` 的记录，其 `trigger_release_seq` 指向触发释放；比较 `allocated_event_seq` 与释放记录 `event_seq`。
- “重复运行是否一致？”：比较 `records/determinism/run-a` 与 `run-b`；验收器递归字段 diff 的 `field_diff_count=0`。

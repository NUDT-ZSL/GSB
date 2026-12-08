# 社区设施服务平台 · 流式工具调用增量渲染内核

面向居民助手的报修/预约工具调用流：支持片段边到边渲染、固定种子样本生成、四类撤回落点、8 槽位 FIFO 准入、撤回即时抑制与精确释放对账，并持久化逐调用生命周期账目和容量曲线。

本项目只使用 Python 标准库，不依赖第三方包或外部服务。实测环境为 WSL Ubuntu、Python `3.14.4`；代码使用 Python 3.10+ 语法。

## 快速运行

```bash
cd facility-stream-kernel

# 交互式示例：生成 11 个调用、8 个撤回，打印分类和释放账目
python examples/quickstart.py

# 标准库单元测试（含 200,000 片段性能契约）
python -m unittest discover -s tests -v

# 一键完整验收：生成记录、核对全部业务条件、跑 220,000 片段基准
python scripts/verify.py

# 单独运行基准并写出 JSON
python -m stream_render_kernel.benchmark \
  --fragments 220000 --output records/benchmark/benchmark.json

# 生成 canonical / capacity 两类可回看记录
python -m stream_render_kernel.cli run --scenario both
```

完整验收结果见 [`VERIFICATION_REPORT.md`](VERIFICATION_REPORT.md)，机器可读结果见 `records/verification_report.json`。

## 交付结构

- `stream_render_kernel/events.py`：片段/撤回事件协议、UTF-8 载荷与 JSONL 序列化。
- `stream_render_kernel/generator.py`：固定整数种子生成器、四类撤回落点、中文跨字节断裂、突发不等长片段、48 调用容量波和 22 万片段基准流。
- `stream_render_kernel/json_scan.py`：增量 UTF-8 解码与流式 JSON 嵌套深度扫描。
- `stream_render_kernel/kernel.py`：槽位、FIFO 队列、即时撤回、渲染步骤、释放账目和容量曲线。
- `stream_render_kernel/reference.py`：整段一次性投喂的独立参考真值。
- `stream_render_kernel/accounting.py`：确定性字段 diff 与从落盘账目重算容量曲线。
- `stream_render_kernel/records.py`：JSON/JSONL 持久化。
- `stream_render_kernel/verification.py`：20 项端到端验收。
- `examples/quickstart.py`：最小集成示例。
- `tests/test_kernel.py`：7 个标准库 unittest。
- `records/`：本次运行生成的 canonical、capacity、determinism、benchmark 记录。

## 集成方式

```python
from stream_render_kernel import (
    StreamingRenderKernel,
    CollectingSink,
    build_canonical_scenario,
)

scenario = build_canonical_scenario(seed=20261209)
sink = CollectingSink()
kernel = StreamingRenderKernel(max_slots=8, sink=sink, record_curve=True)

for event in scenario.events:
    kernel.process_event(event)

kernel.close()

for call_id, account in kernel.accounts.items():
    print(call_id, account.state, account.slot,
          account.rendered_fragment_count, account.rendered_bytes)
```

生产集成时，把 WebSocket/SSE 中的工具调用增量映射为 `FragmentEvent`，把编排侧撤回映射为 `CancelEvent`。`payload` 可传 `str` 或 UTF-8 `bytes`；若上游已经给出 JSONL，可用 `event_from_dict()` 还原事件。内核不依赖墙钟生成账目，所有分配/释放时刻均使用确定性的 `event_seq` 与 `fragment_seq`。

渲染回调也可以是普通函数：

```python
def render_to_resident(call_id: str, incremental_text: str, event) -> None:
    # 例如追加到居民侧流式气泡；撤回后不会再收到该 call_id 的新片段。
    ...

kernel = StreamingRenderKernel(max_slots=8, sink=render_to_resident)
```

## 四类撤回落点

| 分类 | 构造位置 | 边界/深度证据 |
| --- | --- | --- |
| `tool_name_middle` | 工具名片段尚未结束时撤回 | 记录最后工具名片段序号、每调用片段下标、`depth=0` |
| `arguments_middle` | 顶层参数 JSON 片段中间撤回 | `depth=1`，路径为顶层 `object` |
| `nested_arguments_middle` | 嵌套对象/数组参数内部撤回 | `depth>=2`，记录 `object/array` 路径 |
| `after_finish` | finish 片段处理后立即撤回 | 终态为 `cancel_after_completion`，不是错误终态 |

Canonical 场景每类精确构造 2 例，并覆盖 ASCII 等长切分、中文按码点/任意 UTF-8 字节切分、固定 3/4 字节、`1,1,2,5,13...` 突发等长/不等长序列。Capacity 场景的 48 个撤回同样按四类循环，分类核对为 48/48。

## 对账与容量语义

- 每个被接纳的片段生成一个 `RenderStep`；块数为已处理片段数，字节数为该片段 UTF-8 载荷长度。
- 撤回活动调用时，释放记录的 `blocks/bytes` 必须等于该调用全部渲染步骤的块数与字节和；内核同时从 `live_buffer_bytes` 扣减，不允许负值。
- finish 后立即到达的撤回按 `after_finish` 处理；finish 已完成渲染但槽位租约在下一片段周期或 `close()` 时回收，因此该撤回仍可释放完整渲染量并写入 `cancel_after_finish` 释放清单。
- 槽位满时，新调用进入 FIFO 等待队列并缓存已到达片段；释放后同步准入队首。Capacity 实测 48 调用、槽位 8、队列峰值 40，40 个排队准入相对释放账目的片段周期差均为 0，准入顺序与首次到达顺序完全一致，逆序对为 0。
- `records/<run>/capacity_curve.jsonl` 逐事件记录 `used_slots`、`slot_numbers`、`queued_calls`、`buffer_bytes`；`accounting.recompute_curve()` 可仅用落盘的 admissions、accounts、releases 重放并逐点比对。

## 持久化记录

每个运行目录包含：

- `call_accounts.jsonl`：调用标识、状态、槽位、到达/分配序号、渲染片段数、渲染字节、逐片段 `render_steps`、深度、撤回/释放序号。
- `admissions.jsonl`：准入序号、调用、槽位、到达/分配时刻、是否排队、触发释放序号。
- `releases.jsonl`：释放序号、调用、槽位、原因、事件/片段序号、释放块数与字节数。
- `cancel_classifications.jsonl`：四类分类、边界片段、嵌套深度、路径和当时账目。
- `capacity_curve.jsonl`：逐事件容量曲线。
- `reference_render.json`：完整片段整段一次性投喂得到的工具名、解析参数、完整渲染和逐片段真值。
- `events.jsonl`：可重放的固定种子事件流。
- `run_summary.json`：种子、参数和计数摘要。

`records/determinism/run-a/` 与 `run-b/` 是同一 seed、同一撤回时序的两次独立运行；验收器逐文件、逐字段比较，差异字段数为 0。暂停后恢复测试把事件流从中间暂停 20 ms 再投喂，最终账目与一次性投喂的递归字段差异为 0。

## 资源验收口径

基准使用 `stream_render_kernel.generator.iter_benchmark_events()` 逐片段生成并投喂 `220,000` 个片段；吞吐分母包含固定种子生成与内核处理，最长耗时只计单次 `kernel.process_event()`。峰值内存读取新鲜基准子进程的 `/proc/self/status` `VmHWM`，同时保留 `resource.getrusage(RUSAGE_SELF).ru_maxrss`，并可用 `/usr/bin/time -v` 交叉观测。

最终一次 `scripts/verify.py` 实测（详见报告）显著高于门槛：

- 吞吐：`190,676.3` 片段/秒（门槛 `8,000`）。
- 最长单片段：`0.908 ms`（门槛 `40 ms`）。
- 峰值内存：`50.7 MiB`（门槛 `192 MiB`；`/proc/VmHWM=51,924 KiB`）。
- 另用 `/usr/bin/time -v` 独立观测同一 220,000 片段基准，峰值 RSS 约 `51.8 MiB`，与进程内观测一致。

这些余量来自紧凑的 `RenderStep` 账目和 O(1) 槽位/队列操作；验收没有通过减少对账字段或跳过曲线来换取资源指标。

## 复核入口

```bash
# 查看 20 项检查的完整机器可读证据
python - <<'PY'
import json
report = json.load(open("records/verification_report.json", encoding="utf-8"))
print(report["summary"])
for check in report["checks"]:
    print(check["passed"], check["name"])
PY

# 用系统时间工具独立观测基准峰值
/usr/bin/time -v python -m stream_render_kernel.benchmark \
  --fragments 220000 --output /tmp/fsr-bench.json
```

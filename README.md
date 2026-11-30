# 供水管网水质分析：确定性分阶段调度内核

这是一个仅使用 Python 3 标准库的本地调度内核。它读取物理算子树、分区统计、执行器槽位容量和故障/慢任务事件，输出：

- stage 划分、父 stage 依赖、shuffle 边界和每 stage 算子清单
- 每 stage 的分区拆 task 方案、并行度、总 task 数和估算负载分配
- 带逻辑时刻的 task 调度序列
- 可重试失败、终止失败、推测副本、胜出方和作废原因
- 按 stage/槽位汇总的调度账目
- 故障运行与无故障基线逐分区的内容摘要一致性报告

## 快速运行

环境要求：Linux/WSL Ubuntu、Python 3.10 或更新版本，无第三方依赖。

```bash
python3 scheduler.py
```

等价于：

```bash
python3 scheduler.py \
  --plan samples/physical_plan.json \
  --stats samples/partition_stats.json \
  --slots samples/slots.json \
  --events samples/events.json
```

输出为完整 JSON。可同时写入文件：

```bash
python3 scheduler.py --output /tmp/scheduler-result.json
```

终止失败演示：

```bash
python3 scheduler.py --events samples/terminal_events.json
```

该命令会输出 stage 失败、下游 stage 被阻断以及缺失分区报告；因一致性报告不通过，进程退出码为 `3`。

## 样本

`samples/physical_plan.json` 描述一条跨厂站、跨排放口的月度分析计划：

1. 厂站侧 `partition_scan -> filter`，8 个分区。
2. `hash_repartition` 到 4 个分区后执行分组聚合。
3. 排放口侧同样由 8 个分区重分区到 4 个分区。
4. 两侧在 4 分区上连接，然后经过 4->2 的分组聚合和 2->1 的最终汇聚。

样本被划分为 7 个 stage。`samples/events.json` 在逻辑时刻 3 注入：

- `stage_1-p3-t0` 的可重试失败：只重排该 task。
- `stage_1-p4-t1` 的慢任务观测：延长 3 个逻辑时刻，超过同 stage 已完成 task 中位耗时乘 1.5，触发推测副本。

`samples/terminal_events.json` 注入同一 task 的不可重试失败，用于观察下游阻断。

## 输入格式

### 物理计划

```json
{
  "query_id": "monthly-water-quality-cross-site",
  "root": "final_monthly_rollup",
  "operators": [
    {
      "id": "scan_plant_north",
      "type": "partition_scan",
      "input_partitions": 0,
      "output_partitions": 8,
      "children": []
    }
  ]
}
```

节点通过 `children` 指向上游算子。每个非根节点只能有一个父节点。父算子的 `input_partitions` 必须等于子算子的 `output_partitions`；不相等会被视为结构错误，而不是 shuffle。

算子自身满足以下任一条件时开始新的 stage：

- `input_partitions != output_partitions`，即分区数变化。
- 类型属于 `hash_repartition`、`repartition`、`exchange`、`shuffle` 等显式重分区类型。
- 算子有多个输入分支，作为 stage barrier，避免把独立输入分支错误合并。

单输入且不改变分区分布的连续算子会合并进同一 stage。stage 编号按上游到下游稳定生成：`stage_1`、`stage_2`、……

### 分区统计

统计以 stage 输出分区为键：

```json
{
  "stage_1": [
    {"partition": 0, "rows": 1600, "bytes": 16000},
    {"partition": 1, "rows": 500, "bytes": 5000}
  ]
}
```

每个 stage 必须包含 `0..output_partitions-1` 的全部输出分区，不能缺失或重复。

### 槽位容量

```json
{
  "slots": [
    {
      "id": "slot-a",
      "task_capacity": 2,
      "throughput_bytes_per_tick": 3000
    }
  ]
}
```

- `task_capacity` 是槽位同一时刻可承载的 task 数，必须是正整数。
- `throughput_bytes_per_tick` 是该槽位单位逻辑时刻可处理的字节数，必须是正数。
- 兼容字段名 `capacity`/`concurrency` 和 `throughput`。

### 事件流

```json
{
  "speculation_threshold": 1.5,
  "events": [
    {
      "at": 3,
      "type": "task_failure",
      "stage": "stage_1",
      "task": "stage_1-p3-t0",
      "partition": 3,
      "retryable": true
    },
    {
      "at": 3,
      "type": "slow_task",
      "stage": "stage_1",
      "task": "stage_1-p4-t1",
      "partition": 4,
      "extra_ticks": 3
    }
  ]
}
```

- 事件按 `at`（或 `time`）非递减排列；倒序是输入错误。
- `task_failure` 必须声明 `retryable`，或声明可识别的 `category`：`retryable`/`transient`/`recoverable` 或 `terminal`/`fatal`/`non_retryable`。
- `slow_task` 的 `extra_ticks` 会把当前尝试的预计结束时刻向后延长；顶层 `speculation_threshold` 默认为 `1.5`。
- 事件中的 stage、task、partition 必须存在且互相匹配。

## 调度语义

### task 拆分与并行度

task 标识格式固定为：

```text
<stage>-p<partition>-t<split-index>
```

单分区字节数超过最大槽位吞吐时，按 `ceil(bytes / max_throughput)` 拆分。各子 task 的行数和字节数尽量均分，拆分依据写入 `stage_graph.stages[].task_splits`。

`parallelism` 是该 stage 可同时运行的 task 宽度：

```text
min(stage 总 task 数, 所有槽位 task_capacity 之和)
```

`estimated_assignment` 给出每个槽位的 task 清单、字节量、忙碌时刻、并发峰值和分波次任务列表。每一波在一个槽位上的 task 数不超过该槽位 `task_capacity`。

### 调度推进

逻辑时刻按离散事件推进：

1. 先处理在该时刻结束的尝试。
2. 按文件顺序处理同一时刻到达的失败/慢任务事件。
3. 只有父 stage 全部成功后，子 stage 才进入可调度状态。
4. 在槽位并发容量内启动 task；同一时刻启动数不超过各槽位可用容量之和。
5. 时刻边界采用 `[start_at, end_at)`，结束于 `T` 的 task 先释放容量，开始在 `T` 的 task 随后占用。

调度序列中每个尝试都会记录 attempt、task、stage、分区、slot、开始/结束时刻、计划结束时刻、状态和作废原因。

### 失败与重试

- 可重试失败只把目标 task 放回所属 stage 队列；其它分区和已完成父 stage 不重跑。
- 终止失败把所属 stage 标为 `failed`，取消该 stage 未完成尝试，并递归阻断所有下游 stage。
- 失败事件到达时 task 已完成，则记录为 `ignored_task_already_completed`，不产生重试。
- 账目中的 `failed_attempt_count` 区分 `retryable` 与 `terminal`。

### 推测执行

慢任务观测到达时：

1. 将 `extra_ticks` 加到当前尝试的预计结束时刻。
2. 取同 stage 已成功 task 的实际耗时中位数。
3. 若预计耗时大于 `中位数 * threshold`，且存在空闲槽位，则启动一份推测副本。
4. 副本优先选择与原尝试不同的槽位。
5. 先完成者胜出；另一份标记为 `void`，原因写入 `void_reason`，不重复计入输出结果。

触发了判定但没有空闲槽位、没有中位数或已经存在副本的情况，会完整写入 `slow_observations` 和 `event_log`，不会静默丢弃。

### 一致性

故障运行和关闭全部事件的无故障基线都会执行同一套 stage/task 逻辑。每个输出分区记录：

- 参与该分区的所有尝试
- 实际采纳的尝试
- 基线采纳的尝试
- 实际和基线的内容摘要
- 是否内容一致、采纳 attempt 是否变化

分区内容摘要由 stage、算子清单、分区号、行数和字节数确定，不包含 attempt 编号，因此重试或推测执行可以改变“采纳了哪次尝试”，但不能改变分区摘要。

以下情况会写入 `consistency.missing_partitions`、`consistency.baseline_missing_partitions`、`consistency.duplicate_adoptions` 或 `consistency.digest_mismatches`：

- 分区缺失
- 同一尝试被重复采纳
- 实际摘要与基线不一致

## 输出索引

- `summary`：stage/task/事件/一致性总览
- `stage_graph`：stage DAG、shuffle 边界、并行度、拆分与估算分配
- `schedule`：按逻辑时刻排序的全部执行尝试
- `stage_execution`：每个 stage 的执行状态和起止时刻
- `failures`：失败事件裁决及影响范围
- `slow_observations`：每次慢任务观测的判定依据
- `speculations`：推测副本、触发阈值、胜出方和作废原因
- `ledger`：按 stage/槽位的首次执行、重试、推测、作废和累计占用时长
- `slot_capacity_audit`：逐槽位和全局并发容量审计
- `consistency`：逐 stage、逐分区的一致性报告

## 输入校验与退出码

以下情况会输出带 `path`、`code`、`message` 的 JSON 错误，并以非零退出码结束：

- 父子算子分区数不一致
- 槽位并发容量或吞吐量非正
- 失败/慢任务事件引用不存在的 stage 或 task
- 事件 stage/task/partition 不匹配
- 事件逻辑时刻倒序
- 分区统计缺失、重复或越界
- 计划循环、多个父节点、不可达算子等

退出码：

- `0`：调度完成，且一致性报告通过
- `2`：输入校验失败
- `3`：调度结果与基线不一致或查询未完整产出
- `1`：其它运行/输出错误

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖 stage 合并与依赖、巨型分区拆分、估算分配、容量审计、失败范围、终止失败阻断、推测胜出/作废、基线一致性、重放确定性以及各类输入异常。

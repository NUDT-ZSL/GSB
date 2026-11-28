# 流水并行训练核算工具

这是一个仅使用 Python 标准库的本地核算工具，用于评估公益基金会物资图像分类模型在多 GPU 节点上的阶段划分、微批次数量、显存占用、流水线气泡、阶段利用率和训练吞吐。工具从固定种子生成完全可重复的训练工程，并支持命令行、JSON 和交互式三种使用方式。

## 环境与运行

- Python 3.10 或以上
- 无第三方依赖
- Linux / WSL Ubuntu 可直接运行

```bash
python3 --version
python3 train_pipeline.py generate --seed 42 --output artifacts/training_project.json
python3 train_pipeline.py show
python3 train_pipeline.py compare
python3 train_pipeline.py recommend
```

根目录入口为 `train_pipeline.py`，也可以通过 `python3 -m pipeline_sim` 运行相同命令。

## 快速验收

```bash
# 查看显存账目
python3 train_pipeline.py memory --plan balanced-3 --micro-batches 2

# 查看每个微批次在每个阶段的整数时刻表
python3 train_pipeline.py schedule --plan balanced-3 --micro-batches 2

# 查看气泡率、同时空闲率、阶段利用率和气泡区间
python3 train_pipeline.py metrics --plan balanced-3 --micro-batches 2

# 查看每轮耗时、累计时刻和样本吞吐
python3 train_pipeline.py train --plan balanced-3 --micro-batches 2

# 全量复算所有组合的内部一致性
python3 train_pipeline.py validate

# 运行自动化测试
python3 -m unittest discover -s tests -v
```

## 确定性样本

`generate` 使用 `random.Random(seed)` 生成层、节点、阶段方案、微批次数、训练轮次和采样批次。JSON 以 `sort_keys=True`、固定缩进和末尾换行序列化，不包含时间戳、绝对路径或进程相关信息。因此相同参数重复生成的字节级内容完全一致。

生成文件顶层字段：

| 字段 | 说明 |
| --- | --- |
| `schema_version` | 工程格式版本，当前为 `1.0` |
| `generator.seed` | 固定随机种子及生成参数 |
| `layers[]` | 层标识、索引、计算耗时、`param_bytes`、`activation_bytes`、前驱层 |
| `nodes[]` | 节点标识、`memory_bytes`、`compute_weight` |
| `stage_plans[]` | 阶段数、连续闭区间 `layer_ranges`、`node_ids` 分配 |
| `micro_batch_counts[]` | 可比较的微批次数量 |
| `train_rounds` | 训练轮数 |
| `sync_overhead_units` | 每轮固定同步开销 |
| `seconds_per_time_unit` | 一个整数时间单位对应的秒数 |
| `sample_batches[]` | 轮次、批次标识和样本数 |

## 核算口径

### 显存

对阶段 `s`：

```text
param_bytes
  = sum(layer.param_bytes)

activation_per_microbatch_bytes
  = sum(layer.activation_bytes)

boundary_cache_per_microbatch_bytes
  = sum(activation_bytes of layers directly feeding the next stage)

activation_bytes
  = activation_per_microbatch_bytes * micro_batch_count

boundary_cache_bytes
  = boundary_cache_per_microbatch_bytes * micro_batch_count

total_bytes
  = param_bytes + activation_bytes + boundary_cache_bytes
```

显存超限时：

```text
overflow_bytes = max(0, total_bytes - node.memory_bytes)
overflow_ratio = overflow_bytes / node.memory_bytes
```

工具会给出两类可执行建议：

- 将超限阶段的边界层迁移到前一或后一阶段，并复算所有受影响阶段。
- 将微批次数降低到所有超限阶段都能容纳的最大值。

### 阶段耗时

```text
duration_units
  = max(1, ceil(sum(stage.layer.compute_units) / node.compute_weight))
```

该整数时长同时用于一个微批次在该阶段的一次前向或一次反向任务。

### 时刻表依赖

`schedule` 输出每个 `task_id` 的 `start_unit`、`end_unit`、`duration_units` 和 `depends_on`。约束如下：

1. 前向任务按阶段 `0 -> P-1` 推进。
2. 反向任务按阶段 `P-1 -> 0` 推进。
3. 同一阶段同一时刻只执行一个任务。
4. 同一阶段内前向微批次按索引升序执行，反向微批次也按索引升序执行。
5. 前向任务等待上游阶段同一微批次完成。
6. 反向任务等待本阶段对应前向、下游阶段同一微批次反向以及本阶段前一微批次反向。
7. 一个阶段完成全部前向任务后才开始该阶段反向任务。

每个任务都记录显式依赖，可用 `pipeline_sim.scheduler.verify_schedule` 或 `validate` 命令逐项复算。

### 气泡率与利用率

为避免“流水线填充和排空期间没有任何一个阶段同时空闲”导致气泡率恒为零，工具同时输出两种口径：

```text
capacity_units = stage_count * total_duration_units
bubble_units   = capacity_units - sum(stage busy_units)
bubble_rate    = bubble_units / capacity_units
stage.utilization = stage.busy_units / total_duration_units
```

这是用于组合排序的主气泡率。另提供严格“全部阶段同时空闲”的指标：

```text
all_stage_idle_rate
  = 同时空闲时间单元 / total_duration_units
```

每个阶段都输出 `bubble_intervals`，全局同时空闲区间输出在 `all_stage_idle_intervals`。所有区间均为左闭右开整数区间 `[start_unit, end_unit)`。

### 训练轮次与吞吐

```text
round_total_units
  = single_round_pipeline_units + sync_overhead_units

round_samples
  = sum(sample_batches of this round).samples

throughput_samples_per_second
  = round_samples / (round_total_units * seconds_per_time_unit)
```

`train` 输出每轮流水线区间、同步区间、累计结束时刻、样本数、耗时和吞吐，并逐轮核对：

- 每轮流水线时长与单轮时刻表一致。
- 每轮相对时刻表签名一致。
- 轮次偏移连续。
- 每轮样本数与采样批次清单一致。
- 每轮累计忙碌区间等于单轮区间整体平移。

## 组合切换与推荐

`compare` 对工程内所有阶段方案和微批次数量的笛卡尔积进行重算，可行组合按以下顺序排序：

1. `bubble_rate` 从低到高。
2. 气泡率并列时，`throughput_samples_per_second` 从高到低。

`recommended` 取排序后的第一个可行组合。不可行组合保留错误原因和超限阶段。

也可临时覆盖划分：

```bash
# 改为四阶段均衡划分并指定节点
python3 train_pipeline.py compare \
  --stage-count 4 \
  --nodes gpu-0,gpu-1,gpu-2,gpu-3 \
  --micro-batch-counts 1,2,4

# 手工指定连续层区间
python3 train_pipeline.py memory \
  --ranges 0-2,3-5,6-8,9-11 \
  --nodes gpu-0,gpu-1,gpu-2,gpu-3 \
  --micro-batches 2
```

## 交互模式

```bash
python3 train_pipeline.py interactive --project artifacts/training_project.json
```

常用命令：

```text
plans
use balanced-3 2
microbatches 4
stage-count 4
ranges 0-2,3-5,6-8,9-11
nodes gpu-1,gpu-2,gpu-3,gpu-0
memory
schedule
metrics
train
analyze
compare
recommend
reset
quit
```

输入 `help` 可查看完整命令列表。

## JSON 输出与错误码

除 `interactive` 外，所有命令均支持 `--json`。成功响应：

```json
{"ok": true, "command": "memory", "exit_code": 0}
```

命令完成但所选组合显存不可行时，`ok` 仍表示命令执行成功，响应中的 `feasible` 为 `false`，进程退出码为 `5`。数据或计划非法时返回：

```json
{
  "ok": false,
  "error": {
    "code": "INVALID_PLAN",
    "exit_code": 4,
    "message": "The requested stage plan is invalid.",
    "details": {}
  }
}
```

稳定退出码：

| 退出码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `2` | 命令行参数错误 |
| `3` | 工程文件读取或基础格式错误 |
| `4` | 计划、范围、节点分配或数据组合非法 |
| `5` | 显存超限且没有可行组合 / 所选组合不可行 |
| `6` | 保留的内部错误码 |

常用错误码包括 `INVALID_PLAN`、`PLAN_RANGE_COVERAGE`、`PLAN_NODE_DUPLICATE`、`MEMORY_OVERFLOW`、`INVALID_MICRO_BATCH_COUNT`、`PROJECT_SCHEMA_ERROR`。

## 项目结构

```text
train_pipeline.py               命令行入口
pipeline_sim/generator.py       确定性样本生成
pipeline_sim/model.py           工程加载、格式与阶段划分校验
pipeline_sim/memory.py          显存账目、超限判断、调整建议
pipeline_sim/scheduler.py       前向/反向依赖图与整数时刻表
pipeline_sim/metrics.py         气泡、利用率、忙闲区间
pipeline_sim/training.py        训练轮次累计与吞吐
pipeline_sim/analysis.py        单组合分析、比较与推荐
pipeline_sim/cli.py             命令行与交互模式
tests/test_pipeline.py          标准库 unittest 验收测试
artifacts/training_project.json 固定种子示例工程
```

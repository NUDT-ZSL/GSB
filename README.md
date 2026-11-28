# 路侧边缘查询调度内核

这是一个可离线复现的边缘节点查询调度器。入口使用固定随机种子生成本地查询作业流、节点清单与逻辑时刻事件，完成作业校验、可解释评分、初始分片、自适应重调度、静态轮询基准、状态持久化和断点续算；运行过程不连接真实节点或外部服务。

## 环境准备

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
```

仅依赖 Python 3 和 NumPy。

如果发行版没有安装 `ensurepip`，可使用 `uv` 创建同一虚拟环境：

```bash
uv venv --clear --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

## 直接运行

```bash
python3 main.py
```

默认种子为 `20261129`，逻辑时间范围为 `0..110`，结果写入：

- `artifacts/scheduling_report.json`：完整调度、评分分解、重调度、基准对比和诊断报告。
- `artifacts/state.json`：最终检查点，包含自适应与静态基准两套运行状态。
- `artifacts/resume_verification.json`：默认全量运行后自动执行的续算一致性核验。

常用参数：

```bash
python3 main.py --seed 20261129 --ticks 110 --output-dir artifacts
python3 main.py --stop-at 36 --output-dir artifacts
python3 main.py --resume artifacts/state.json --output-dir artifacts
python3 main.py --no-verify-resume
```

`--stop-at` 在指定逻辑时刻保存可在任意后续时刻继续的完整检查点。`--resume` 会同时恢复自适应调度器和静态轮询基准；最终逐作业完成时间、分片分配轨迹、重调度轨迹和诊断均与不中断全量执行一致。

## 实现内容

### 1. 输入校验

固定样本包含 39 个合法作业和 6 个非法作业。校验覆盖：

- `road_range` 是否为闭合的两端整数区间。
- `tile_range` 是否为闭合的四端坐标区间。
- `scan_rows`、`deadline` 和到达时刻是否合法。
- 目标区域在初始时刻是否存在可用节点。
- 作业类型与重复 ID。

非法作业按作业 ID 和稳定错误码写入 `validation.unschedulable_jobs`，不会进入可调度集合。

### 2. 可解释评分

每个候选节点给出四项原始值、权重、加权贡献、降级惩罚和最终分数：

```text
score = 0.35*(1-load)
      + 0.28*history_speed
      + 0.17*(1-latency/160)
      + 0.20*(free_slots/total_slots)
      - missing_load_penalty
      - zero_history_penalty
```

- 负载取最近 5 个采样，并加入波动和尖峰修正。
- 历史耗时按作业类型读取；样本为零时使用确定默认值并应用惩罚。
- 负载采样缺失时使用 `0.80` 的确定降级值并应用惩罚。
- 缺失数据的节点仍参与排序，不会从候选中删除。

### 3. 分片与初始分配

分片数同时考虑扫描行数和截止时间压力：

```text
by_rows     = ceil(scan_rows / target_rows_per_shard)
by_deadline = ceil(scan_rows / (fastest_rate * remaining_deadline * 0.78))
shards      = clamp(max(by_rows, by_deadline), 1, free_slots, 8)
```

分片按评分从高到低贪心分配。每次分配同时预留一个 CPU 槽位和对应内存；任一资源不足则回滚该作业已占资源，并生成结构化诊断，不阻塞其他作业。

### 4. 自适应重调度

引擎逐逻辑 tick 推进节点加入、负载尖峰、网络抖动、节点故障和恢复事件。对每个运行中作业：

- 使用最近 5 tick 的每分片处理行数估算完成时间。
- 预计完成时间超过截止时间或分片所在节点失效时触发重调度。
- 只迁移超时分片或失效分片，未超时分片保持原节点。
- 迁移保留 `rows_done`，只从剩余行数继续扫描。
- 每次决策记录触发条件、超时分片、原节点、目标节点、目标评分、进度和迁移前后 ETA。

### 5. 静态轮询基准

独立基准对同一作业流和同一事件序列运行，不参考负载、历史耗时或评分。它按目标区域节点顺序逐作业轮询，将一个作业的全部分片压到轮询选中的节点。报告逐作业给出：

- 自适应与静态轮询完成时间和截止时间满足情况。
- 改善 tick 数、加速比、尾延迟和慢节点拖延分片数。
- 自适应慢于基准、截止时间退化或双方未完成的作业清单 `manual_review_jobs`。

尾延迟定义见报告：

```text
tail_length_ticks = max(completion) - median(completion)
```

### 6. 持久化与诊断

状态文件包含节点遥测窗口、资源预留、分片进度、作业状态、评分计划、重调度事件、分配轨迹、诊断和轮询游标。写入采用临时文件加原子替换。

无法满足的作业输出包含 `code`、`reason`、`details` 和 `suggested_actions` 的诊断。覆盖：

- `MEMORY_LIMIT_EXCEEDED`
- `CPU_SLOTS_EXHAUSTED`
- `NO_AVAILABLE_NODE`
- `DEADLINE_TOO_TIGHT`
- `DEADLINE_MISSED`
- `RESCHEDULE_NO_TARGET`
- `HORIZON_REACHED`

## 验证

```bash
python3 -m unittest discover -v
```

测试覆盖固定种子复现、输入错误码、降级评分、资源约束、负载尖峰触发迁移、进度保留、轮询基准劣化、续算一致性和不可满足作业诊断。

命令行中断续算可这样逐字段核对：

```bash
python3 main.py --output-dir /tmp/full --no-verify-resume
python3 main.py --output-dir /tmp/resumed --stop-at 36
python3 main.py --resume /tmp/resumed/state.json --output-dir /tmp/resumed
cmp /tmp/full/scheduling_report.json /tmp/resumed/scheduling_report.json
cmp /tmp/full/state.json /tmp/resumed/state.json
```

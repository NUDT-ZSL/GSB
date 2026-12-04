# 建筑材料检测 GPU 资料交接调度内核

一个完全本地、确定性、可反复运行的离散整数时隙调度系统。它读取固定种子生成的检测推理请求与共享 GPU 实例清单，完成请求校验、松弛度排序、版本/显存可行性匹配、按松弛度分配、冲突抢占与剩余工作量恢复、违约归因，并把全过程写入 SQLite；支持从已提交轮次检查点续算，且续算结果与不中断全量运行一致。

原始任务书归档在 [`docs/TASK_SPEC.md`](docs/TASK_SPEC.md)。

## 快速开始

要求 Python 3.10+（开发环境为 Python 3.14）和 NumPy；SQLite 与其他功能均使用标准库。

```bash
python3 -m pip install -r requirements.txt

# 1. 物化固定种子样本和三类验收锚点
python3 run.py generate

# 2. 运行默认主样本，写 SQLite 与 JSON/CSV/Markdown 报告
python3 run.py run \
  --input data/samples/seed_20261205 \
  --db outputs/gpu_scheduler.db \
  --out-dir outputs/default

# 3. 运行 38 项端到端验收（锚点、守恒、SIGKILL/崩溃后续算一致性）
python3 run.py acceptance

# 或一键执行：生成 -> 默认调度 -> 验收 -> 单元测试
bash scripts/reproduce.sh

# 仅运行单元测试
python3 -m unittest discover -s tests -v
```

`python3 run.py all` 会重新生成数据、运行默认样本、执行验收，并写出 `artifacts/result.json` 总指针。

## 中断与续算

每个逻辑轮次在一个 SQLite 事务中提交占用曲线、分配状态、事件和完整检查点；未提交轮次不会进入 `round_checkpoints`。

```bash
# 在第 6 个已提交轮次后干净暂停
python3 run.py run \
  --input data/samples/seed_20261205 \
  --db outputs/staged.db \
  --run-id staged \
  --max-rounds 6 \
  --out-dir outputs/staged

# 从最近检查点继续到完成
python3 run.py resume \
  --db outputs/staged.db \
  --out-dir outputs/resumed

# 验收还覆盖两种真实中断：
python3 run.py run ... --kill-after-round 5       # 提交第 5 轮后 SIGKILL
python3 run.py run ... --crash-before-round 3     # 第 3 轮处理后、提交前退出
```

`artifacts/acceptance/acceptance_report.json` 中 `resume parity` 检查会比较全量运行与续算的 `assignments`、`occupancy_curve`、`preemptions`、`recoveries`、`completions`、`violations` 和 `conservation`。

## 输入契约

生成器在 `data/samples/seed_20261205/` 下写出：

- `requests_raw.json`：原始请求流，可含重复到达和非法记录。
- `instances.json`：GPU 实例清单。
- `model_catalog.json`：模型类型到驻留版本、显存换算系数、默认可否抢占的声明。
- `generator_config.json` / `truth.json`：固定种子配置、合并规则、公式和锚点真值。

请求字段：

```json
{
  "request_id": "MAIN-R001",
  "model_type": "vision_material",
  "arrival": 12,
  "compute": 4,
  "deadline": 30,
  "preemptible": true
}
```

实例字段：

```json
{
  "instance_id": "GPU-A1",
  "memory_capacity": 48,
  "compute_capacity": 4,
  "resident_versions": ["MV-3.2", "TD-2.1"]
}
```

业务约定：

- 按 `request_id` 合并重复到达：`arrival=min`、`deadline=min`；生成样本中同 ID 的模型与算力一致。
- 未知模型、`compute<=0`、截止早于到达的请求输出 `E_REQ` 诊断并跳过。
- 松弛度：`slack = deadline - arrival - compute`，使用 NumPy `int64` 整数向量核算。
- 排序唯一依据：`(slack ASC, deadline ASC, request_id ASC)`。
- 显存需求：`memory_required = memory_coefficient * compute`。
- 可行性要求模型版本在实例 `resident_versions` 中且 `memory_required <= memory_capacity`。
- 无任何可行实例时输出 `E_NOFIT`，并区分 `INSTANCE_SHORTAGE`（无对应驻留版本）与 `MEMORY_SHORTAGE`（版本兼容实例显存全部不足）。

## 调度语义

逻辑时间为整数时隙，时隙 `t` 表示区间 `[t, t+1)`，完成时刻取时隙端点。`compute` 是归一化工作量：一个运行请求每个时隙消耗 1 个算力单位并扣减 1 剩余执行量；因此无等待时完成时刻为 `arrival + compute`。实例 `compute_capacity` 是同一时隙可并行的算力槽数，`memory_capacity` 是并发驻留显存上限。

每轮执行顺序：

1. 恢复上一轮仍在运行的段并预占当前时隙资源。
2. 引入 `arrival == t` 的请求。
3. 按松弛度键动态处理待调度队列；当前时隙资源不足时先尝试其他可行实例。
4. 仍无法放置时启动仲裁：仅可挤出优先级键严格更大的在跑请求；优先级键为 `(slack, deadline, request_id)`，值越小优先级越高。
5. 被挤出请求写入抢占事件（挤出者、实例、时段、剩余量），释放当前时隙资源并回到队列；其已执行工作量不丢失。
6. 被抢占请求再次获得实例时生成恢复记录，计算 `slack_at_recovery = deadline - recovery_round - remaining_work`；负值标记 `PREEMPTION_DELAY` 候选。
7. 记录逐实例、逐轮的显存/算力占用和按模型版本分组的占用；执行时隙并结转剩余量。
8. 全部到达且队列/活动为空后生成完成时刻、违约清单、归因和守恒报告。

实例选择采用可复核的确定性最紧负载策略：在可行实例中选择 `(当前算力占用, 当前显存占用, instance_id)` 最小者。资源不足的请求保留在队列，后续时隙重试，不会被丢弃。

## 违约归因

违约清单将已完成超期请求按 `overdue_amount DESC, request_id ASC` 排序；无完成时刻的 `E_NOFIT/UNFINISHED` 记录作为未排程违约附在清单末尾，并在 `no_fit` 结果与 CSV 中单独列出。归因三类：

- `INSTANCE_SHORTAGE`：无驻留模型实例，或共享 GPU 算力/显存峰值容量导致排队；证据包含候选实例、等待轮次和容量曲线。
- `MEMORY_SHORTAGE`：模型版本兼容的全部实例显存容量均小于请求显存；证据包含需求显存与最大兼容容量。
- `PREEMPTION_DELAY`：恢复时 `deadline - recovery_round - remaining_work < 0`；证据包含抢占链、恢复轮次、等待时长和负松弛。

## 验收锚点

`data/scenarios/` 下有四个固定场景，`python3 run.py acceptance` 会逐项核对：

| 场景 | 验收重点 | 关键真值 |
|---|---|---|
| `deadline_cluster` | 截止集中、松弛度排序、同优先级裁决、抢占与恢复 | `DC-LONG` 在 t=2 被 `DC-U04` 挤出，剩余 4；t=4 在 `DC-A` 恢复，完成 t=8 |
| `memory_shortage` | 显存恰好边界与恰好不足 | `MEM-EXACT` 需 14GB/卡 15GB 可运行；`MEM-BAD` 需 16GB/卡 15GB，`E_NOFIT/MEMORY_SHORTAGE` |
| `preempt_no_recovery` | 抢占后独占实例被占用、延迟恢复与归因 | `PRE-V01` t=4 被 `PRE-H01` 挤出时剩 6；t=8 恢复，等待 4，恢复松弛 -2，t=14 完成且超期 2 |
| `arbitration_tie` | 相同松弛下截止时刻、请求编号定序 | `TIE-B` 先于 `TIE-A`，完成时刻分别为 4、8 |

主样本 `data/samples/seed_20261205/` 还包含重复到达、3 条 `E_REQ`、无驻留版本、显存过大和一条独占版本抢占链。最近一次正式验收为 **38/38 PASS**，报告见 `artifacts/acceptance/acceptance_report.md`。

## 产物与数据库

默认运行写出：

- `outputs/default/result.json`：完整结构化结果。
- `outputs/default/slack_order.csv`、`feasibility_matches.csv`、`diagnostics.csv`、`no_fit.csv`。
- `outputs/default/assignments.csv`、`occupancy_curve.csv`。
- `outputs/default/preemptions.csv`、`recoveries.csv`、`completions.csv`、`violations.csv`、`conservation.csv`。
- `outputs/default/schedule_report.md`：会议复盘报告。
- `outputs/gpu_scheduler.db`：SQLite 账目库。

SQLite 表包括 `runs`、`instances`、`diagnostics`、`requests`、`feasibility`、`no_fit`、`assignments`、`occupancy_curve`、`preemption_events`、`recovery_records`、`completions`、`request_runtime`、`violations` 和 `round_checkpoints`。可直接用 `sqlite3 outputs/gpu_scheduler.db` 查询。

## 代码结构

```text
gpu_dispatch/
  config.py        路径、固定种子、声明式模型系数
  generator.py     固定种子主样本与四类验收场景物化
  normalization.py 读取合并、E_REQ、NumPy 松弛向量、可行性匹配
  engine.py        整数时隙状态机、仲裁、抢占恢复、占用矩阵
  analysis.py      完成/违约归因、排序、工作量与容量守恒
  storage.py       sqlite3 schema、按轮事务、检查点与恢复
  report.py        JSON/CSV/Markdown 导出与全量/续算比对
  acceptance.py     锚点真值、中断续算和端到端验收
  app.py           内存/SQLite 运行编排
  cli.py           generate/run/resume/acceptance/all 命令
tests/test_scheduler.py  9 个 unittest 用例
scripts/reproduce.sh     一键复现
```

所有随机样本由 `random.Random(seed)` 生成；调度过程本身不访问网络或外部服务，同一种子重复生成与运行结果保持确定。

# 校园计算与实验设施容量评估器

本项目面向实验课程集中提交场景，使用 Python 3 标准库完成台账归并校验、历史分桶、需求拟合、瓶颈与耗尽判断、组合应对方案、变更增量重算和独立全量比对。默认数据由固定种子生成，结果可逐字节复现。

## 快速开始

环境要求：Linux/WSL Ubuntu、Python 3.10 及以上；无需安装第三方包。

```bash
# 一条命令生成样本、基线评估、变更增量评估、全量重算和完整比对
python3 main.py

# 指定固定种子和输出目录
python3 main.py demo --output-dir artifacts/demo --seed 20261130

# 也可以使用模块入口
python3 -m campus_capacity demo --output-dir artifacts/demo --seed 20261130
```

默认输出：

- `artifacts/demo/data/`：台账、历史序列、基线计划、代价参数、变更声明和 `manifest.json`
- `artifacts/demo/baseline.json`：基线全量评估
- `artifacts/demo/incremental.json`：变更后的增量评估
- `artifacts/demo/full_recompute.json`：独立全量重算
- `artifacts/demo/comparison.json`：逐分桶、逐资源、逐方案的完整比对
- `artifacts/demo/demo_summary.json`：验收摘要

分步运行：

```bash
python3 main.py generate --output-dir data --seed 20261130
python3 main.py evaluate --input-dir data --output baseline.json
python3 main.py incremental --input-dir data --baseline baseline.json \
  --change data/change_request.json --output incremental.json
python3 main.py full --input-dir data --change data/change_request.json \
  --output full_recompute.json
python3 main.py compare --incremental incremental.json \
  --full-recompute full_recompute.json --output comparison.json
```

`change` 子命令可一次执行增量、全量和比对：

```bash
python3 main.py change --input-dir data --baseline baseline.json \
  --change data/change_request.json --output-dir changed
```

运行验收测试：

```bash
python3 -m unittest discover -s tests -v
```

## 默认样本的验收结果

固定种子 `20261130` 的样本包含以下可恢复异常，全部输出结构化错误码，合法批次和分桶继续计算：

| 错误码 | 数量 | 默认样本位置 |
|---|---:|---|
| `SPEC_FIELD_CONFLICT` | 1 | `vol-2` 重复台账，`storage_gb_per_bin` 为 850/900 |
| `EXPANSION_LIMIT_FIELD_CONFLICT` | 1 | `vol-2` 重复台账，扩容上限为 400/450 |
| `EXPANSION_LIMIT_MISSING` | 1 | `node-3` 无扩容上限，按 0 处理 |
| `DANGLING_PARENT_REFERENCE` | 1 | `vol-3.parent_id=room-missing` |
| `PLAN_UNKNOWN_EXPERIMENT_TYPE` | 1 | 基线 `P-BAD-TYPE`（变更后按实际计划项数量统计） |
| `PLAN_WEEK_OUT_OF_RANGE` | 1 | 基线 `P-BAD-WEEK` 引用第 20 周 |

基线人工标注关键值：

| 项目 | 值 |
|---|---|
| 首先耗尽资源 | 第 9 周 AM，`node-1`，共享算力节点 |
| 该桶需求 | `339.235934 GPU 小时` |
| 规格上限 | `220 GPU 小时` |
| 余量 | `-119.235934 GPU 小时` |
| 缺口 | `119.235934 GPU 小时` |
| 瓶颈出现次序 | 周 9 AM `node-1` → 周 10 PM `node-2` → 周 12 AM `vol-1` → 周 15 PM `node-3` |
| 约束判定示例 | `node-1` 峰值超过规格上限和扩容上限之和，扩容上限是最终约束者；`vol-1` 可由扩容覆盖，规格上限是当前约束者 |
| 基线推荐方案 | `S01`，总代价 `155.298035`，5 个批次后移动作 + 3 个批次拆分动作 + 2 个算力扩容动作 |

变更 `CR-2026H2-01` 后：

- 仅重算 3 个受影响分桶：`(9, AM)`、`(10, PM)`、`(14, PM)`；其余 45 个分桶直接复用基线对象。
- 变更后首先耗尽仍为第 9 周 AM 的 `node-1`，需求 `404.60163`，余量 `-184.60163`，并列入硬缺口。
- 独立全量重算比对覆盖 48 个教学周/时段分桶、384 个“分桶 × 资源”单元、8 个资源摘要和 8 套方案，差异数为 0。
- 比对明确记录 `sampling_used=false`、`deferred_comparison_used=false`、`comparison_is_complete=true`。

## 输入文件

### `ledger.json`

`resources[]` 统一登记实验机房、共享算力节点和共享实验存储卷：

```json
{
  "id": "node-1",
  "kind": "compute_node",
  "name": "共享 GPU 节点 N1",
  "parent_id": "room-a",
  "spec": {"compute_gpu_hours_per_bin": 220},
  "expansion_limit": {"compute_gpu_hours_per_bin": 120}
}
```

容量字段：

- `lab_room.seats`
- `compute_node.compute_gpu_hours_per_bin`
- `storage_volume.storage_gb_per_bin`

`experiment_types[]` 定义批次到机房、算力节点和存储卷的路由，以及批次规模建议范围。`batch_size_bands[]` 定义小/中/大规模分档，用于统计口径输出。

### `history.json`

```json
{
  "batch_id": "H0001",
  "type_id": "basic-python",
  "week": 1,
  "slot": "AM",
  "batch_size": 23,
  "duration_minutes": 120,
  "input_gb": 27.4,
  "output_gb": 22.3,
  "compute_gpu_hours": 20.1
}
```

### `plan.json`

每个计划批次含 `plan_id`、`type_id`、教学周、时段、规模、时长和可调整范围：

```json
{
  "plan_id": "P-W09-AM-GPU-A",
  "type_id": "gpu-training",
  "week": 9,
  "slot": "AM",
  "batch_size": 42,
  "duration_minutes": 180,
  "adjustment": {
    "max_shift_weeks": 2,
    "allowed_slots": ["AM", "PM", "EVE"],
    "max_split_parts": 2
  }
}
```

### `costs.json`

```json
{
  "storage_expansion_cost_per_gb": 0.8,
  "compute_expansion_cost_per_gpu_hour": 1.4,
  "defer_cost_per_student_per_week": 1.2,
  "defer_cost_per_student_per_slot": 0.45,
  "split_cost_per_student": 0.25,
  "max_schedule_actions": 8
}
```

### `change_request.json`

支持 `update`、`remove`、`add_batch`、`add_parallel_class` 和 `move`。例如：

```json
{
  "change_id": "CR-01",
  "operations": [
    {"op": "update", "plan_id": "P-W09-AM-GPU-A", "set": {"batch_size": 58}},
    {
      "op": "add_parallel_class",
      "source_plan_id": "P-W10-PM-DATA-A",
      "new_plan_id": "P-CHG-W10-PM-DATA-C",
      "week": 10,
      "slot": "PM",
      "batch_size": 50
    }
  ]
}
```

## 计算口径

### 台账归并和校验

- 同一 `id` 的资源只进入一次统一清单，冲突字段逐条写入 `SPEC_FIELD_CONFLICT`，采用首次声明并标记 `provisional`。
- 一个 id 的多条台账互相矛盾时仍可继续评估；冲突不会被静默合并。
- 缺少 `expansion_limit` 时，规格上限仍有效，扩容上限按 0；对应资源无法通过扩容消缺。
- 父引用不存在时资源仍可按自身规格参与计算，但归属链标记为不可追溯。
- 无法识别容量字段的容量资源从可计算清单中剔除；其他资源和其他批次继续。

### 历史分桶与边缘批次

- 分桶键是 `(teaching_week, daily_slot)`。
- 不使用抽样。批次按分钟与各时段桶的重叠比例线性分摊。
- 不足一整桶的短批次只占其实际分钟比例；跨时段批次会拆分到相邻桶。
- 超出教学周期末尾的分钟不入桶，并输出 `HISTORY_DURATION_OUT_OF_HORIZON` 或 `PLAN_DURATION_OUT_OF_HORIZON`。
- `type_size_band_statistics[]` 给出每个“实验类型 × 规模档 × 周 × 时段”的批次等价数、学生等价数、输入/输出/存储总量、算力小时、每批次均值、每学生均值和部分桶观测数。
- `type_size_band_summary[]` 按“实验类型 × 规模档”汇总全部教学周/时段，直接给出该组合的总消耗、每批次均值、每学生均值和覆盖桶数。

### 需求映射

- `storage_gb = input_gb + output_gb`。
- `compute_gpu_hours` 使用历史记录的算力占用小时。
- 对每个实验类型，以 `batch_size` 为唯一外推特征做普通最小二乘：

```text
storage_gb        = max(0, intercept + slope_per_student * batch_size)
compute_gpu_hours = max(0, intercept + slope_per_student * batch_size)
```

- 训练集方差不足时退化为“学生均值 × 规模”；没有历史数据时模型标记不可用，受影响计划项跳过并给出错误码。
- 模型输出包含样本数、观测规模范围、截距、斜率、`R²` 和拟合方法。

### 容量、余量和耗尽

- 每个分桶对每个资源计算：`margin = spec_capacity + capacity_added - demand`。
- `deficit = max(0, -margin)`。
- `hard_capacity = spec_capacity + expansion_limit`，`hard_deficit` 表示满额扩容后仍不足。
- `SPEC_DEFICIT`：规格上限不足但扩容可覆盖。
- `HARD_DEFICIT`：扩容上限也不足。
- `expected_depletion_bin`：该资源第一次出现负余量的教学周/时段。
- `bottleneck_events`：每个瓶颈资源首次出现缺口的时序，`sequence` 给出全局出现次序。
- `constraint_verdict` 明确说明约束者：
  - `spec_limit_binding_expansion_can_cover`
  - `expansion_limit_caps_even_full_expansion`
  - `no_capacity_binding`

## 应对方案

方案动作：

- `expansion`：对存储卷或算力节点增加容量，不得超过对应 `expansion_limit`。
- `defer_batch`：把批次后移到允许的教学周和时段，满足 `max_shift_weeks` 与 `allowed_slots`。
- `split_batch`：按 `max_split_parts` 拆成两批并放到两个桶，拆分代价按学生数计。

每项方案均有：

- `total_cost`
- `cost_breakdown`（存储扩容、算力扩容、后移、拆分）
- `actions`
- `constraints_satisfied`
- `remaining_bottleneck_count=0`
- `remaining_hard_capacity_violation_count=0`
- `rank` 与 `minimality`

`actions[]` 按实际执行顺序输出；若后一个动作引用前一个拆分产生的新批次，拆分动作会先出现。

求解器先对每个缺口资源生成扩容和受限的批次调整候选，穷举声明的组合空间，再用三种残余修复策略补足，最后对首选方案做逐动作删除检查。首选方案的 `minimality.status` 为 `proven_minimum_in_declared_candidate_space`：在有限候选空间和调整上限内，没有更低代价的可行方案；`scope_note` 同时明确未生成的更大调整空间不参与该最小性证明。所有输出方案已经按总代价和可行性排序。

## 增量重算与全量比对

增量路径：

1. 对比变更前后计划项实际影响的 `(week, slot)`，得到受影响分桶。
2. 只对这些分桶重建批次需求和资源余量。
3. 未受影响分桶深拷贝基线结果，不做延迟计算或抽样。
4. `affected_scope.recomputed_bins[]` 保存重算前后哈希；`reused_bins[]` 保存复用对象哈希。
5. `optimization` 基于合并后的完整结果重排方案。

独立全量路径重新读取台账和历史、重新拟合、完整生成所有分桶与方案，不复用增量结果。

比对路径覆盖：

- 每个分桶的总需求
- 每个“分桶 × 资源”的资源需求、规格容量、有效容量、硬容量、余量、缺口、硬余量、硬缺口、状态和约束类型
- 每个资源摘要的峰值、最大缺口、首次耗尽桶、是否瓶颈、约束判定
- 瓶颈事件与主瓶颈
- 每套方案的总代价、代价拆分、动作清单、剩余瓶颈数和硬容量违反数

有差异时，`differences[]` 的 `locator` 精确到教学周、时段、资源条目、方案排名和字段名。没有差异时 `identical=true` 且 `differences=[]`。

## 结构化错误码

所有问题项格式：

```json
{
  "code": "SPEC_FIELD_CONFLICT",
  "severity": "error",
  "message": "...",
  "source": "ledger",
  "path": "resources[8].spec.storage_gb_per_bin",
  "locator": {
    "resource_id": "vol-2",
    "entry_index": 8,
    "first_entry_index": 7,
    "field": "storage_gb_per_bin"
  },
  "impact": "采用首次声明值；冲突资源标记为 provisional",
  "recoverable": true
}
```

主要错误码：

- 台账：`SPEC_FIELD_CONFLICT`、`EXPANSION_LIMIT_FIELD_CONFLICT`、`DUPLICATE_RESOURCE_ID`、`RESOURCE_KIND_CONFLICT`、`EXPANSION_LIMIT_MISSING`、`DANGLING_PARENT_REFERENCE`、`RESOURCE_SPEC_MISSING`
- 历史：`BATCH_UNKNOWN_EXPERIMENT_TYPE`、`BATCH_WEEK_OUT_OF_RANGE`、`BATCH_SLOT_INVALID`、`HISTORY_MEASUREMENT_MISSING`、`HISTORY_DURATION_OUT_OF_HORIZON`
- 计划：`PLAN_UNKNOWN_EXPERIMENT_TYPE`、`PLAN_WEEK_OUT_OF_RANGE`、`PLAN_ROUTE_RESOURCE_NOT_FOUND`、`PLAN_DUPLICATE_ID`、`PLAN_BATCH_SIZE_OUT_OF_RANGE`
- 变更：`CHANGE_PLAN_NOT_FOUND`、`CHANGE_DUPLICATE_PLAN_ID`、`CHANGE_OPERATION_UNKNOWN`、`CHANGE_UPDATE_FIELD_NOT_ALLOWED`
- 方案：`NO_FEASIBLE_REMEDIATION`

`input_validation.evaluation_scope` 说明合法分桶继续评估的范围；`input_validation.by_code` 给出各错误码计数。

## 代码结构

- `campus_capacity/generator.py`：固定种子数据生成
- `campus_capacity/core.py`：台账校验、历史聚合、回归、计划校验、外推与瓶颈摘要
- `campus_capacity/optimizer.py`：扩容、后移、拆分组合方案求解
- `campus_capacity/workflow.py`：基线、变更、增量、全量、完整比对
- `campus_capacity/cli.py`：CLI
- `tests/test_capacity.py`：确定性、异常、数值、方案约束、增量复用和全量一致性测试

## 复现性说明

- 所有随机过程使用 `random.Random(seed)`，默认种子固定。
- `manifest.json` 保存每个输入文件的 SHA-256。
- 所有 JSON 输出使用排序键和固定缩进。
- 浮点输出统一四舍五入到 6 位小数，避免增量/全量路径的展示噪声。

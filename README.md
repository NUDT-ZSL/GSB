# triscale

面向共享科学计算平台的确定性分析项目，用于：

- 从任务 DAG、资源声明和历史运行统计估计逐任务开销与 95% 预测区间；
- 用鲁棒基线识别数值异常、资源声明偏高、时长/显存离群；
- 以 `float16` 存放三角矩阵、`float64` 累加，按行块完成前代/回代；
- 对每个任务自适应调整损失缩放因子，并持久化完整调整轨迹；
- 将开销、历史异常、数值稳定性、缩放轨迹和调度建议按 `task_id` 关联；
- 用固定种子生成可复现的任务、依赖、统计和数值边界样本。

项目只依赖 NumPy，不使用真实平台数据、外部服务或网络。

## 环境

在 WSL Ubuntu / Linux 下执行：

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

也可直接使用已经装有 NumPy 的 Python 3 环境。随后执行：

```bash
python3 -m unittest discover -s tests -v
python3 -m triscale run
python3 -m triscale verify
python3 -m triscale trace --task-id task-0001
```

`run` 默认在 `outputs/` 写入：

| 文件 | 内容 |
| --- | --- |
| `tasks.json` | 确定性生成的任务、依赖、声明、历史统计、矩阵参数和仅用于验收的合成真值 |
| `results.json` | 逐任务开销、异常标签、求解结果、异常计数、稳定性、缩放轨迹、建议和全局调度 |
| `trajectories.sqlite3` | 逐任务轨迹 payload、规范化调整事件表和逐步审计表 |

## 可复现生成器

默认命令等价于：

```bash
python3 -m triscale run \
  --seed 20261202 \
  --tasks 24 \
  --density 0.18 \
  --anomaly-ratio 0.20 \
  --condition-tier medium \
  --history-runs 6 \
  --steps 10 \
  --initial-scale 128
```

条件档位为 `low`、`medium`、`high`、`extreme`。依赖只会从较小编号任务指向较小编号任务之后的任务，因此始终是 DAG。异常注入按轮转方式覆盖：

- `numerical_anomaly`：历史浮点异常/非有限运行显著增加，并在求解 RHS 中放置上下溢边界步；
- `resource_overdeclaration`：显著放大 CPU/GPU/内存声明，但不刻意放大实际运行统计；
- `duration_outlier`：显著放大历史时长。

相同参数得到完全相同的 JSON；`synthetic_ground_truth` 只写入 `tasks.json` 供独立验收，模型和检测器不会读取它。

只生成样本、或对固定样本重放分析：

```bash
python3 -m triscale generate --tasks 24 --output outputs/tasks.json
python3 -m triscale run --input outputs/tasks.json --output-dir outputs/replay
```

## 开销模型

特征包括：

- 依赖入度 `indegree`、传递下游规模 `downstream_size`；
- CPU/GPU/内存声明、`gpu_per_cpu`/`host_per_gpu`、声明值相对历史实际 P50 的比例，以及每矩阵维 CPU 声明；
- 历史时长 P50、显存 P50/P90、主机内存 P90；
- 历史浮点异常总次数、非有限运行次数；
- 矩阵规模、`n²` 工作量代理和条件难度档位。

目标是历史时长 P90，即调度预留更关心的尾部成本。模型先标准化特征，再求解固定 `alpha=1.0` 的岭回归正规方程：

```text
beta = (X_std^T X_std + alpha I)^-1 X_std^T (y - mean(y))
```

预测区间使用残差方差、杠杆值和 95% t 临界值的解析高斯预测区间。全过程无随机数，重复处理同一输入会得到相同的模型参数、预测和区间。`results.json` 的 `metadata.cost_model` 保存均值、尺度、标准化系数、截距、残差标准差和 R²。

## 历史异常检测

对每个统计量使用跨任务中位数和 MAD：

```text
robust_z = (observed - median) / max(1.4826 * MAD, floor)
```

阈值为 `robust_z > 3.5`，并对异常次数要求观测值至少为 3。检测四类标签：

- `numerical_anomaly`：历史浮点异常总次数显著偏高；
- `resource_overdeclaration`：GPU/主机内存声明相对实际 P50，或每矩阵维 CPU 声明显著偏高；
- `duration_outlier`：历史时长 P90 显著偏高；
- `memory_outlier`：峰值显存 P90 显著偏高。

每条标签在 `history_anomaly.evidence` 中保留触发指标、观测值、基线中位数/MAD、鲁棒 z、阈值和规则文本。

## 混合精度三角求解

实现位于 `triscale/kernel.py`：

1. 三角矩阵生成后立即转为 `float16` 并只以低精度保存；
2. 求解不构造逆矩阵，也不物化完整中间矩阵；
3. 按行块分别执行 lower forward substitution 或 upper back substitution；
4. 每个块只临时上采样当前系数块，点积与累加均在 `float64` 中进行；
5. 每一步检查缩放后的 RHS 和解向量是否超过 `float16` 最大值或下溢为 0；
6. 输出解向量、逐任务溢出/下溢值计数、溢出/下溢尝试数以及迭代次数。

矩阵系数虽以 `float16` 存储，消元与累加不会退回低精度。
`kernel.solved` 表示是否得到有限解，`kernel.overflow_free_solution` 表示选中尝试是否无溢出；极端条件下可能得到有限但仍有溢出风险的解，两者不可混用。

## 自适应损失缩放

`triscale/scaler.py` 默认策略：

- 溢出：`scale = max(min_scale, scale * 0.5)`；
- 下溢：`scale = min(max_scale, scale * 2)`，以保留小幅值；
- 连续 3 次安全：`scale = min(max_scale, scale * 2)`；
- 任何溢出或下溢都清零安全连续计数；
- 每个求解步骤结束后执行最终探测，直到获得非溢出的有限解；若上下溢尺度无法同时满足，保留最近的非溢出解；若最小缩放仍无法把解压入 `float16` 范围，则输出可用的有限 `float64` 解，但将 `overflow_free_solution` 置为 `false` 并标记剩余风险。

每次实际调整写入 `scaling.events`：

```json
{
  "sequence": 1,
  "step": 2,
  "phase": "step",
  "trigger": "safe_streak",
  "trigger_condition": "3 consecutive safe steps reached growth_interval=3",
  "before_scale": 128.0,
  "after_scale": 256.0,
  "safe_streak_before": 2,
  "safe_streak_after": 0,
  "details": {
    "overflow_count": 0,
    "underflow_count": 0
  }
}
```

`scaling.steps` 另存每次尝试的缩放前后值、RHS/解向量溢出与下溢计数、最大幅值和本次调整，因此没有调整的步骤也可审计。

## 稳定性判定

判定只使用实际求解异常和缩放轨迹，不读取历史注入真值：

- `stable`：没有溢出或下溢尝试；
- `overflow_risk`：至少一次溢出，且没有下溢；
- `underflow_risk`：至少一次下溢，且没有溢出；
- `unstable_both`：同时出现溢出和下溢。

`stability.evidence` 逐项关联步骤编号、异常种类、计数、缩放前后值和调整触发原因。`trajectory_digest` 是轨迹的规范化 SHA-256，用于重放核对。相同任务和相同输入会得到一致等级、证据和摘要。

## 关联输出与建议

`results.json` 的每个任务同时包含：

```text
task_id / dependencies / declared / features / cost
history_anomaly / kernel / stability / scaling / recommendation
```

任务建议类别明确区分：

- `resource_reallocation`：历史声明偏高或时长/显存离群，按实际 P90 上浮 15% 重设资源；
- `scaling_policy`：只有数值风险，需要调整初始缩放或回退/增长策略；
- `both`：资源和缩放均需调整，避免把数值异常误归因为资源声明；
- `monitor`：无显著偏离，保持观察。

全局 `scheduling` 给出拓扑序、预测成本关键路径、各类任务列表和总体策略。关键路径使用 P90 预测成本，`cost.ci95_high_ms` 可用于资源预留上限。

## 轨迹持久化与回溯

SQLite 表：

- `task_results`：完整逐任务结果；
- `trajectories`：完整缩放轨迹 JSON；
- `trajectory_events`：规范化调整序列，按 `(task_id, sequence)` 查询；
- `trajectory_steps`：每次求解尝试的逐步审计记录。

回溯单个任务：

```bash
python3 -m triscale trace --task-id task-0001 --db outputs/trajectories.sqlite3
```

核对所有内存轨迹与 SQLite 记录完全一致：

```bash
python3 -m triscale verify \
  --results outputs/results.json \
  --db outputs/trajectories.sqlite3
```

## 测试

测试覆盖：

- 固定种子生成完全一致、不同种子产生不同输入；
- 开销模型参数和预测可复现、预测落在区间内、手工参数计算一致；
- 三类注入异常均被检测且证据可查；
- 分块 lower/upper 三角求解与稠密参考解一致；
- 溢出边界样本回退、下溢边界样本上调，等级与轨迹一致；
- 完整流水线可复现，SQLite 回溯与内存轨迹逐字段一致。

```bash
python3 -m unittest discover -s tests -v
```

## 局限

- 数据为合成数据，用于验证方法、契约和确定性，不代表真实平台性能分布。
- 预测区间采用高斯残差近似；生产环境可在同一特征契约上替换为稳健回归或分位数回归。
- 当前 `float16` 检测边界用于模拟低精度存储限制；实际 GPU 内核可按硬件 dtype 替换。
- 稳定性等级表示当前批次与缩放策略下的风险，不等同于问题的数学条件数证明。

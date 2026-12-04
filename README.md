# 高校共享科学计算平台确定性调度内核

本项目是一个仅依赖 Python 3 标准库的本地调度内核。它以固定整数种子重建作业、节点、历史统计和逻辑时刻事件，完成用量估计、逐节点整数评分、放置/拒绝诊断、高优抢占迁移、增量重算审计、逐作业视图和快照续算。

## 快速开始

```bash
python3 --version                 # 3.x，无需第三方包
./run.py --seed 20261205 --out artifacts/demo
./run.py verify --out artifacts/demo
python3 -m unittest discover -s tests -v
```

默认种子是 `20261205`，默认输出目录是 `artifacts/seed-20261205`。入口脚本可直接执行；`--seed` 是可复现的固定种子参数。

常用视图和审计命令：

```bash
./run.py view --out artifacts/demo --job-id job-hp-01
./run.py view --out artifacts/demo --node-id node-02
./run.py diff --out artifacts/demo
./run.py diff --before artifacts/demo/snapshots/state_000010.json \
              --after artifacts/demo/snapshots/state_000011.json
python3 tools/reference_scorer.py \
  --dataset artifacts/demo/dataset.json \
  --snapshot artifacts/demo/final_snapshot.json \
  --out artifacts/demo/reference_cli.json
```

中断与续算：

```bash
./run.py --seed 20261205 --out artifacts/resume-demo --max-events 5
./run.py --seed 20261205 --out artifacts/resume-demo --resume
```

续算会从 `snapshots/state_*.json` 的最新完整事件状态合并增量账本，再从下一个事件继续。单元测试会把续算结果与一次不中断运行逐字段比较。

## 项目结构

- `run.py`：统一命令行入口，支持 `run`、`view`、`diff`、`verify`。
- `gsb_scheduler/generator.py`：固定种子作业、节点负载样本和事件生成器。
- `gsb_scheduler/estimator.py`：CPU/内存估计、偏差范围、超额声明建议。
- `gsb_scheduler/scoring.py`：整数评分因子与分解、降权原因。
- `gsb_scheduler/kernel.py`：放置、诊断、抢占迁移、全量重放比对、快照。
- `gsb_scheduler/views.py`：逐作业和逐节点视图。
- `gsb_scheduler/snapshot_diff.py`：相邻快照决策差异。
- `tools/reference_scorer.py`：不导入调度内核的独立参考评分器。
- `tests/test_kernel.py`：验收分支与续算测试。

## 确定性估计公式

每个作业的历史记录按时间先后排序，第 `i` 条记录权重为 `i+1`（最新记录权重最大）。

CPU：

```text
observed_cpu = sum(weight_i * cpu_used_i) / sum(weight_i)
cpu_estimate = 0.85 * observed_cpu + 0.15 * (0.62 * declared_cpu)
cpu_interval = cpu_estimate +/- max(1.0, 1.28 * weighted_std)
```

内存：

```text
observed_mem = nearest_rank_p95(mem_used_mb)
mem_estimate = 0.85 * observed_mem + 0.15 * (0.58 * declared_mem_mb)
mem_interval = [min(mem_estimate, p50(mem_used_mb)), max(mem_estimate, max(mem_used_mb))]
```

无历史时使用声明先验：CPU 为 `0.62 * declared_cpu`，内存为 `0.58 * declared_mem_mb`，区间扩大到中心值的 70%–130% / 65%–135%。调度需求为 `ceil(cpu_estimate)` 和按 256 MB 向上取整的 `ceil_mem(estimate)`，因此声明偏高不会继续占用原声明容量。

下调建议规则：

```text
declared_cpu >= max(cpu_upper * 1.35, cpu_estimate * 1.5)
  OR declared_mem >= max(mem_upper * 1.35, mem_estimate * 1.5)
=> suggested_cpu = min(declared_cpu, max(1, ceil(cpu_upper * 1.15)))
   suggested_mem = min(declared_mem, ceil_256(mem_upper * 1.15))
```

同一作业、同一历史和同一声明下公式完全确定，参考工具会独立复算并比对 `scheduled_demand`。

## 节点评分

每个作业-节点候选分数为三项整数贡献之和，最大 900 分：

```text
quota_points = round(220 * max(0, remaining_cpu_after_job) / cpu_slots
                   + 180 * max(0, remaining_mem_after_job) / mem_limit_mb)

affinity_points:
  300  全部必需亲和标签匹配
  240  作业无亲和要求且节点有标签
   60  作业无亲和要求但节点标签缺失（显式降权）
    0  必需标签缺失（不可调度，并标注 missing_tags）

load_points = round(130 * sample_cpu_headroom + 70 * sample_mem_headroom)
              # 采样不可用、缺失或过旧时为 0，并在 factors 中写明原因
```

`remaining_*` 同时扣除节点外部负载采样、已放置作业的估计需求和候选作业自身需求。总分相同时按 `node_id` 升序决出。

放置选择只在 `eligible=true` 的节点中进行；亲和约束要求作业全部 `affinity_tags` 出现在节点 `affinity_labels` 中。不可调度诊断分为：

- `AFFINITY_NO_MATCH`：没有任何节点满足全部亲和标签，列出每个节点的标签、缺失标签和 `node_affinity_labels_missing`。
- `QUOTA_INSUFFICIENT`：存在亲和匹配节点但 CPU/内存配额不足，列出 `required`、`available`、`shortfall` 和单位。

## 抢占与迁移

优先级 4–5 的待调度作业在直接放置失败后尝试抢占：

1. 仅考虑亲和匹配节点。
2. 被抢占作业必须 `preemptible=true`、优先级低于到达作业，且移除后所属课题组运行用量仍不低于 `group_guarantees` 中的 CPU/内存保底份额。
3. 按低优先级、已运行时长从长到短、`job_id` 稳定排序选择受害作业；CPU 与内存缺口同时满足时立即停止，不继续多抢占。
4. 高优作业先落到目标节点，受害作业再按当前评分选择最高可用的迁移节点；无迁移目标时结构化记录为 `requeued`。

每条抢占记录包含原节点、目标候选节点及拒绝原因、已耗时、释放量、过量释放量、保底份额检查、迁移状态和恢复依据。

## 增量重算与全量比对

每个事件后：

- 负载事件只把被更新节点标记为脏节点，运行中的既有放置不重新选择。
- 声明事件更新该作业估计值，并重新评估待调度队列。
- 完成事件释放目标节点容量。
- 待调度队列按 `(优先级降序, 提交时刻, job_id)` 稳定处理。

随后从种子和事件 0 独立重放当前事件之前的全部事件，对每个作业比较 `status`、当前 `node_id`、估计 CPU/内存和放置总分。一致时记录 `no_divergence`；否则给出按 `job_id` 排序的首个分歧作业及字段。

## 快照与产物

`artifacts/demo/` 下主要文件：

- `dataset.json`：作业、节点、历史统计、保底份额和排序后事件。
- `estimates.json`：逐作业估计、区间、调度需求和下调建议。
- `scheduling_scores.json`：当前逐作业-节点评分分解、节点中心视图、放置时评分。
- `placements.json`：当前放置与完整放置历史。
- `diagnostics.json`：未解决诊断、完整诊断历史和分类计数。
- `preemptions.json`：抢占、迁移和重新排队记录。
- `local_vs_full.json`：逐事件局部结果与全量重放逐作业比对。
- `reference_verification.json`：独立参考评分器的估计、分值和排序比对。
- `views.json`：按作业和按节点组织的审计视图。
- `snapshot_diff.json`：最近两个事件快照决策变化。
- `latest_snapshot.json`：最新完整快照，可直接用于续算。
- `snapshots/state_*.json`：逐事件紧凑快照，包含该事件评分、放置、诊断和增量范围。
- `snapshots/pre_*.json`：声明变更或抢占前的上一版状态快照。
- `snapshots/index.json`：按事件序号和逻辑时刻索引所有状态快照及前置快照。

紧凑事件快照只保存动态作业状态和当时受影响作业的评分；加载时根据 `dataset.json` 恢复静态字段和历史统计，再合并所有事件的增量账本得到完整状态。

## 默认样本分支

种子 `20261205` 同时覆盖以下验收分支：

- 超额声明：`job-over-01`、`job-over-02` 等产生下调建议。
- 亲和缺失：`job-aff-01` 因 `archive` 标签无节点匹配。
- 配额不足：`job-quota-01` 的估计需求超过匹配节点容量。
- 高优抢占：`job-hp-01` 抢占 `job-pre-01`，后者从 `node-02` 迁移到 `node-01`。
- 保底保护：`job-hp-protected` 试图抢占 `group-D`，移除任一作业都会低于保底份额，因此被拒绝。
- 声明变更：`job-decl-01` 在声明事件后降低声明并重新放置。
- 负载不可用：节点负载事件中包含 `status=unavailable` 的样本，评分分解显式标记降权。
- 缺失亲和标签：`node-06` 标签为空，相关候选均带 `node_affinity_labels_missing` 原因。

## 验收结果

`./run.py verify` 和单元测试检查：

- 独立参考评分器逐作业分值、因子贡献和节点排序完全一致。
- 每个事件局部增量结果与从头全量重放逐作业一致。
- 超额声明、亲和缺失、配额不足、高优抢占、迁移、保底拒绝分支均有结构化输出。
- 中断后从最近快照续算，最终作业、节点、放置、诊断、抢占和校验和与不中断运行一致。
- 相邻快照差异能定位首个决策变化作业和变化字段。

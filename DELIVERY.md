# 航天器试验步骤多进程放行复验交付

本目录交付一个可复验的单机 PyTorch 多进程数据并行训练与放行审计闭环。工作区基线 `5d60c3e` 只包含题面 `README.md` 和 `artifacts/workspace.json`，未挂载额外语料或参考产物；因此本交付同时包含确定性语料生成器、独立单进程顺序参考、fork 多进程训练器、逐窗口账目比对器、故障注入定位和资源测量。所有随机过程均使用固定种子，CPU 线程数固定为 1。

## 一键复验

```bash
python scripts/run_acceptance.py
# 或
python -m trial_release.cli acceptance

python -m pytest tests/test_contract.py -q
python -m trial_release.cli benchmark-resource
```

完整验收约 20–30 秒（取决于本机并发负载），退出码 `0` 表示九类门槛全部通过并写入 `RELEASE`；非零表示 `HOLD`。

## 裁定与证据入口

- 最终裁定：`reports/release_decision.json`
- 总报告：`reports/acceptance/acceptance_report.json`
- 人读报告：`reports/acceptance/acceptance_report.md`
- 每日标准轮比对：`reports/acceptance/daily_comparison.json`
- 四种切分/窗口矩阵：`reports/acceptance/comparison_stress_mb{4,8}_aw{2,4}.json`
- 两轮一致性：`reports/acceptance/repeat_consistency.json`
- 更换到达顺序：`reports/acceptance/arrival_order_comparison.json`
- 边界批次：`reports/acceptance/boundary_report.json` 与各 `boundary_*_comparison.json`
- 资源限制：`reports/acceptance/resource_report.json`
- 梯度/提交故障演练：`reports/acceptance/fault_diagnosis.json`
- 取消/补传归属诊断：`reports/acceptance/attribution_diagnosis.json`
- 配额与归属回读样例：`reports/acceptance/ledger_readback_check.json`

每个运行目录（例如 `reports/runs/daily_standard_parallel/`）包含：

- `step_outputs.jsonl`：按 `processing_seq` 排序的逐步骤预测，含 `step_id`、`experiment_id`、窗口、微批、进程 rank、参数版本和位置分数。
- `gradient_ledger.jsonl`：`path_consumption`、`consumer_reduction`、`parameter_reduction`、`window_reduction_account` 四类逐窗口账目。
- `optimizer_ledger.jsonl`：每个累积窗口一次提交、提交序号、前后参数版本和参数摘要。
- `attribution_table.jsonl`：每条到达事件的去重、取消、撤销、补传或采纳结论。
- `quota_ledger.jsonl`：配额 token、凭据哈希、证据事件和消费状态。
- `weighted_stats.json`：总体、试验编号和短片段/高填充分段的有效位置加权统计。
- `run_manifest.json`：配置、语料 SHA256、到达顺序摘要、边界标记和确定性信息。
- `runtime.json`：稳定 rank 到 OS PID 的映射和耗时；不参与跨轮 canonical 字段哈希。

## 口径与实现要点

- 语料档：`standard` 为日常混合档；`stress_max` 为上限档，384 个有效步骤中 326 个含长度 1–2 的短参数片段、206 个为填充率不低于 75% 的高填充步骤，并叠加 24 次重复投放、6 个步骤取消、2 组交付取消和 16 个/组取消后补传。
- 到达方案：事件按固定种子分小块并乱序；解析器按到达序处理同一 `delivery_token`，保留取消事件、撤销交付组和授权补传凭据。最终处理顺序由“最终采纳事件的到达序号”决定，因此更换到达顺序会按同一规则重新生成参考和账目。
- 掩码模型：`TrialStepSequenceModel` 的 `shared_core` 是所有参数片段、微批和进程副本共享的序列子模块；填充位置在投影后和 GRU 输出后均被掩码，全填充批次的共享参数梯度实测为零。
- 多进程：协调器创建 2 个 fork worker；每个累积窗口按 `local_mb_index % worker_count` 分配微批，worker 只计算本路径前向/反向和路径账目，协调器按全局微批序收集贡献并做确定性归约，然后只提交一次 SGD。
- 独立参考：`trial_release/reference.py` 在单进程中按同一窗口计划顺序执行完整前向/反向、累积和提交；它还输出相同的逻辑 worker 分配账目，用于逐窗口核对消费路径数、归约参数数、摘要和参数版本序列。
- 比对阈值：逐步骤输出与梯度在当前确定性实现下实测最大差为 `0`；合同门槛为输出 `1e-6`、梯度 `1e-5`、加权统计相对误差 `1e-3`、墙钟比 `<=4`、进程树峰值 RSS 合计 `<=1536 MiB`。
- 定位：比对器按窗口升序扫描梯度；越界时给出 `window_id`、参数、`microbatch_id`、`worker_rank/process_id` 和首个 `step_id`。提交漂移给出重复/缺失窗口、版本序列和首个步骤。

## 归属回读命令

```bash
python -m trial_release.cli query-attribution \
  --corpus data/generated/stress_max \
  --step-id STEP-T02-0350

python -m trial_release.cli query-attribution \
  --corpus data/generated/stress_max \
  --step-id STEP-T05-0005
```

第一个样例是“取消步骤被误计入”的演练定位对象（`EXP-T02`）；第二个是“取消交付后补传被重复投放”的演练定位对象（`EXP-T05`）。故障诊断会构造对应错误台账/归约并确认审计器能只定位到该试验和步骤。

## 代码结构

- `trial_release/corpus.py`：确定性语料、到达块、取消/补传/重复和边界批次生成。
- `trial_release/stream.py`：流状态机、归属表和配额台账。
- `trial_release/model.py`：掩码序列模型和摘要工具。
- `trial_release/planning.py`：微批/累积窗口计划、边界标记和张量组装。
- `trial_release/training_core.py`：共享前向/反向、逐步骤统计和梯度采集。
- `trial_release/reference.py`：独立单进程顺序全量参考。
- `trial_release/parallel.py`：fork 多进程训练、跨进程收集归约和提交。
- `trial_release/verify.py`：身份、输出、统计、梯度、提交和归属比对定位。
- `trial_release/acceptance.py`：全矩阵、重复/换序、边界、资源和报告编排。
- `trial_release/diagnose.py`：四类训练故障与两类归属故障注入。
- `tests/test_contract.py`：契约回归测试。

# 射电分片调度与抢占恢复系统 — 使用说明

仅依赖 Python 3 标准库，无需安装第三方包或外部服务。入口为 `main.py`。

## 命令

```bash
# 1. 固定种子生成三类场景输入（normal / preempt_mid / double_preempt）
python3 main.py generate --workdir workspace --seed 20261205

# 2. 生成并核对 GPU 配额批次调度计划
python3 main.py plan --workdir workspace --scenario double_preempt

# 3. 执行局部恢复与全量重跑模拟，持久化状态并产出全部报告
python3 main.py run --workdir workspace --scenario double_preempt

# 4. 仅读取两份状态做逐分片一致性比对
python3 main.py compare --workdir workspace --scenario double_preempt

# 5. 内置验收自测（确定性、闭包、淘汰、持久化、版本拒绝、中断续跑）
python3 main.py selftest --workdir workspace_selftest
```

## 模块结构

- `generator.py`：LCG 确定性随机源，同种子输出逐字节一致；样本覆盖正常节奏、抢占落在中段轮次、连续两次抢占（第二次为任务失败）。
- `dag.py`：解析分片/依赖/数据量/优先级；三色 DFS 识别自依赖与环，Kahn 算法拓扑分层；成环与被环阻塞的分片不进入可调度序列。
- `planner.py`：按优先级降序、数据量降序贪婪填批，严格不超 `total_gpu`，依赖未满足不进批；每批给出 GPU 分配、预计耗时与批次边界，并做资源/依赖真值核对与下调建议。
- `checkpoints.py`：最近可用检查点定位（缺失即回退起点）、冗余标记、强制保留（未完成分片/恢复流程引用）、冗余优先再 LRU 的淘汰裁决，逐条写明淘汰依据。
- `engine.py`：逐轮模拟，命中抢占/失败事件后推进到最近检查点偏移，沿依赖边反向求重算闭包；`local` 只重算闭包，`full` 从起点全量重跑。
- `accounting.py`：逐批槽时按已完成/待执行/重算三桶计量，对照阈值告警并给可下调批次建议。
- `compare.py`：逐分片比对保留检查点的迭代偏移、最终指标、完成迭代数与终态，报告首个不一致分片、偏移差与差异来源归因。
- `state.py`：状态 JSON 带 `state_version` 版本标记与输入指纹，版本或输入不符拒绝继续编排。

## 产出文件（每个场景目录下）

- `plan_report.md` / `.json`：拓扑分层、循环告警、批次明细、配额与依赖核对。
- `recovery_report.md` / `.json`：每次事件的最近检查点、恢复偏移、反向重算闭包与淘汰清单。
- `accounting_report.md` / `.json`：三类槽时分桶账目、阈值告警与下调建议。
- `comparison_report.md` / `.json`：局部重算 vs 全量重跑逐分片比对结论。
- `state.local.json` / `state.full.json`：可重启载入的持久化状态。

## 关键语义

- 槽时按 `迭代数 × 分片 GPU 需求` 累计；抢占浪费的迭代只进重算桶，成功迭代进已完成桶，重启不重复计入已完成分片。
- 检查点存储超配额时先淘汰同分片冗余旧点，再按最近使用时刻 LRU 淘汰；钉住项（未完成分片或恢复流程引用）强制保留，若因此仍超配额则显式告警。
- 全量重跑是恢复正确性的真值参照：任一闭包遗漏或偏移推进错误都会在 `comparison_report` 中暴露首个不一致分片及归因。

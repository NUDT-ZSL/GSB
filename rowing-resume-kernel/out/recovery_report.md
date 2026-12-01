# 赛艇训练抢占恢复报告

- 事件编号：`PREEMPT-ROW-20261202-001`
- 发生时间：2026-12-02T10:15:42+08:00
- 被回收运行：`run-rowing-20261202-a-preempted`
- 检查点：`ckpt-rowing-step003`（已提交优化器更新 3 个，对应全局步 0..2）
- 抢占位置：全局步 `3`（0-based）梯度累积窗口内，已完成微批 `2` / 4

## 1. 安全续训位点

- 恢复全局步：**`3`**（0-based；即第 4 个优化器步）
- 微批下界（步内，0-based）：**`2`**（下一个待消费微批；1-based 为第 3 个）
- 每 rank 微批序数下界：**`14`**（= 3×4 + 2）
- 续训段范围：微批序数 `14..23`，每 rank 10 个微批 / 40 个样本键，全 rank 合计 80 键

| Rank | 分片归属（遍历顺序） | 下界游标(分片#偏移) | 拼接流偏移 | 恢复首键 | 首键规范偏移 |
| --- | --- | --- | --- | --- | --- |
| 0 | shard-00, shard-02 | shard-02#8 | stream@56 | `ROW-B03-AM-S02-0007` | shard-02#6 |
| 1 | shard-01, shard-03 | shard-03#8 | stream@56 | `ROW-B04-AM-S03-0013` | shard-03#12 |

下界不变量校验：
- ✅ `lower_not_before_committed_step`：微批下界不回退到已提交优化器步边界之前
- ✅ `lower_not_past_unconsumed_samples`：微批下界不越过尚未消费的样本
- ✅ `alignment_consistent`：resume_global_step = done_ordinal // G，步内下界 = done_ordinal % G

## 2. Rank 分片归属对照

| Rank | 分片归属 | 拼接流键数 | 全局步数 | 微批数 | 每步键数 |
| --- | --- | --- | --- | --- | --- |
| 0 | shard-00, shard-02 | 96 | 6 | 24 | 16 |
| 1 | shard-01, shard-03 | 96 | 6 | 24 | 16 |

恢复后各 rank 归属与抢占前配置完全一致（同一 `sampling_config.json` 展开），遍历顺序为表中分片顺序 + 步块内确定性打乱。

## 3. 采样随机状态重放摘要

- 主种子：`20261202`；重放依据：已提交步数 3 与步内已完成微批数。

| Rank | 恢复首步 | 排列指纹 | 重放校验 | 恢复首个微批键序列 |
| --- | --- | --- | --- | --- |
| 0 | 3 | f8fed5ac69eb0497 | 一致 | `ROW-B03-AM-S02-0007`, `ROW-B03-AM-S02-0011`, `ROW-B03-AM-S02-0005`, `ROW-B03-AM-S02-0013` |
| 1 | 3 | 3dc88f394d132ab9 | 一致 | `ROW-B04-AM-S03-0013`, `ROW-B04-AM-S03-0003`, `ROW-B04-AM-S03-0010`, `ROW-B04-AM-S03-0005` |

完整排列（局部下标）见 `out/sites.json` 与 `out/recovery_report.json` 的 `replay_summary`。

## 4. 晚到补传片段与回填

- 受影响分片：shard-00, shard-01；新增补传键 9 个；需回填分片：shard-00, shard-01
- 被跳过的补传样本键（未进入抢占前/安全续训账本）：
  - `ROW-B01-AM-S00-L01`
  - `ROW-B01-AM-S00-L02`
  - `ROW-B01-AM-S00-L03`
  - `ROW-B01-AM-S00-L04`
  - `ROW-B01-AM-S00-L05`
  - `ROW-B02-AM-S01-L01`
  - `ROW-B02-AM-S01-L02`
  - `ROW-B02-AM-S01-L03`
  - `ROW-B02-AM-S01-L04`

### 分片 `shard-00`（rank 0）
- 索引键数 48 → 53，更早采集键 5 个，回填判定：**需要回填**

| 判定窗口 | 变化类型 | 补入键 | 回填前 | 回填后 |
| --- | --- | --- | --- | --- |
| 20261120T0621 | new_window | ROW-B01-AM-S00-L01, ROW-B01-AM-S00-L02, ROW-B01-AM-S00-L03, ROW-B01-AM-S00-L04, ROW-B01-AM-S00-L05 | - | n=5,mean=32.23,max=45.19,flag=True |
- 新触发异常窗口：20261120T0621；补传键采集时间早于分片原有范围，回填前对应时间桶样本缺失，桨频尖峰不会进入判定；回填后需重算这些窗口的桨频统计与异常标签，避免异常判定漂移。

### 分片 `shard-01`（rank 1）
- 索引键数 48 → 52，更早采集键 4 个，回填判定：**需要回填**

| 判定窗口 | 变化类型 | 补入键 | 回填前 | 回填后 |
| --- | --- | --- | --- | --- |
| 20261120T0619 | new_window | ROW-B02-AM-S01-L01, ROW-B02-AM-S01-L02, ROW-B02-AM-S01-L03, ROW-B02-AM-S01-L04 | - | n=4,mean=35.517,max=42.68,flag=True |
- 新触发异常窗口：20261120T0619；补传键采集时间早于分片原有范围，回填前对应时间桶样本缺失，桨频尖峰不会进入判定；回填后需重算这些窗口的桨频统计与异常标签，避免异常判定漂移。

## 5. 账本核对结论

- **safe_resume_exactly_once**：重叠键 0，缺失键（相对全集）0，无重复=True，无遗漏=True，首个分歧=无
- **naive_coarse_restart_overlap**：重叠键 16，缺失键（相对全集）0，无重复=False，无遗漏=True，首个分歧=key=`ROW-B03-AM-S02-0001` @step 3 mb 0 rank 0 shard-02#offset 0
- **late_backfill_disjoint**：重叠键 0，缺失键（相对全集）0，无重复=True，无遗漏=True，首个分歧=无

## 6. 续训段逐键比对

- 安全续训段 vs 未中断基线对应段：序列一致=True，键集合重叠 80 / 续训独有 0 / 基线独有 0，桨频指标指纹一致=True
- 产物：`out/resume_compare.json`、`out/ledger_diff.json`、`out/sites.json`

## 7. 风险提示与运维动作

- 粗粒度检查点只对齐到已提交优化器步边界；若从全局步 3 重新开始，会重复消费步 3 内已完成的 2 个微批（见 naive_coarse_restart 首个重叠）。
- 本内核保证样本键消费账本的 exactly-once；若训练运行时未在微批粒度持久化梯度累加器，需由调度层对未完成累积窗做重算或微批级检查点，避免优化器梯度口径漂移。
- 晚到补传涉及分片 shard-00, shard-01，其采集时间早于分片原有范围；回填前相关桨频判定窗口缺样本或漏判，回填后必须重算窗口指标与异常标签。
- 打乱重放依赖主种子、rank 流派生与固定 Fisher-Yates 顺序；恢复必须使用同一 sampling_config 与同一内核版本。
- 恢复前应交叉核对抢占事件 completed_microbatches 与账本高水位；二者不一致时以账本位点为准并人工介入。
- 数据并行 rank 分片归属以配置为准；分片索引版本变化会改变偏移映射，恢复时核对 sites.json 的 index_fingerprint。


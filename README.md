# 文化路线平台分层迁移编排

本项目使用 Python 3 标准库实现文化路线平台的访问热度计算、边缘缓存 / 区域存储 / 冷归档迁移编排、批次执行、断点续做、冷归档召回和迁移前后命中率对账。

## 快速运行

```bash
python3 main.py run --reset
python3 verify.py
python3 selftest.py
```

也可以一键执行：

```bash
bash run_demo.sh
```

根目录还提供两个兼容入口：`python3 generate_sample.py` 等价于 `python3 main.py generate`，`python3 run_pipeline.py` 等价于 `python3 main.py run --reset`。

默认固定种子为 `20261202`，统计截止时刻为 `1796140800000`（2026-12-02 00:00:00 +08:00）。直接运行 `python3 main.py` 等价于带 `--reset` 的全流程运行。

## 命令入口

- `python3 main.py generate --seed 20261202`：生成确定性资源清单与终端访问事件流。
- `python3 main.py analyze`：计算热度排序、容量压力、迁出候选和冷归档召回记录。
- `python3 main.py plan`：生成带宽预算约束下的有序批次计划和 CSV 明细。
- `python3 main.py execute`：按计划执行；已完成批次自动跳过，未完成批次从持久化状态续做。
- `python3 main.py resume`：`execute` 的别名。
- `python3 main.py run --reset`：生成样本、分析、计划、执行、报告和对账的完整流程。
- `python3 main.py replay`：连续两次生成固定种子数据集并校验 canonical JSON 完全一致。
- `python3 main.py selftest`：运行内置 unittest 端到端自检。
- `python3 verify.py`：独立读取 `data/` 产物重算并输出 `data/output/acceptance_verification.json`。

所有命令支持 `--data-dir data`；需要多组种子隔离运行时可使用 `python3 main.py --data-dir data-seed-1 run --reset --seed 1`。

## 核心口径

### 热度衰减

对每条事件计算：

```text
age_units = (stats_cutoff_ms - event_timestamp_ms) / decay_window_ms
weight = decay_base ** (-age_units)
heat_score(resource) = sum(weight over events)
```

固定整数衰减系数 `decay_base=2`，衰减窗口 `decay_window_ms=86400000`（1 天）。截止时刻之后的再访问事件会得到大于 1 的近期权重，用于识别冷归档资源召回。排序规则为 `heat_score_raw DESC, resource_id ASC`；JSON 同时保留六位小数展示值和未舍入原始值。

### 分层与迁移策略

- 层级：`edge`（边缘缓存）、`regional`（区域存储）、`archive`（冷归档）。
- 容量上限与每批带宽预算写入 `data/input/config.json`。
- 固定整数热度阈值 `heat_threshold=18`：低于阈值且位于 `edge/regional` 的资源进入迁出候选，方向为 `edge -> regional`、`regional -> archive`。
- 区域层高热资源按热度降序编排 `regional -> edge`。
- 冷归档中最近访问晚于截止时刻且存在截止后再次访问的资源生成召回记录：热度不低于阈值则 `archive -> edge`，否则 `archive -> regional`；记录按热度降序赋优先级。
- 批次按稳定顺序贪心装箱：加入下一资源后若超过带宽预算或目标层容量，则先闭合当前批次；每批 `total_bytes <= batch_bandwidth_bytes`。

### 执行与恢复

- 每个批次先做整批校验：带宽合计、资源唯一性、批次方向一致、资源当前层级等于源层级、迁移后目标层不越限。
- 任一校验失败抛出稳定业务码并拒绝整批，不修改归属快照：
  - `E_BATCH_BANDWIDTH_EXCEEDED`：批次超过带宽预算。
  - `E_BATCH_CAPACITY_EXCEEDED`：迁移导致容量越限或源层级异常。
  - `E_BATCH_STATE_CONFLICT`：资源层级 / 大小快照与计划冲突。
  - `E_BATCH_DIRECTION_CONFLICT`：批次内方向或路径不一致。
  - `E_PLAN_MISMATCH`：恢复状态与计划指纹不一致。
  - `E_STATE_RECONCILE`：状态账本与资源归属快照不一致。
- 每批成功后原子替换 `data/state/migration_state.json`，并更新 `resource_layer_snapshot.json`、`capacity_ledger.json` 和 `batch_execution.jsonl`。
- 恢复时先对账状态，再跳过 `completed` 批次并执行剩余批次；每个资源在快照中只有一个 `layer`。

### 命中率统计

每条请求按资源在统计时点的唯一归属层级计入该层级直接命中。报告同时给出：

- 迁移前后各层级资源数量、占用字节、利用率、直接命中次数和请求占比；
- 各层级命中次数与命中率差值；
- 边缘缓存直接命中 / 未命中回源次数及差值；
- 分终端区域的边缘命中变化。

报告数值由执行后的状态快照重新计算，`data/output/reconciliation.json` 校验计划、快照、账本、容量和报告一致性。

## 目录与产物

```text
main.py                     # 命令行入口
verify.py                   # 独立验收器
selftest.py                 # 标准库 unittest 自检
run_demo.sh                 # 一键演示与验收
route_migration/            # 标准库实现包
data/input/                 # 确定性配置、资源清单、事件流和生成清单
data/state/                 # 迁移状态、批次日志、归属与容量快照
data/output/                # 热度、候选、召回、计划、报告、对账、验收结果
```

关键产物：

- `data/output/heat_ranking.csv` / `heat_ranking.json`：完整热度排序。
- `data/output/eviction_candidates.csv` / `.json`：低热度迁出候选和迁出后余量。
- `data/output/recall_records.csv` / `.json`：冷归档再访问召回记录与优先级。
- `data/output/batch_plan.csv` / `batch_plan.json`：有序批次计划。
- `data/output/batch_items.csv`：逐资源批次明细。
- `data/output/migration_report.md` / `.json`：容量与命中率对比报告。
- `data/output/reconciliation.json`：快照 / 计划 / 容量对账。
- `data/output/acceptance_verification.json`：`verify.py` 的 56 项检查结果。
- `data/state/migration_state.json`：可恢复的批次进度和资源层级快照。

## 固定种子样本特征

默认种子生成 `35` 个资源、`1363` 条事件，并确定性注入：

- `edge` 初始占用 `160,413,173` 字节，超过 `128 MiB` 上限；9 个冷门导览音频按低热度迁出。
- 4 个高热路线视频位于 `regional`，迁移到 `edge`。
- `R-ARC-RECALL-01` 为高热度召回样本，迁回 `edge`。
- `R-ARC-RECALL-02` 为较低热度召回样本，迁回 `regional`。

当前默认复算结果：12 个批次、27 个迁移操作、总传输 `381,458,854` 字节；迁移后层级数量为 `edge=5、regional=10、archive=20`；边缘直接命中 `273 -> 778`，增加 `505` 次，边缘命中率提升 `0.370507`。

## 验证结果

- `python3 selftest.py`：6 个测试用例全部通过，包含解析衰减参考值、种子重放、带宽约束、整批拒绝码、中断续做等价性和 CLI 恢复。
- `python3 verify.py`：56 项独立验收检查全部通过。
- `python3 main.py replay`：同一固定种子两次生成的数据集 canonical fingerprint 一致。

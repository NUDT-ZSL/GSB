# 物流分拨中心运营分析

本目录实现了从确定性样本、中心编码归一、连接顺序估计、NumPy 分块聚合、批次增量合并，到全量直算逐组核对的完整流程。原始仓库仅含题面，因此同时提供了可复现的两版本样本生成器。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 generate_data.py --output data
python3 run_analysis.py --reset
```

只重算某个版本或验证断点续算：

```bash
python3 run_analysis.py --versions v2
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 确定性样本

`generate_data.py` 使用固定种子 `20261130` 生成以下内容：

- `data/v1/`：初始批次，含分拨中心、线路、分拨记录和运单路径。
- `data/v2/`：在 `v1` 基础上追加新批次后的累计快照。
- `data/query_spec.json`：筛选条件、滞留阈值、评分权重、连接与分块参数。
- 每个版本目录下的 `batch_manifest.json`：批次号、基础版本、逻辑时间窗、线路范围。

`v2` 声明 `base_version=v1`、逻辑时间窗为 `2026-11-22`，线路范围为：

```text
R-HZ01-*  R-HZ02-*  R-GZ01-*
```

样本同时包含中心编码别名、未知/空编码、重复投递、重复路径、重复值冲突、派发与路径时刻错位、缺失路径节点和孤立路径节点。

## 处理规则

### 1. 中心编码归一

归一规则固定为：

```text
NFKC -> 去首尾空白 -> 转大写 -> 删除全部非 [0-9A-Z] 字符
```

例如 `hz-01`、`HZ_01`、` HZ 01 ` 和全角字符均归一为 `HZ01`。归一只接受能唯一映射到中心维表的编码；空编码、未知编码和歧义编码进入无法归一清单。

### 2. 去重与冲突

- 分拨记录和路径明细都按 `waybill_no + node_seq` 去重，时间字段不参与去重键。
- 重复组按确定性顺序保留一行：分拨记录取最早 `dispatch_time`、再取 `dispatch_id`；路径取最早 `arrival_time`、再取 `departure_time` 和来源系统。
- 值完全相同的重复标记为 `exact_duplicate`；值不一致标记为 `duplicate_conflict`。
- 派发时间与路径离开时间相差超过 `timestamp_alignment_tolerance_minutes`（样本为 180 分钟）标记为 `timestamp_misalignment`。该行仍只计一次，滞留时长始终使用路径的 `departure_time - arrival_time`，避免错位时刻污染滞留率。
- 找不到路径节点的分拨记录标记为 `missing_path_node`，不进入联接聚合，并在异常清单中保留原因。

### 3. 统计摘要与连接顺序

程序为每张表生成行数、空值数、去重值数、数值分布、时间范围和分类 Top 值，并计算应用单表筛选后的选择率。候选方案枚举四张表的左深连接树，每个结点输出：

- 已连接表集合和新增表；
- 连接谓词；
- 估算选择率、估算中间基数和公式依据；
- scan、hash build、probe、emit、spill 的逐项代价。

合法候选按总代价升序选择，平局依次比较估算最终行数和表顺序。每个淘汰候选都记录相对选定方案的总代价差额与原因。

### 4. 分块聚合

按选定连接顺序执行哈希联接后，使用 NumPy 按 `aggregation_chunk_size` 分块，通过结构化分组键、`np.unique` 和加权 `np.bincount` 聚合。每个分组保留以下可合并中间状态：

```text
count
sum_actual_mileage
sum_planned_mileage
retained_count
sum_retention_minutes
```

输出指标定义：

```text
分拨单量       = count
平均实际里程   = sum_actual_mileage / count
平均里程偏差   = (sum_actual_mileage - sum_planned_mileage) / count
滞留率         = retained_count / count
retained       = departure_time - arrival_time > retention_threshold_minutes
```

### 5. 增量重算

当批次 `mode=append` 且 `base_version` 等于快照版本时：

1. 用批次的逻辑时间窗和线路 `glob` 范围筛选当前批次的记录。
2. 由命中的分拨/路径记录推导区域和中心分组。
3. 只对受影响分组从当前版本全量源数据重新联接聚合。
4. 未受影响分组直接沿用上一快照的中间状态。
5. 输出修正前后指标、增量和受影响原因。

初始批次、基础版本不匹配、查询规格变化或输入指纹变化时整体全量重算并替换快照。快照始终采用临时文件加 `os.replace` 的原子整体替换。

### 6. 延误综合得分

延误运单定义为派发/路径状态命中 `DELAYED` 或 `RETAINED`，或存在滞留时长超阈值的节点。按运单汇总：

```text
里程得分 = round(|实际里程合计 - 计划里程合计| * 2)
滞留得分 = round(滞留分钟合计 * 1)
综合得分 = 里程得分 + 滞留得分
```

最终排序为：

```text
综合得分降序 -> 运单号升序 -> 首次派发时间升序 -> 最小节点键升序
```

排序键不包含输入行序，因此跨批次追加不会改变既有并列项的先后顺序。

### 7. 全量基准核对

`dispatch_analytics/baseline.py` 使用独立的 Python 直算路径：

```text
原始 CSV -> 独立归一扫表 -> 独立去重 -> 逐行直接联接 -> Python 分组累加
```

该基准不读取增量分组状态。程序逐组比较分拨单量、平均实际里程、平均里程偏差和滞留率；差异明细为空时 `consistency_report.json` 标记 `consistent=true`。

## 输出

每个版本目录 `reports/v1/`、`reports/v2/` 包含：

| 文件 | 内容 |
| --- | --- |
| `center_normalization_map.csv` | 原始编码、归一码、规范码、中心/区域和观测次数 |
| `normalized_records.csv` | 实际发生归一化的逐记录清单 |
| `unnormalizable_records.csv` | 空、未知或歧义编码清单 |
| `missing_path_nodes.csv` | 无法匹配路径节点的分拨记录 |
| `conflict_records.csv` | 重复、重复值冲突和时刻错位清单 |
| `exception_register.csv` | 归一、节点、冲突异常的统一登记 |
| `table_column_stats.json` | 各表列摘要、单表选择率和连接键 NDV |
| `join_decision.json` | 所有候选树、逐结点基数依据、代价分解和淘汰理由 |
| `join_candidates.csv` | 候选树逐结点扁平化对账表 |
| `join_reconciliation.csv` | 选定顺序的估算基数与实际中间行数偏差 |
| `dispatch_group_metrics.csv` | 最终区域/中心分组指标 |
| `aggregate_state.json` | 可增量合并的分组中间状态 |
| `affected_groups.csv` | 本批次受影响分组及时间/线路命中行数 |
| `incremental_comparison.csv` | 受影响分组修正前后对比 |
| `delayed_waybill_scores.csv` | 延误运单整数得分、得分依据和稳定排序 |
| `full_baseline_metrics.csv` | 独立全量直算基准 |
| `group_consistency_checks.csv` | 逐组四项指标及差异 |
| `consistency_report.json` | 一致性总报告，差异列表为空表示通过 |
| `difference_details.csv` | 差异定位明细；通过时仅含表头 |

`reports/latest_summary.json` 汇总各版本结果，并给出映射、连接顺序、基数对账、受影响组和中间状态的持久化验收布尔值。

快照及关键对账文件：

| 文件 | 内容 |
| --- | --- |
| `artifacts/snapshot.json` | 当前版本、映射、选定顺序、基数对账、受影响组、聚合状态和已处理批次 |
| `artifacts/center_normalization_map.csv` | 最新版本归一映射 |
| `artifacts/join_decision.json` | 最新选定连接顺序与候选代价 |
| `artifacts/join_reconciliation.csv` | 最新估算/实际中间行数对账 |
| `artifacts/affected_groups.csv` | 最新受影响分组 |
| `artifacts/aggregate_state.json` | 最新可续算聚合状态 |

## 当前验收结果

在确定性样本上的结果：

- `v1`：10 个分组，10 个受影响组，四项指标逐组差异 0。
- `v2`：使用 `v1` 快照增量追加，仅重算 `HZ01`、`HZ02`、`GZ01` 三组，其余 7 组中间状态完全不变，10 个分组对独立全量直算的差异为 0。
- 四结点选定顺序的估算与实际中间行数均在对账容差内。
- 重复投递、重复路径、冲突值、时刻错位和缺失节点均有独立清单。

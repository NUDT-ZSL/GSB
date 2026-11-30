# 供水管网页访问迹调优报告

本报告由 `water_trace` 确定性模拟器生成。所有数值均来自规范化访问迹、初始缓冲池、容量配置、策略规则和显式预取事件，可用随附操作日志复算。

## 输入与账目

- 原始记录数：517
- 合并后事件数：511
- 合并重复日志行：6
- 规范化 demand 事件：351
- 规范化 prefetch 事件：160
- 告警热点集合：14 页
- 缓冲池容量：80 页
- 映射账目：`/home/liang/feedback/uid42a8691e-default-652/reports/artifacts/mapping_ledger.json`
- 规范化访问迹：`/home/liang/feedback/uid42a8691e-default-652/reports/artifacts/canonical_schedule.jsonl`

## 策略对比（未分区）

| 策略 | 预取 | 命中率 | 命中/未命中 | 物理读 | 逐出 | 告警热点逐出 | 严格污染率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| clock | off | 41.88% | 147/204 | 204 | 129 | 14 | 100.00% |
| clock | on | 86.32% | 303/48 | 208 | 133 | 14 | 100.00% |
| lru_k | off | 49.29% | 173/178 | 178 | 103 | 0 | 0.00% |
| lru_k | on | 67.52% | 237/114 | 274 | 199 | 0 | 0.00% |

## 污染诊断

### clock / prefetch_off

- 扫描访问序号边界：58–441；demand 边界：58–439
- 热点污染区间：207–441；首次热点逐出序号：207
- 扫描期间逐出 115 页，其中 14/14 个告警热点页被逐出，污染率 100.00%。
- 被逐热点页：1000(alarm-index-00)@207, 1001(alarm-index-01)@210, 1002(alarm-index-02)@379, 1003(alarm-index-03)@382, 1100(alarm-hot-data-00)@211, 1101(alarm-hot-data-01)@214, 1102(alarm-hot-data-02)@219, 1103(alarm-hot-data-03)@220, 1104(alarm-hot-data-04)@221, 1105(alarm-hot-data-05)@222, 1106(alarm-hot-data-06)@223, 1107(alarm-hot-data-07)@224, 1108(alarm-hot-data-08)@225, 1109(alarm-hot-data-09)@226

### clock / prefetch_on

- 扫描访问序号边界：58–441；demand 边界：58–439
- 热点污染区间：205–441；首次热点逐出序号：205
- 扫描期间逐出 119 页，其中 14/14 个告警热点页被逐出，污染率 100.00%。
- 被逐热点页：1000(alarm-index-00)@205, 1001(alarm-index-01)@208, 1002(alarm-index-02)@215, 1003(alarm-index-03)@216, 1100(alarm-hot-data-00)@209, 1101(alarm-hot-data-01)@212, 1102(alarm-hot-data-02)@217, 1103(alarm-hot-data-03)@218, 1104(alarm-hot-data-04)@219, 1105(alarm-hot-data-05)@220, 1106(alarm-hot-data-06)@221, 1107(alarm-hot-data-07)@222, 1108(alarm-hot-data-08)@223, 1109(alarm-hot-data-09)@224

### lru_k / prefetch_off

- 扫描访问序号边界：58–441；demand 边界：58–439
- 热点污染区间：未发生（扫描期间没有告警热点页被逐出）
- 扫描期间逐出 103 页，其中 0/14 个告警热点页被逐出，污染率 0.00%。

### lru_k / prefetch_on

- 扫描访问序号边界：58–441；demand 边界：58–439
- 热点污染区间：未发生（扫描期间没有告警热点页被逐出）
- 扫描期间逐出 199 页，其中 0/14 个告警热点页被逐出，污染率 0.00%。

## 分区建议与验证

- 规则：Hot partitions reserve all alarm-hot pages plus up to 2 headroom pages. Cold partitions reserve min(8, observed distinct pages). The remaining capacity is assigned among cold partitions in proportion to demand access count using largest remainder, with lexical tie-breaks.
- 表页容量合计：65；索引页容量合计：15

| 分区 | 热点页 | 观测页 | demand 访问 | 基础容量 | 剩余份额 | 分配容量 |
|---|---:|---:|---:|---:|---:|---:|
| alarm_water_quality / index | 4 | 4 | 52 | 5 | 0 | 5 |
| alarm_water_quality / table | 10 | 10 | 130 | 12 | 0 | 12 |
| history_water_quality / index | 0 | 8 | 8 | 8 | 2 | 10 |
| history_water_quality / table | 0 | 162 | 160 | 8 | 44 | 52 |
| pipeline_metadata / table | 0 | 1 | 1 | 1 | 0 | 1 |

| 策略 | 预取 | 扫描期热点探针命中率（未分区→分区） | 避免未命中 | 告警尾 p95 ms（未分区→分区） | 改善 |
|---|---|---:|---:|---:|---:|
| clock | on | 75.00% → 100.00% | 14 | 18.90 → 0.56 | 18.34 ms (97.04%) |
| lru_k | off | 100.00% → 100.00% | 0 | 0.56 → 0.56 | 0.00 ms (0.00%) |

## 预取收益与风险

| 策略 | 关闭预取 demand 未命中/物理读 | 开启预取 demand 未命中/物理读 | 避免未命中 | 未用预取页 | 峰值占用 | 判定 |
|---|---:|---:|---:|---:|---:|---|
| clock | 178/178 | 20/180 | 158 | 2 | 2 页 (2.50%) | enable table-only prefetch |
| lru_k | 178/178 | 126/286 | 52 | 2 | 1 页 (1.25%) | do not enable prefetch |

## 敏感性核验

| 策略 | 原始迹命中率 | 合并后命中率 | 是否一致 | 重复项 |
|---|---:|---:|---|---:|
| clock | 42.86% | 41.88% | 否 | 6 |
| lru_k | 50.14% | 49.29% | 否 | 6 |

| 策略 | 严格热点污染率 | 计入预取误差后的保守污染率 | 聚合“是否污染”布尔变化 | 调优结论翻转 |
|---|---:|---:|---|---|
| clock | 100.00% | 100.00% | 否 | 否 |
| lru_k | 0.00% | 12.50% | 是 | 否 |

说明：调优结论按“告警热点是否被扫描污染”判定。若热点未被逐出，未使用预取页会改变更宽泛的“是否存在污染页”布尔值，但不会把热点污染结论翻转。

## 调优结论

- 推荐策略：`clock`；预取：开启。
- 池分区：`alarm_water_quality|index`=5, `alarm_water_quality|table`=12, `history_water_quality|index`=10, `history_water_quality|table`=52, `pipeline_metadata|table`=1。
- 告警扫描期热点探针命中率：75.00% → 100.00%。
- 告警尾延迟 p95：18.90 ms → 0.56 ms，改善 18.34 ms。
- 推荐运行总体 demand 命中率 94.30%，物理读 180 次，其中 demand 未命中 20 次。
- 预取判定依据：enable table-only prefetch

## 推荐运行的分区账目

| 分区 | demand 命中/访问 | 命中率 | demand 未命中 | 预取填充 | 物理读 |
|---|---:|---:|---:|---:|---:|
| `alarm_water_quality|index` | 50/52 | 96.15% | 2 | 0 | 2 |
| `alarm_water_quality|table` | 122/130 | 93.85% | 8 | 0 | 8 |
| `history_water_quality|index` | 1/8 | 12.50% | 7 | 0 | 7 |
| `history_water_quality|table` | 158/160 | 98.75% | 2 | 160 | 162 |
| `pipeline_metadata|table` | 0/1 | 0.00% | 1 | 0 | 1 |

| 页类型 | demand 命中/访问 | 命中率 | demand 未命中 | 预取填充 | 物理读 |
|---|---:|---:|---:|---:|---:|
| index | 51/60 | 85.00% | 9 | 0 | 9 |
| table | 280/291 | 96.22% | 11 | 160 | 171 |

## 复算口径

- 命中率 = demand_hits / demand_accesses；重复日志行不进入规范化访问迹，也不计入命中率分母。
- 物理读 = demand_misses + prefetch_fills；预取命中不产生物理读。
- 告警查询延迟 = hits×0.04 ms + table_misses×0.85 ms + index_misses×2.6 ms；尾延迟取告警尾查询的 nearest-rank p95。
- 污染率 = 扫描期间被逐出的不同告警热点页数 / 告警热点集合大小。
- 分区计划容量之和严格等于缓冲池容量。

## 复算与核验入口

```bash
python3 main.py
python3 verify_report.py --report reports/tuning_report.json
python3 -m unittest discover -s tests -v
```

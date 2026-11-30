# 供水管网页访问迹缓冲池调优

本项目在本地复现供水管网/水质监控历史库的页访问迹，比较 Clock 与 LRU-K
缓冲池替换策略，诊断跨年历史扫描造成的告警热点污染，并给出按表与索引分区的
容量、顺序预取参数、命中率/物理读账目和尾延迟改善结论。

实现仅使用 Python 标准库，适用于 WSL Ubuntu 或普通 Linux 上的 Python 3.10+。
样本访问迹由脚本确定性生成，报告中的每个数字都可由输入和参数重新计算。

## 快速开始

```bash
# 1. 可选：重新生成确定性样本数据
python3 tools/generate_trace.py

# 2. 运行 Clock/LRU-K、未分区/分区、预取开/关并生成报告
python3 main.py

# 3. 用独立复算器逐事件核对逐出序列、命中率和污染区间
python3 verify_report.py --report reports/tuning_report.json

# 4. 运行单元与端到端测试
python3 -m unittest discover -s tests -v
```

默认输出：

- `reports/tuning_report.json`：结构化报告，含所有策略、账目、敏感性检查和公式。
- `reports/tuning_report.md`：可直接阅读的中文调优报告。
- `reports/verification_report.json`：独立复算器的检查结果。
- `reports/artifacts/`：映射账目、规范化访问迹、逐事件操作日志、逐出 CSV、
  缓存快照和分区计划。

## 输入文件

`data/access_trace.jsonl`

每行是一条原始访问记录，主要字段如下：

| 字段 | 含义 |
|---|---|
| `record_id` | 原始日志行唯一编号 |
| `access_seq` | 逻辑访问序号；同一事件的重复日志行共享该序号 |
| `timestamp_ms` | 访问时刻，毫秒 |
| `page_no` | 逻辑页号 |
| `page_type` | `table` 或 `index` |
| `table` | 所属表 |
| `workload` | `alarm` 或 `history_scan` |
| `phase` | `warmup`、`history_scan`、`alarm_tail` |
| `query_id` | 查询编号，用于尾延迟聚合 |
| `event_kind` | `demand` 真实访问或 `prefetch` 预取带入 |
| `event_key` | 去重键；同一真实事件的重复日志行共享 |
| `duplicate_of` | 重复日志行指向被保留记录 |
| `prefetch_batch` | 预取批次 |
| `origin_page_no` | 触发预取的顺序扫描页 |

`data/page_map.json` 给出逻辑页到表、页类型、告警热点标记和别名的映射。

`data/pool_config.json` 给出缓冲池容量、初始驻留页、Clock 手起始位置、
LRU-K 的 K、延迟模型与预取判定阈值。

`data/workloads.json` 描述历史扫描、告警查询、阶段顺序和顺序预取策略。

## 目录

```text
main.py                      报告生成入口
verify_report.py             独立参考模拟器与报告核验入口
water_trace/
  trace_io.py                访问迹、页映射与工作负载解析
  cache.py                   Clock 与 LRU-K 实现
  simulator.py               未分区/分区逐事件模拟与账目
  analysis.py                污染、分区、预取和敏感性分析
  reporting.py               JSON/Markdown 与审计文件输出
tools/generate_trace.py      确定性样本生成器
tests/test_water_trace.py    策略、解析、端到端与复算测试
data/                        样本输入
reports/                     生成的报告与审计产物
```

## 模型口径

### 重复记录合并

同一 `event_key` 只保留最早出现的一条记录；不同 `access_seq` 的同一页真实
重复访问不会被合并。映射账目同时保留 `raw_records` 与 `canonical_records`，
并列出每个重复组、保留项和被丢弃项。

### 预取账目

规范化迹中的每条 `prefetch` 记录，如果其后存在同一逻辑页的 `demand` 记录，
标记为 `useful`；否则标记为 `unused`。模拟器可逐页统计未用预取页的峰值驻留
数量和在缓冲池中的占比。

### Clock

- 初始页占据起始槽位，引用位初始为 0，手从配置位置开始。
- 命中时引用位置 1。
- 装满后手扫描；引用位为 1 的清零并继续，遇到 0 的槽位作为牺牲页。
- 新页填入后引用位置 1，手移到下一槽位。
- 所有未命中与预取填充均按同一确定性规则插入。

### LRU-K

- 默认 `K=2`，由 `pool_config.json` 控制。
- 每次真实命中追加访问历史，只保留最近 K 次。
- 牺牲页优先选择引用次数少于 K 的页，再按引用次数、最后访问时间、页号排序；
  达到 K 次的页按第 K 次最近访问时间、最后访问时间、页号排序。
- 预取探测命中不更新引用历史，预取填充以当前序号建立一条历史。

### 同一初始状态

Clock 与 LRU-K 对每次运行都使用相同的规范化迹和相同的 `initial_pages`。策略只
改变自身的牺牲规则，不读取热点标记或表名来偏置逐出选择。分区运行使用同一初
始页集合，只是按页所属的表/页类型分配到独立分区。

### 分区

分区键为 `表|页类型`。容量推导规则：

1. 含告警热点的分区预留全部热点页，并增加最多 2 页确定性余量。
2. 冷分区预留 `min(8, 观测不同页数)`。
3. 剩余容量按 demand 访问次数在冷分区之间用最大余数法分配，平局按分区键排序。
4. 所有分区容量之和严格等于总缓冲池容量。

### 污染与尾延迟

- 扫描边界取所有 `workload=history_scan` 事件的最小/最大访问序号。
- 污染区间从扫描期间第一次逐出告警热点页开始，到最后一条扫描事件结束。
- 污染率 = 扫描期间被逐出的不同告警热点页数 / 告警热点集合大小。
- 查询延迟 = `hits × 0.04ms + table_misses × 0.85ms + index_misses × 2.6ms`。
- 尾延迟取告警尾查询的 nearest-rank p95，与模拟记录的真实命中/未命中直接对应。

### 预取判定

推荐仅在表页历史扫描上开启顺序预取。样本策略为“连续 2 页 demand 后预取后续
2 页”。判定同时要求：

- 分区内 demand 未命中至少下降 20%；
- 未用预取的峰值占用不超过缓冲池的 10%；
- 物理读增加不超过 10%。

收益是 demand 未命中与等待降低；风险是多读、尾部 overshoot 和分区内占用。
阈值在 `pool_config.json` 中可配置。

## 当前样本结果

默认样本包含 517 条原始日志行，合并为 511 个事件，其中 351 个 demand、
160 个 prefetch。告警热点集合为 14 页，缓冲池容量为 80 页。

- Clock 未分区：扫描期间 14/14 告警热点页被逐出，严格污染率 100%。
- 分区计划：告警表 12、告警索引 5、历史表 52、历史索引 10、元数据表 1。
- Clock 分区+预取：扫描期热点探针命中率 75%→100%，告警尾 p95
  18.90ms→0.56ms，改善 18.34ms（97.04%）。
- 推荐运行总体 demand 命中率 94.30%，物理读 180 次，其中 demand 未命中 20 次。
- 未用预取页为 2160、2161，峰值占用 2 页（2.50%）；Clock 的预取判定为开启。
- LRU-K 在未分区样本中未逐出热点页；开启预取会增加物理读，因此其预取判定为关闭。
- 原始迹直接回放与规范化迹的命中率不一致，原因是重复日志行会被朴素回放器当成
  额外命中；规范化迹是调优账目的唯一口径。

具体逐页清单、访问序号边界、表/索引汇总、敏感性核验和每个策略的账目见
`reports/tuning_report.md` 与 `reports/tuning_report.json`。

## 复算与审计

`main.py` 为每次规范化运行输出：

- `operations.jsonl`：逐事件记录 outcome、牺牲页、物理读、延迟贡献和未用预取驻留数；
- `evictions.csv`：逐出序号、插入页、被逐页、表/页类型和热点标记；
- `cache_snapshot.json`：运行结束时的缓存结构；
- `mapping_ledger.json`：原始/规范化映射、重复组、预取使用审计；
- `canonical_schedule.jsonl`：模拟实际使用的规范化事件序列。

`verify_report.py` 不调用项目中的缓存实现，而是用独立参考实现重新执行每条迹，
逐操作核对命中、未命中和逐出页，并重新计算命中率、物理读、污染集合、探针命中
率和告警尾 p95。当前样本的核验结果为 102 项检查全部通过。

## 常用参数

```bash
python3 main.py \
  --trace data/access_trace.jsonl \
  --page-map data/page_map.json \
  --config data/pool_config.json \
  --workloads data/workloads.json \
  --output reports/tuning_report.json \
  --markdown reports/tuning_report.md \
  --artifact-dir reports/artifacts
```

修改 `pool_config.json` 中的容量、初始页、`lru_k`、延迟模型或预取阈值后重新运行
`main.py` 即可得到新的可复算报告；新的核验同样使用 `verify_report.py`。


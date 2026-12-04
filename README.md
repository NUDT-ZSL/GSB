海藻养殖场在近岸布设浮标，浮标经卫星链路间歇回传投喂期读数，到达顺序与事件时间常常错位。养殖季中站点会扩容，容量区间按生效时刻分段，同一站点先后出现下限、上限不同的容量段，区间在生效时刻处首尾相接甚至短时重叠。养殖数据分析员要按站点与事件时间判定每次上报归属哪一个容量段，再按容量段与事件时间窗口统计读数，并需要区分迟到记录与真实离线。终端补传会让上报乱序到达，分析员现有工具按到达顺序累计，导致扩容前后的读数被归错容量段，窗口统计漏计迟到记录。本地需要一套可反复运行的连接与聚合内核，把容量区间、上报事件和潮汐水位阈值配置作为输入，输出容量归属、窗口聚合、迟到与异常记录清单，使归档统计可以逐段复核。

任务环境与准备：
准备 Linux（WSL Ubuntu） 的 Python 3 运行环境，仅使用标准库即可运行，不安装第三方包。
从新工作区创建工程，在仓库内提供可执行的入口脚本，接收输入目录与批次标识后生成本地确定性样本并执行连接与聚合。
本地持久化使用 Python 标准库 sqlite3 与仓库内 SQLite 数据库文件，无需外部数据库服务。
准备一个本地运行脚本，按固定种子生成输入并复跑两次，用于比对输入与结果文件是否逐字节一致。

业务要求：
1. 把站点容量区间表编译成按站点组织的区间索引，区间携带生效时刻、容量下限与上限；对每次浮标上报以站点号定位候选区间集合，再按事件时间做重叠匹配，输出该上报归属的容量段编号与容量下限上限，某次上报同时落入多个重叠区间时按区间生效时刻较晚者归属并在结果中标注重叠，无任何区间覆盖时列入未匹配上报清单并附站点与事件时间。
2. 按容量段与事件时间开窗聚合上报读数，窗口边界由配置的窗口宽度与步长决定，每次窗口输出有效读数条数、读数均值与极差；水位阈值以内的读数计入有效，窗口在配置允许迟到水位之前不得提前产出，水位内触发产出时须同时给出该窗口的迟到补入条数，补入后已产出窗口的计数与均值须整体重算而不是累加修正。
3. 对事件时间早于当前水位的乱序上报，若其领先当前水位的跨度仍在配置水位内，则将其补入所属容量段窗口并触发该窗口重算；超出水位跨度的上报不得进入均值，须计入迟到丢弃清单并记录站点、容量段、迟到跨度与所属窗口编号，同时输出按站点的迟到条数与迟到跨度分布，使分析员能把迟到与真实离线区分开。
4. 以站点与容量段为键，扫描该键上报事件时间序列中超过配置缺口阈值的连续空档，输出缺口起止时刻、缺口时长与该区间内按上报频率估算的缺失条数；补入迟到上报后覆盖掉部分空档的，须在缺口清单中标注该缺口被迟到记录缩短后的剩余区间，同一站点相邻容量段的边界空档单独成项且注明跨段。
5. 对每次上报计算读数相对站点历史基线的水位偏差，偏差超过潮汐水位阈值配置的读数标记为异常，不参与均值与极差，异常条数与站点异常率按容量段与站点两级输出；当某站点在某窗口内异常占比超过配置比例时，该窗口须整体标注为不可信并保留其原始计数供复核，不得静默丢弃整窗。
6. 按容量段汇总本批连接与聚合结果形成对账账目，逐段列出匹配上报数、迟到补入数、异常剔除数、缺口条数与窗口数，并合计未匹配上报与迟到丢弃条数；账目须能说明每个容量段的匹配上报数与对应窗口有效读数条数之间的差额来自迟到剔除还是异常剔除，差额无法归因的须作为对账不平项单独输出。
7. 按固定种子生成浮标上报事件与容量区间输入：上报含站点号、事件时间、到达时间与读数，事件时间乱序且含超过水位与落在水位内的迟到记录，容量区间随生效时刻变更且至少一处短时重叠，同时产出窗口宽度、步长、水位跨度、缺口阈值与异常比例配置；同一随机种子与同一配置须得到逐字节相同的输入文件与结果文件，供分析员复跑核对。
8. 把每批次的容量段对账账目、迟到丢弃清单、未匹配上报清单与缺口清单写入本机持久化存储，按批次标识区分且批次追加不覆盖历史；读取历史批次时须能按站点与容量段对比迟到补入数与缺口条数，若同一批次重复落库须识别为已存在并拒绝重复累积账目，并输出被拒绝的批次标识。

验收：
以区间真值逐条核对容量归属与重叠裁决，用解析复算核对迟到补入前后的窗口计数与均值、缺口区间和逐段对账差额归因。

## 工程实现与运行

本仓库已实现仅依赖 Python 3 标准库的连接与聚合内核，包代码位于 `aquafarm/`，入口为 `run_pipeline.py`。

**快速开始**

```bash
# 生成固定种子样本、运行流水线、独立验收、演示重复批次拒绝和历史对比
./run.sh

# 固定种子生成两次并比较输入/结果文件的逐字节一致性
./reproduce.sh

# 语法检查、单元测试、双跑复现和验收
bash scripts/verify_all.sh
```

也可以显式调用入口：

```bash
python3 scripts/generate_sample.py --output-dir data/input/demo --seed 20261205
python3 run_pipeline.py run \
  --input-dir data/input/demo \
  --batch-id BATCH-DEMO \
  --output-dir data/output/BATCH-DEMO \
  --db-path data/aquafarm.sqlite3
python3 scripts/acceptance_check.py \
  --input-dir data/input/demo \
  --output-dir data/output/BATCH-DEMO \
  --db-path data/aquafarm.sqlite3
python3 run_pipeline.py history --db-path data/aquafarm.sqlite3 --site S01
```

**输入文件**

- `capacity_intervals.csv`：`segment_id,site_id,effective_start,effective_end,capacity_min,capacity_max`；时间区间按 `[start,end)` 解释，空 `effective_end` 表示开放区间。
- `reports.csv`：`report_id,site_id,event_time,arrival_time,reading,...`。
- `pipeline_config.json`：窗口原点、宽度、步长、迟到水位跨度、缺口阈值、异常比例和种子。
- `tide_thresholds.json`：潮汐偏差阈值与各站点历史基线。

**主要结果**

- `capacity_index.json`：按站点编译的容量区间索引。
- `capacity_assignments.csv`：每条上报的归属段、容量上下限、重叠裁决、异常、迟到和主窗口编号。
- `windows.csv` 与 `window_revisions.csv`：最终窗口统计，以及 `pre_late_on_time_only` / `post_late_recomputed` 两版整体重算快照。
- `late_discards.csv`、`late_site_summary.csv`、`late_span_distribution.csv`：超水位迟到丢弃与站点跨度分布。
- `unmatched_reports.csv`：无容量区间覆盖的上报。
- `gaps.csv`：段内空档、迟到缩短后的剩余区间和跨相邻容量段边界空档。
- `anomaly_summary.csv`：容量段与站点两级异常条数、异常率。
- `reconciliation_account.csv`、`reconciliation_exceptions.csv`：逐段对账账目与不平项。
- `segment_history.csv` 与 SQLite `segment_accounts`：跨批次按站点/容量段比较迟到补入数和缺口条数。

**关键裁决规则**

- 重叠区间选择 `effective_start` 最晚者；同一生效时刻再按 `segment_id` 确定性裁决，并标记 `overlap_flag=true`。
- 按站点以 `(arrival_time,report_id)` 重放，维护该站点已见最大事件时间作为水位；迟到跨度为水位减事件时间，小于等于 `late_water_span_seconds` 则补入并从原始记录整体重算窗口，否则进入迟到丢弃清单。
- 异常读数不进入均值和极差；窗口异常占比严格超过 `anomaly_ratio_threshold` 时标记 `is_untrusted=true`，但保留 `matched_report_count`、`raw_report_count` 和异常计数。
- SQLite 以 `batch_id` 为主键；重复批次只写入 `rejected_batch_attempts` 并在输出 `rejected_batch_ids` 中返回，不追加或累积账目。

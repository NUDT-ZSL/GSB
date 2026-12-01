# 公共档案馆三区检索故障切换核对演示

本项目仅使用 Python 3 标准库，读取本地故障事件、三区容量档案、QPS 采样和决策策略，复算整体切换、只读降级、东区限流溢出与组合降级方案，并生成唯一推荐、分步切换核对表和 SQLite 回溯记录。

## 快速运行

```bash
python3 run_demo.py --scenario data/scenarios/morning_peak.json
```

非交互输出完整报告：

```bash
python3 run_demo.py \
  --scenario data/scenarios/morning_peak.json \
  --non-interactive \
  --db /tmp/archive_failover.db
```

调整安全水位并采纳推荐：

```bash
printf '2\n0.75\n1\n5\n' | python3 run_demo.py \
  --scenario data/scenarios/morning_peak.json \
  --db /tmp/archive_interactive.db
```

查询历史运行：

```bash
python3 run_demo.py --history --db /tmp/archive_failover.db --limit 10
python3 run_demo.py --history --db /tmp/archive_failover.db --run-id RUN-...
```

运行独立复算验收：

```bash
python3 scripts/verify_acceptance.py
```

验收报告写入 `artifacts/acceptance_report.json`。

## 固定输入

- `data/scenarios/morning_peak.json`：主区故障事件、题名/文号两类请求、东区当前采样、西区最近两次采样。
- `data/scenarios/invalid_*.json`：缺字段、未知区域、QPS 超历史峰值、时刻不单调四类拒绝样本。
- `data/capacity/region_capacity.json`：三区条目数、物理 QPS 配额、平均扫描量、扫描吞吐能力、写入许可与扩容时长。
- `data/policy/decision_policy.json`：安全水位、缺口分级、决策窗口、方案优先序、路由和只读扫描规则。

## 核算口径

容量档案同时执行条目总数与物理配额守恒核对。扫描吞吐折算配额和有效配额为：

```text
Q_scan = scan_capacity_entries_per_second / avg_entries_scanned_per_query
Q_effective = min(query_quota_qps, Q_scan)
```

若没有核算时刻的当前采样，则用最近两个采样点的线性趋势外推，并记录 `aged_linear_trend_from_latest_sample` 来源。

每个备用区的切换后结果：

```text
post_qps = current_qps + migrated_qps
load_ratio = post_qps / Q_effective
safe_cap_qps = W * Q_effective
safe_gap_qps = max(0, post_qps - safe_cap_qps)
```

只读扫描上限从事件类别数据推出，不写死：

```text
read_only_scan_cap = max(category.read_only_scan_entries)
```

限流/溢出按安全水头分配。水头不足时东区先填满自身水头，剩余全部溢出西区；水头充足时按水头比例分配：

```text
H_region = max(0, W * Q_effective_region - current_qps_region)
```

方案推荐优先选择“所有备用区不越线且剩余缺口为零”的方案；多个可行方案按输入 `plan_priority` 选择。没有零缺口方案时，按剩余缺口、瓶颈区扩容时长和输入优先序选择相对最优方案。

## 默认样本结论

东区扫描折算有效配额为 `2100000 / 2000 = 1050 QPS`，西区为 `1890000 / 1500 = 1260 QPS`。西区从 `09:00` 的 `970 QPS`、`08:57` 的 `940 QPS` 外推到核算时刻，得到 `1000 QPS`。

| 口径 | 东区 | 西区 |
| --- | ---: | ---: |
| 整体切换后 QPS | 2020 | 1000 |
| 整体切换负载率 | 192.38% | 79.37% |
| 整体切换安全缺口 | 1180 | 0 |
| 只读扫描上限 | 260 条/查询 | 260 条/查询 |
| 只读方案负载率 | 84.17% | 57.14% |
| 组合方案迁入 QPS | 880 | 320 |
| 组合方案最终负载率 | 70.83% | 75.43% |

默认 `W=0.80` 时推荐 `combined_readonly_rate_limit`。组合方案东区限流迁入 `880 QPS`（73.33%），溢出西区 `320 QPS`（26.67%），东区最终 `1700 QPS`、西区最终 `1320 QPS`，两区安全缺口均为零。

把策略中的 `safe_load_ratio` 改为 `0.90` 后，推荐翻为 `read_only`；交互输入 `0.75` 时，西区整体切换结论由安全翻为越线，缺口为 `55 QPS`。

## 分步核对与持久化

组合方案生成八步核对表：冻结主区写入、核对容量口径、启用只读、配置限流溢出、向东区迁移、向西区溢出、观察曲线、汇总对账。所有迁移步骤合计 `1200 QPS`，等于主区故障 QPS；最后一步各区 QPS 与负载率必须等于推荐方案的一次性核算结果。

SQLite 表：

- `runs`：事件摘要、策略、完整分析、推荐码、结论签名和重复运行比对。
- `plan_records`：四类方案的负载、缺口、参数与扩容评估中间值。
- `checklist_steps`：每一步迁移量、累计迁移量、执行前后区域负载和控制参数。
- `interactions`：交互采纳记录。

同一 `event_id` 重复运行时：

- 首次运行标记 `first_record`；
- 同结论追加并标记 `same_conclusion`；
- 阈值或结论变化追加并标记 `changed_conclusion`，旧记录不覆盖。

## 目录结构

```text
archive_failover/
  validation.py    # 加载、事件规范化与拒绝
  capacity.py      # 守恒核对、有效配额折算、采样老化
  planning.py      # 四类方案、唯一推荐、分步守恒表
  storage.py       # SQLite schema、追加写入、历史回溯
  reporting.py     # 终端报告与水位翻转提示
  cli.py           # 命令参数与交互菜单
data/              # 固定样本、容量与策略
scripts/           # 运行脚本与独立验收
```

# hydrorule 水电站告警规则治理分析

仅使用 Python 3 标准库实现，包含确定性样本生成器、规则治理分析内核、
版本化报告持久化与命令行入口。

## 目录结构

- `hydrorule/generator.py`：固定整数种子 `42` 的样本生成器，内嵌手工核算真值。
- `hydrorule/parser.py`、`windowing.py`、`indexer.py`：输入解析、固定窗口与
  “规则编号 → 监测点 → 窗口”三级索引，单列悬空触发记录。
- `hydrorule/coverage.py`：异常覆盖率、误报率、异常/正常期触发计数。
- `hydrorule/redundancy.py`：两两 Jaccard 重叠矩阵、并查集冗余分组、
  组内低覆盖成员标注。
- `hydrorule/dead_rules.py`：按采样完整度与有效值比例区分
  `dead_logic` 与 `undeterminable`。
- `hydrorule/over_trigger.py`：过度触发识别、最小相邻间隔与状态分布。
- `hydrorule/priority.py`：治理优先级评分、建议动作与确定性排序。
- `hydrorule/report.py`：按分析窗口维护版本目录，内容哈希复用时不新增版本。
- `hydrorule/cli.py`：`generate`、`analyze`、`demo`、`versions` 子命令。
- `tests/`：`unittest` 验收测试，无第三方依赖。

## 快速开始

```bash
# 一键生成样本、执行分析、真值核对并验证复现
python3 -m hydrorule demo --workdir demo_output

# 单独生成确定性样本
python3 -m hydrorule generate --output-dir data/dataset

# 执行分析并写出版本化报告
python3 -m hydrorule analyze \
  --input data/dataset \
  --reports-dir data/reports \
  --summary-file data/summary.txt

# 查看历史版本并对比同一窗口的两个版本
python3 -m hydrorule versions --reports-dir data/reports
python3 -m hydrorule versions --reports-dir data/reports \
  --compare win_W0_W1 v1 v2

# 运行全部验收测试
python3 -m unittest discover -s tests -v
```

## 指标口径

- 窗口为左闭右开固定区间 `[start_ts, end_ts)`；触发按起始时间戳归属窗口，
  跨窗口时段会裁剪后分别计入相邻窗口的覆盖时长，但触发次数只在起始窗口统计。
- 覆盖率 = 异常状态期内被触发覆盖的时长 / 异常状态总时长。
- 误报率 = 正常状态期内的触发时长 / 触发总时长。
- 重叠度 = 两规则触发时段交集时长 / 并集时长（Jaccard）。
- 从未触发规则：完整度或有效值比例低于阈值时为 `undeterminable`，
  否则为 `dead_logic`。
- 过度触发：窗口内触发次数严格大于规则声明上限（缺省取全局上限）。
- 优先级得分由覆盖缺口、误报率、最大冗余重叠、过度触发、失效标记加权构成，
  按得分降序、规则编号升序确定建议序列。

## 内置四类规则样本

- `R1`/`R2`：高重叠冗余对，`R2` 为组内低覆盖成员。
- `R3`：低覆盖但无失效标记的有效规则。
- `R4`：信号完整却从不触发，判定为 `dead_logic`。
- `R5`：采样缺失且含无效值，判定为 `undeterminable`。
- `R6`：高频触发且多数落在正常期，判定为过度触发。

生成器还包含一条时间戳落在所有窗口之外的悬空触发 `T999`。

## 可复现性

报告使用 `sort_keys=True` 的规范 JSON 计算 SHA-256。同一输入与同一配置
重复分析时，内容哈希不变并复用既有版本目录；配置或输入变化时，在同一
分析窗口键下递增 `v1`、`v2` 等版本，可通过 `versions --compare` 回看
调整前后的动作与得分差异。


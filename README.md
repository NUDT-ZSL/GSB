# 变电站异构日志模板归并与异常序列定位组件

本机离线运行的纯 Python 标准库组件，从格式各异的装置日志出发，先归并语义
模板，再基于模板频次突变与设备、等级、时间的邻近关系定位异常事件序列，
并输出可逐条复核的定位报告与 SQLite 证据库。不依赖网络、第三方库或外部数据集。

## 目录结构

- `substation_loglab/config.py`：装置清单、拓扑邻接表与全部统计口径常量
- `substation_loglab/parser.py`：两种字段布局解析、时间/设备/等级归一、逐字段错误
- `substation_loglab/templates.py`：变量占位、同义词归一、双阈值模板聚类与歧义拆分
- `substation_loglab/stats.py`：固定时间桶频次、分布统计、相邻桶变化与突变标记
- `substation_loglab/sequences.py`：突变锚点、拓扑距离、等级权重、窗口串接与巡检排除
- `substation_loglab/storage.py`：SQLite 持久化与按序列/事件编号回看
- `substation_loglab/generator.py`：固定种子样本与已知注入答案生成
- `substation_loglab/pipeline.py`：全流程编排与 Markdown 报告
- `substation_loglab/selfcheck.py`：已知答案自检（覆盖、误报、分合、计数、逐字节复跑）
- `tests/`：标准库 `unittest` 测试

## 快速开始

```bash
# 生成样本并运行完整分析（默认种子 42、300 行）
python3 -m substation_loglab demo --seed 42 --count 300 --out demo_data/run

# 等价便捷入口
python3 demo.py --seed 42 --count 300

# 已知答案自检，退出码 0 表示全部通过
python3 -m substation_loglab self-check --seed 42 --count 300 --out demo_data/check

# 单元测试
python3 -m unittest discover -s tests -v

# SQLite 回看
python3 -m substation_loglab query-sequence --db demo_data/run/analysis.sqlite3 --id S0001
python3 -m substation_loglab query-event --db demo_data/run/analysis.sqlite3 --id E000190
```

## 输入日志的两种布局

字段以 ` | ` 分隔，共 4 段，首字段格式决定布局：

- TLE（时间戳|等级|设备|消息体）：时间戳为毫秒整数或带时区 ISO 文本，
  设备可使用十六进制别名（如 `0000000000000001`）
- DEL（设备|消息体|等级|时间戳）：设备为分段标识（如 `BAY-B-01`），
  时间戳为毫秒整数

设备别名统一归一为 `D01`~`D08` 规范编号；等级 `INFO/WARN/MINOR/MAJOR`
与数字 `1..4` 统一映射为整数严重度。解析失败行不参与任何结论，并在
`parse_errors.json` 与报告中按行号、字段、段位置和原值给出可读错误。

## 模板归并口径

1. 分词后把数字、`0x` 十六进制、IP、带引号参数替换为 `<NUM>/<HEX>/<IP>/<STR>`
2. 领域同义词统一替换为规范词元（如 `temp→temperature`、`cooler→cooling`）
3. 两条消息必须同时满足：
   - 词元集合（含概念同义词扩展）Jaccard 相似度 `>= 0.5`
   - 有序签名最长公共前缀长度 `>= 2`
4. 领域概念作为硬约束：相似度达标的异概念消息不合并，边界消息保留歧义拆分记录

因此不同装置用不同措辞描述同一事件会合并为一个模板；同一装置用不同措辞
描述不同故障（如“油温高”与“油温传感器漂移”）会被拆分。模板条目记录来源
装置集合与样本消息，供人工核对分合边界。

## 频次突变与异常序列

- 时间桶固定 60 000 ms，输出每桶计数、相邻桶差值、按装置与等级的分布
- 突变口径：单桶计数 `>= 5` 且 `> 历史桶均值 × 2.0`，口径随结果回显
- 突变锚点取桶内该模板出现最多装置的最早事件
- 窗口固定 300 000 ms，仅纳入拓扑邻近距离 `<= 2` 的装置事件
- 相邻事件最大间隔 120 000 ms：超限时不静默丢弃，在串接理由中标注边界
- 等级权重取严重度数值，序列评分为 `权重 / (1 + 拓扑距离)` 之和
- 周期性巡检模板不参与串接，在 `excluded_inspections` 中说明排除理由，
  防止把正常巡检误报为异常

## 产物说明

输出目录包含：`sample.log`、`injection_manifest.json`（已知答案）、
`templates.json`、`frequency_stats.json`、`bursts.json`、
`anomaly_sequences.json`、`parse_errors.json`、`location_report.md`、
`analysis.sqlite3`。同种子同参数复跑时 JSON/日志/报告/SQLite 均逐字节一致，
自检会对文件做 SHA-256 比对。

SQLite 主要表：`events`、`templates`、`merge_evidence`、`split_records`、
`bucket_stats`、`bursts`、`sequences`、`sequence_events`、`event_evidence`、
`parse_errors`，可按 `sequence_id` 或 `event_id` 关联回看模板、时间桶与串接过程。

## 验收对照

`self-check` 自动核对：

- 注入的已知异常事件全部被异常序列覆盖，且不存在不含突变模板的误报序列
- 同概念双措辞消息对合并、异概念近似消息对拆分并留痕
- 模板成员数之和与解析事件数、坏行数、请求行数的人工计数一致
- 四类坏行逐字段定位正确
- 同种子同参数两次运行全部产物逐字节一致

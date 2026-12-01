# 民国报刊时间脉络工作台

纯 Python 3 标准库实现的命令行工作台，用于把民国旧报刊 OCR 版面、刊期/版面对照表和人工事件时间金标转换为可追溯的时间归一明细、事件清单、有向/无向关系图和自检报告。

## 快速运行

```bash
# WSL Ubuntu / Linux，Python 3.10+（开发环境为 Python 3.14）
./run_workbench.sh run

# 或直接调用模块
python3 -m press_timeline run \
  --ocr data/input/ocr_newspaper.txt \
  --issues data/input/issues.csv \
  --gold data/input/event_time_gold.json \
  --output output

# 运行单元测试与端到端验收
python3 -m unittest discover -s tests -v

# 后续会话只读重读关系图并校验版本和字段引用
./run_workbench.sh replay output/relation_graph.json --no-write-check

# 一键执行：管线 + 测试 + replay
./scripts/run_demo.sh
```

样例输入已覆盖：民国纪年/公历纪年、`昨日午后`、`今日上午`、`本月初三`、`本月十二日`、`上月既望`、`客岁`、干支日、裸日序、缺失期号、招商告示隔离、竖排断行、跨三期集会/灾情/火灾重复报道，以及“同地点火灾但年份冲突”的歧义对。

## 输入文件

默认三个输入位于 `data/input/`：

- `data/input/ocr_newspaper.txt`：带块指令的 OCR 正文。每个块以 `@block block_id=... issue_id=... section=... page=... column=... position=... layout_ref=... content_class=... bbox="x1,y1,x2,y2"` 开始，以 `@endblock` 结束；正文可保留竖排断行。
- `data/input/issues.csv`：刊期与版面位置对照表。必需列：`issue_id,publish_date`；建议列：`issue_no,newspaper,layout_ref,section,page,column,position,content_class,layout_note`。一个 `layout_ref` 对应一个版面块锚点。
- `data/input/event_time_gold.json`：人工金标。`time_expressions` 逐条给 `block_id/surface/occurrence/expected_status/expected_start/expected_end/tolerance_days`；`merge_pairs` 给报道块对和 `merge/ambiguous/distinct` 期望判定。

OCR 加载器也支持 `.json`（顶层块数组或 `{"blocks": [...]}`）和 `.jsonl`，块字段可用 `block_id/text/issue_id/layout_ref` 等别名。

## 核心规则

- 唯一换算锚点是刊期对照表中的 `publish_date`；OCR 块内日期不会被当作基准。
- 民国年换算：`公元年 = 1911 + 民国年`，如 `民国二十六年` → `1937`。
- 所有归一结果都保存为闭区间 `[date_start, date_end]`；单日表达的上下界相同，仍按区间结构输出。
- `本月初三` 等月内序数日先定位目标年月，并用 `calendar.monthrange` 校验当月天数。
- `客岁` → 基准年前一年的 `[1月1日, 12月31日]`；`上月既望` → 偏移一个月后的十六日。
- 期号/版面锚点缺失、出版日期为空或非法、干支日等需要独立历表的表达，均保留识别条目并标为 `unconverted`，写明原因。
- 时间扫描在去除换行/空白后的阅读文本上进行，同时维护 cleaned offset → raw OCR character offset 映射；输出字符偏移、源文件行/列、块指令行和 bbox。
- 事件按标点/逗号子句抽取，记录事件类型、人物、地点、动作短语、句子和时间锚点；无锚点事件不丢弃。
- 跨期报道用人物、规范地点、动作概念、字符二元组和时间区间打分；高相似且区间间隔达到冲突阈值时判为 `ambiguous`，不进入合并簇。
- 关系图中：严格不相交区间生成有向 `temporal_before` 边；闭区间相交或同日生成无向 `co_temporal` 边并做并查集共时分组；无区间事件进入 `time_unknown_singleton` 组。

## 输出文件

全部结果写入 `output/`：

- `time_normalization.json` / `time_normalization.csv`：时间表达的原文跨度、类型、基准日期、偏移、区间边界规则和换算状态。
- `events.json` / `events.csv`：事件记录、实体、动作、锚点和来源坐标。
- `relation_graph.json`：版本化关系图，包含节点、有向先后边、无向共时边、共时组、无法排序组、合并簇和歧义对。
- `relation_graph.dot` / `relation_graph.md`：Graphviz 文本和研究员可读视图。
- `merge_decisions.json` / `merge_decisions.csv`：跨期块对的分数、证据、时间关系和冲突点。
- `report_merge_clusters.json`：同一事件的报道合并簇及参与报道编号。
- `unresolved_time_expressions.json` / `.csv`：未能归一的时间说法及原因。
- `ambiguous_reports.json` / `.csv`：存在时间冲突的相似报道清单。
- `excluded_blocks.json` / `.csv`：按栏目/内容类型隔离的告示、广告等非新闻块。
- `news_blocks.csv`：切分后的新闻块坐标、文本长度、时间数和事件数。
- `self_check_report.json` / `.md`：金标 P/R、容差归一准确率、合并正确率和逐条失败清单。
- `replay_check.json`：写出后立即重读的深比较结果和规范指纹。
- `run_manifest.json`：输入 SHA256、输出文件哈希、运行环境和计数。

当前随仓样例的自检结果为：时间识别 P/R/F1 = `1.0000`，16 条应换算金标日期端点容差 0 天内准确率 `1.0`，9 个跨期判定对正确率 `1.0`，关系图重读 `roundtrip_exact=true`。

## 版本化重读

`relation_graph.json` 使用：

```json
{
  "format": "press-timeline-relation-graph",
  "schema_version": "1.0"
}
```

`python3 -m press_timeline replay output/relation_graph.json --no-write-check` 会检查格式标识、受支持版本、节点 ID 唯一性和边/分组引用完整性，并计算规范指纹。运行写入式 replay 时会刷新 `output/replay_check.json`；流水线首次写出后已自动执行深比较并保存 `roundtrip_exact=true` 的证据。遇到 `0.9` 等旧版本或 `9.9` 等未知新版本时抛出 `SchemaCompatibilityError` 并以非零状态退出，不会静默按当前结构解读。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖民国/相对/旧式日期换算、闭区间规则、原始 OCR 偏移映射、样例端到端金标指标、三个合并簇、歧义冲突、输出文件、两次运行图谱字节一致、CLI replay 和旧版本拒绝。

## 目录结构

```text
press_timeline/          # 标准库工作台包
  input_loader.py         # OCR/CSV 输入与刊期锚点
  dates.py                # 中文数字、民国纪年和日历区间
  time_parser.py          # 时间表达识别与归一
  event_extractor.py      # 事件/实体/动作抽取与锚点绑定
  clustering.py           # 跨期相似度、歧义判定、合并簇
  graph_builder.py        # 关系图、DOT/Markdown
  evaluation.py           # 金标指标与自检报告
  persistence.py          # JSON/CSV 持久化、版本校验、replay
  pipeline.py             # 端到端编排
  cli.py / __main__.py    # 命令行入口
data/input/               # 随任务交付的样例三类输入
tests/                    # unittest 验收测试
output/                   # 已生成的可追溯样例结果
run_workbench.sh          # 本机运行脚本
scripts/run_demo.sh       # 运行、测试、replay 一键验收
```

本项目不使用第三方 Python 包；无需 `pip install`。

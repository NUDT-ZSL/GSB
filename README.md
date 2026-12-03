# 彩色玻璃修复缩略语工作台

一套完全离线、仅依赖 Python 3 标准库的档案整理命令行工作台。它针对同缩写多义问题，按修复记录/图样说明中的上下文选择规范展开式，保留缩略语词典与釉色色片目录依据，并把已确认结果和低置信队列存入本地 SQLite。

内置样本包含「钠钙」的玻璃基体与釉料助熔双语境、「铅锡」的焊料与图样嵌条双语境、色片编号 `S-01`、未登录候选 `KNa`，以及低置信与交叉语境记录。样本人工标注核对结果为 `5/5` 一致。

## 快速开始

```bash
# 完整分析，输出 JSON 报告
python3 archive_workbench.py analyze --output data/report.json

# 只处理指定记录编号
python3 archive_workbench.py analyze \
  --record-id CG-001 --record-id CG-002 \
  --db data/archive.sqlite3 \
  --output data/report.json

# 以人工标注样本执行核对，输出仍包含完整分析报告
python3 archive_workbench.py validate --output data/validation.json

# 单独查看低置信队列
python3 archive_workbench.py queue --db data/archive.sqlite3

# 人工确认某个低置信缩写
python3 archive_workbench.py confirm \
  --db data/archive.sqlite3 \
  --record-id CG-004 \
  --abbreviation 钠钙 \
  --expansion 钠钙助熔组分 \
  --all-occurrences
```

未指定 `--records`、`--drawings`、`--dictionary`、`--catalog`、`--annotations`、`--db` 时，默认读取本仓库 `data/` 下的样本文件。所有路径都可显式覆盖。`--record-id` 可以重复传入，也可以写成逗号分隔。`--format text` 输出便于终端阅读的摘要。

## 处理流程

1. 按 `。！？!?` 切句，句末闭引号归入当前句；每个词输出词形、词性、句内偏移和记录内绝对偏移。
2. 用缩略语词典、异体写法和釉色目录做最长匹配，识别可展开候选与工艺术语；词典/目录均未命中的疑似缩写另列在 `unregistered_candidates`，同时进入 SQLite 队列。
3. 对每个展开式计算：
   - 词典先验分；
   - 上下文词窗共现分；
   - 依存邻接分（直接相邻、前置修饰、后接支配、同小句近邻等关系）；
   - 领域匹配分；
   - 目录支持分与冲突惩罚。
4. 首选与次选得分差低于 `--min-margin`（默认 `0.8`），或强语境与词典先验/另一释义冲突时，标为低置信，不生成回填文本。
5. 高置信展开写入 SQLite，并以规范全称替换原缩写；其余字符与标点逐字保留。
6. 再次处理同一记录时，SQLite 中的确认结果优先，并移出低置信队列。
7. 若提供人工标注，逐条比较选定展开与正确展开，输出一致数、不一致项、得分、得分差、语境和证据。

## 偏移约定

- 全部字符偏移为 **0 基**。
- `start` / `char_start` 为起始字符下标。
- `end` / `end_exclusive` / `char_end` 为结束下标，**不含该字符**。
- 句级 `start` / `end` 是记录文本内的绝对偏移。
- 词级 `start` / `end` 是句内偏移；`abs_start` / `abs_end` 是记录内绝对偏移。
- `sentence_char_start` / `sentence_char_end` 是候选在所属句内部的偏移。
- 原文切片恒满足 `sentence.text[token.start:token.end] == token.text`。

## 报告结构

主要字段：

```text
summary
records[].sources[]
  sentences[]                 句子、词形、词性、偏移、pos_sequence
  candidates[]                可展开缩写/目录编号候选
    expansion_candidates[]    每个展开式的分数和分项
    selected_expansion        首选方案
    final_expansion           通过置信检查、实际回填的方案；低置信为 null
    score_gap                 首选与次选得分差
    confidence                high / low / unknown
    confirmed_reused          是否沿用 SQLite 确认结果
    evidence                  原文片段、词典条目、目录条目、命中语境词
    replacement               回填位置与原写法；低置信为 null
  craft_term_candidates[]     工艺术语候选及其位置
  unregistered_candidates[]   未登录疑似缩写
  normalized_text             规范化文本
  replacements[]              按原文位置排序的替换索引
low_confidence[]              低置信人工确认清单
annotation_check              人工标注核对结果
```

替换索引字段包括 `replacement_index`、`start`、`end`、`original_surface`、`normalized_abbreviation`、`replacement`，可逐处回溯原文写法。

## 样本文件格式

读取器支持 JSON、JSONL/NDJSON、CSV、TSV，以及简单文本分段格式。记录行字段可使用 `record_id` / `id` / `编号`，正文可使用 `text` / `content` / `正文`。

缩略语词典的核心结构：

```json
{
  "entries": [{
    "entry_id": "ABBR-NA-CA",
    "abbreviation": "钠钙",
    "aliases": ["Na-Ca", "NaCa"],
    "senses": [
      {
        "expansion": "钠钙玻璃基体化学成分",
        "domain": "玻璃基体",
        "context_terms": ["玻璃基体", "基体", "化学成分"],
        "section_terms": ["玻璃基体段"],
        "prior": 1.0,
        "reference": "词典释义 A"
      },
      {
        "expansion": "钠钙助熔组分",
        "domain": "釉料配方",
        "context_terms": ["釉料", "配方", "助熔", "熔剂"],
        "section_terms": ["釉料配方段"],
        "prior": 1.0,
        "reference": "词典释义 B"
      }
    ]
  }]
}
```

目录条目：

```json
{
  "entry_id": "CAT-S01",
  "code": "S-01",
  "aliases": ["S01"],
  "canonical_name": "钴蓝釉色色片",
  "terms": ["钴蓝", "釉色", "色片"],
  "record_ids": ["CG-001"]
}
```

标注条目：

```json
{
  "annotation_id": "ANN-001",
  "record_id": "CG-001",
  "source": "repair",
  "abbreviation": "钠钙",
  "occurrence_index": 0,
  "correct_expansion": "钠钙助熔组分",
  "context": "釉料配方段：钠钙按助熔组分加入"
}
```

`source` 可取 `repair` / `drawing`，也接受 `修复记录` / `图样说明` 等别名。`occurrence_index` 从 `0` 开始；同时提供 `start` 时可精确锁定字符位置。

## SQLite 持久化

数据库默认路径 `data/archive.sqlite3`，自动创建两张表：

- `confirmed_expansions`：按 `record_id + source + abbreviation_norm + occurrence_index` 唯一保存已确认展开；人工确认覆盖自动确认，重复导入时优先沿用。
- `low_confidence_queue`：保存低分差、冲突或未登录候选及语境、备选、得分与证据；确认后删除对应队列行。

高置信结果默认以 `automatic_high_confidence` 来源写入确认库；`confirm` 命令写入 `manual`。使用 `--no-auto-confirm` 可只分析而不自动确认。若重复导入时文本位置变化但上下文签名一致，仍可沿用同记录、同来源、同缩写的确认结果。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖：

- 切句与词偏移逐字对齐；
- 钠钙/铅锡在两种语境下分化；
- 规范化文本除替换外逐字不变、替换索引可重建原文；
- 低置信不强行回填；
- 冲突证据留在低置信队列；
- 未登录候选不丢失；
- 人工确认后再次运行沿用并出队；
- CLI 分析、确认与重复执行；
- 标注一致与不一致结果输出。

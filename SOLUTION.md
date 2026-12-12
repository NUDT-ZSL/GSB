# 设计与验收映射

## 处理流水线

```text
文件发现/字段归一
      ↓
样本校准（仅学习标签词表与字段风格）
      ↓
领域词典最长匹配 + 字符偏移词元
      ↓
动作谓词 / 时间窗 / 桨频 / 艇位 / 船速线索识别
      ↓
话题继承、未知主语阻断、论元绑定
      ↓
依存树构造 + 谓词到论元路径
      ↓
五类齐全 → 已绑定事件；任一缺失 → 待补录
      ↓
逐队员逐时间窗关系链
      ↓
JSONL + SQLite + 队员日视图 + 独立复核
```

## 关键约束如何成立

**防止相邻艇位错绑。**
正文中的姓名/编号/艇位称谓先经名册别名索引归一；只有明确出现的新主语才替换
当前话题。未知艇位或未知短姓名会写入未知线索并阻断继承，不会借用上一条记录
或相邻艇位。记录级队员字段只在该句没有冲突主语时用于消歧。

**防止时间窗并联。**
每个关系链节点的 `time_key` 单一；同一时间窗内可含多个动作，但相邻时间窗
必生成新节点。链按 `(记录次序, 事件次序, event_id)` 稳定排序。

**防止待补录重复归属。**
事件的 `complete` 状态唯一决定其归属：

- `complete=true` 且存在 `athlete_id` → 链的 `bound_event_ids`；
- `complete=false` → `unbound.jsonl`，必要时也作为链的 `pending_event_ids`
  占位，但绝不进入已绑定集合。

验证器会独立重算这两个集合，并要求它们与事件完整性分区完全相等。

**证据可回查。**
`parse.jsonl` 保存整句依存树；`events.jsonl` 保存动作谓词词元和每个论元的最短
依存路径边。路径边包含：

```json
{
  "from": 12,
  "to": 6,
  "relation": "conj",
  "direction": "up",
  "from_form": "跟不上",
  "to_form": "提到"
}
```

计数器会检查已绑定事件的谓词偏移、论元路径、来源文本切片是否一致，并按
`oral` / `handwritten` 分开计算异常率。

## 输出字段速查

每个事件的顶层关键字段：

```json
{
  "event_id": "ev-...",
  "action_type": "掉桨",
  "action_code": "paddle_drop",
  "athlete_id": "A002",
  "athlete_name": "林涛",
  "seat": "右二",
  "seat_id": "右二",
  "rate_level": "drop",
  "rate_value": null,
  "rate_state": "drop",
  "time_window": "后半程",
  "time_key": "H2",
  "speed_response": "up",
  "complete": true,
  "missing_arguments": [],
  "argument_labels": {"action": "...", "athlete": "...", "seat": "...", "rate": "...", "time": "..."},
  "canonical_arguments": {"action": "paddle_drop", "athlete": "A002", "seat": "右二", "rate": "state:drop", "time": "H2"},
  "predicate_start": 7,
  "predicate_end": 9,
  "evidence_ok": true,
  "evidence": {
    "predicate": {"token_id": 3, "char_start": 7, "char_end": 9},
    "paths": {"athlete": {"status": "ok", "edges": ["..."]}},
    "dependency_edges": ["..."]
  }
}
```

## 验收项对应

| 题面要求 | 实现/复核位置 |
|---|---|
| 1 词法、词性、偏移、依存树、路径与五类一致率 | `parse.jsonl`、`events.jsonl`、`validation.json.annotation_metrics` |
| 2 逐队员时间窗链、次序、防并联 | `chains.jsonl`、`validation.json.chains` |
| 3 待补录完整、定位、不重叠 | `unbound.jsonl`、链的 `pending_event_ids`、`partition_matches_completeness` |
| 4 可回查句法证据、分记录方式异常率 | `event.evidence`、`validation.json.evidence` |
| 5 名册/艇位归一、未知留空、不分裂主体 | `domain.py`、`events.jsonl`、错绑为零 |
| 6 口述/手写同义归一、关键事件不差异 | `calibration.py`、`lexer.py`、`validation.json.mode_consistency` |
| 7 队员/日期离线回看、显式待补录 | `athlete_day.jsonl`、`query` 子命令、SQLite `athlete_day` 表 |
| 8 耗时与峰值内存 | `resources.py`、`summary.json.performance` |

## 实测

本机 Python 3.14、Linux/WSL：

| 规模 | 记录 | 事件 | 链 | 待补录 | 端到端 | 峰值 RSS |
|---|---:|---:|---:|---:|---:|---:|
| 满规模演示 | 6000 | 9992 | 1436 | 200 | 17.4 s | 201 MiB |

该演示包含口述/手写成对记录、中文/阿拉伯数字桨频、段落/半程/最后分钟时间窗、
姓名/编号/左右舷称谓、未知艇位待补录，以及相邻时间窗链。

## 扩展点

- 新动作词：在 `rowing_events/lexer.py` 的 `ACTION_SPECS` 增加正则与内部代码；
- 新时间说法：在 `TIME_REGEXES` / `TIME_WORD_KEYS` 增加规范化键；
- 新字段名：在 `rowing_events/io.py` 的字段别名元组增加；
- 新输入标签词表：可直接由人工样本校准，或固定到 `DEFAULT_ACTION_LABELS`。

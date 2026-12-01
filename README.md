# 商业地产租赁合同条款审阅

一个仅使用 Python 标准库的合同条款抽取与版本图谱工具。它读取主合同和补充协议，识别条款实体，抽取修改/替代/补充关系，按签署日期与版本序推断生效区间，在 SQLite 中保存可按时点检索的条款图谱，并输出租金调整、终止条件等互斥冲突及原文引文。

## 快速开始

要求 Python 3.10 或以上，无需安装第三方依赖。

```bash
python3 -m contract_review \
  --contract-dir samples/lease_case \
  --topic rent,termination \
  --output /tmp/lease-review/review.json \
  --db /tmp/lease-review/contract_graph.sqlite3 \
  --snapshot-dir /tmp/lease-review/snapshots
```

示例目录的人工结论是：

- 10 个条款节点、2 条确定的修改/替代关系。
- 主合同第三条租金调整被补充协议第二条修改，现行版本为 `supplement_01:c002`。
- 主合同第五条终止条件被补充协议第三条替代，现行版本为 `supplement_01:c003`。
- 检出 `rent_adjustment_conflict` 和 `termination_condition_conflict` 两条互斥冲突，并附双方完整原句。
- 人工标注样本的实体识别和关系抽取精确率、召回率、F1 均为 `1.0`。

也可使用显式子命令：

```bash
python3 -m contract_review review --contract-dir samples/lease_case \
  --topic all --output /tmp/lease-review/review.json
```

等价的轻量入口为 `python3 review_contracts.py ...`。

## 输入目录

```text
samples/lease_case/
├── contracts/
│   ├── main_contract.txt
│   └── supplement_01.txt
├── clause_types.json
├── relation_templates.json
└── annotations.json
```

程序会递归读取合同目录下所有 `.txt` 文件。文件名、合同编号、标题和 `文档别名` 均可用于关系端点中的文档限定词。

### 合同文本

元数据写在条款标题之前，使用中文或英文冒号均可：

```text
标题: 商业地产租赁合同补充协议（一）
文档类型: 补充协议
合同编号: SUP-2024-001
主合同编号: MAIN-2023-001
文档别名: 补充协议一,补充协议（一）
版本号: 1
签署日期: 2024-05-20
生效日期: 2024-06-01

第二条 租金调整
本补充协议第二条修改主合同第三条关于租金调整的约定。
自第二个租赁年度起，租金按市场评估价调整。
```

支持 `第X条` 或 Markdown 标题形式。签署日期支持 `2024-05-20`、`2024年5月20日` 和 `二〇二四年五月二十日`。版本号支持 `V1`、`1.2`、`第2版`。缺失签署日期、版本号或关键条款要素时，结果中会写入 `missing_metadata` 或 `missing_elements`，不会静默丢弃实体。

### 条款类型词表

`clause_types.json` 的每个类型包含 `id`、`label`、`topic`、`extractor`、关键词和必需要素：

```json
{
  "types": [
    {
      "id": "rent_adjustment",
      "label": "租金调整",
      "topic": "rent",
      "extractor": "rent",
      "keywords": ["租金", "递增", "市场评估价"],
      "heading_keywords": ["租金调整", "租金"],
      "required_elements": ["rent_amount", "adjustment_method"]
    }
  ]
}
```

内置抽取器为 `rent`、`termination` 和 `generic`。标题关键词权重高于正文关键词；同分时保留候选并记录歧义。未命中任何类型时仍输出 `unclassified` 条款并记录原因。

### 关系模板库

模板在条款正文中按正则句式匹配，并使用命名捕获组 `source`、`relation`、`target`。捕获到的关系词通过 `relation_type_aliases` 归一化为 `modify`、`replace` 或 `supplement`。

```json
{
  "relation_type_aliases": {
    "修改": "modify",
    "替代": "replace",
    "补充": "supplement"
  },
  "review_cues": ["修改", "变更", "替代", "取代", "补充"],
  "templates": [
    {
      "id": "self_verb_target",
      "pattern": "(?P<source>本(?:补充)?协议(?:第[...]+条)?|本条)...(?P<relation>修改|替代|补充)...(?P<target>(?:主合同)?第[...]+条)"
    }
  ]
}
```

只有源条款、目标条款和关系类型全部落实，关系才标为 `confirmed` 并写入图谱。出现关系词但缺少可落实端点、关系词无法归一化或两端指向同一条款时，输出 `needs_review`，不会作为确定边。

### 人工标注与评估

```json
{
  "entities": [
    {
      "document": "contracts/main_contract.txt",
      "clause_no": "第三条",
      "clause_type": "rent_adjustment"
    }
  ],
  "relations": [
    {
      "source_clause_id": "supplement_01:c002",
      "relation_type": "modify",
      "target_clause_id": "main_contract:c003"
    }
  ]
}
```

评测按 `(文档, 条款序号, 条款类型)` 比对实体，按 `(源条款, 关系类型, 目标条款)` 比对关系。输出总体及按条款类型、关系类型分组的 `precision`、`recall`、`f1`，并列出假阳性、假阴性、类型不一致和无法解析的标注位置。

## 生效区间与版本消解

- 日期区间采用左闭右开：`[effective_start, effective_end)`。条款默认从文档生效日（缺省时使用签署日）开始。
- 已确认的 `modify` / `replace` 关系会用来源条款的生效日截断目标条款：目标条款的 `effective_end` 等于来源条款的 `effective_start`。
- `supplement` 关系不截断目标条款；同一主题的补充条款在不矛盾时可以并存。
- 同一 `topic` 有多条生效条款时，先按生效日、再按文档版本序选择最新版本。
- 生效日与版本序仍完全相同、无法唯一判定时，`current_clause_ids` 输出全部候选，`ambiguous` 为 `true`，并生成冲突记录。
- 默认查询时点是合同集合中最晚的生效日/签署日。可通过 `--as-of YYYY-MM-DD` 查询历史时点。

## 输出

结果 JSON 的主要字段：

| 字段 | 内容 |
| --- | --- |
| `clauses` | 条款实体、类型、要素、缺失原因、生效区间、现行状态和原句 |
| `relations` | 已确认关系三元组、模板、来源位置和引文 |
| `relation_reviews` | 模板匹配不完整、需要人工复核的关系候选 |
| `version_resolution` | 按主题列出生效候选和现行有效条款标识 |
| `conflicts` | 冲突类型、判定依据、双方现行状态、原文引文和结论 |
| `evaluation` | 实体与关系评测结果及具体不一致位置 |
| `snapshot` | 本轮图谱节点/边数量、冲突数及各条款现行版本标识 |
| `snapshot_comparison` | 与前一合同版本的差异；同版本重跑保持稳定 |

冲突双方均包含 `current_effective_version_conclusion`。例如：

```json
{
  "conflict_type": "rent_adjustment_conflict",
  "side_a": {
    "clause_id": "main_contract:c003",
    "current_effective_version_conclusion": "非现行有效版本：已由 supplement_01:c002 替代",
    "quote": "自第二个租赁年度起，租金每年在上一年度基础上递增5%。"
  },
  "side_b": {
    "clause_id": "supplement_01:c002",
    "current_effective_version_conclusion": "现行有效版本：supplement_01:c002",
    "quote": "自第二个租赁年度起，租金按市场评估价调整，不再按主合同约定的固定比例递增。"
  },
  "current_version_conclusion": {
    "current_clause_ids": ["supplement_01:c002"],
    "conclusion": "现行有效版本为 supplement_01:c002，另一方不是现行版本"
  }
}
```

## SQLite 图谱检索

SQLite 文件包含 `documents`、`clauses`、`relations`、`relation_reviews`、`conflicts` 和 `snapshots` 表，条款表按 `topic + effective_start + effective_end` 建有索引。

```bash
python3 -m contract_review query \
  --db /tmp/lease-review/contract_graph.sqlite3 \
  --topic rent \
  --at 2024-05-20
```

查询结果为查询时点仍生效的条款节点、相关关系边和快照中的现行版本标识。也可加 `--fingerprint` 指定合同内容指纹，或用 `--output` 写入 JSON。

## 快照复现

每次运行都会写入：

- `snapshots/<contract_fingerprint>.json`：该合同内容指纹对应的稳定快照。
- `snapshots/latest.json`：最近一次快照。
- `snapshots/state.json`：版本首次出现时的比较结果缓存。

合同内容指纹由所有合同文本文件的内容哈希和相对路径计算。同一版本再次运行时，快照文件和完整审阅输出逐字节一致。新增或修改合同后，`snapshot_comparison.status` 变为 `version_changed`，`changed_current_versions` 会列出每个主题变更前后的现行条款标识及增删项。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖冲突结论与原文引文、缺失要素、SQLite 写入、同版本字节级复现、合同版本变化时现行版本差异，以及同日同版本重叠的歧义输出。

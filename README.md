# 离线知识库答案引用核验器

面向企业知识库生成式搜索的本地离线核验工具。它读取知识库段落片段索引、用户查询和带显式引用标记的答案草稿，完成：

- 四类意图识别：事实查询、流程查询、对比查询、政策解释。
- 每条查询至少三条模板化同义改写，并记录改写类型和来源意图。
- 关键词布尔、关键词短语、片段向量三路召回及证据池合并。
- 按句号、分号、显式引用标记拆分原子陈述。
- 基于词项覆盖、否定极性、数字单位三因子的文本蕴含评分。
- 多引用聚合、共享引用错配检测、无依据/弱支持清单。
- 移除不支持或矛盾陈述，对部分支持陈述加限定语，生成可信答案。

实现仅依赖 Python 3 标准库，不需要联网，也不需要安装第三方 NLP 包。

## 快速运行

```bash
python3 kb_verify.py \
  --fragments data/fragments.json \
  --queries data/queries.json \
  --drafts data/drafts.json \
  --output reports/verification_report.json \
  --batch
```

也可以使用模块入口：

```bash
python3 -m kb_verification \
  --fragments data/fragments.json \
  --queries data/queries.json \
  --drafts data/drafts.json \
  --output reports/verification_report.json \
  --batch
```

命令会输出 JSON 报告，并在 stderr 打印各失败查询的业务错误码。样本中的 `Q1` 至 `Q4` 用于展示正常核验；`Q5` 至 `Q8` 分别展示 `E_NO_QUERY`、`E_EMPTY_ANSWER`、`E_UNKNOWN_FRAGMENT`、`E_MISSING_CITATION` 的批处理隔离。

## 输入契约

三个输入文件均为 UTF-8 JSON。顶层可以使用数组，也可以使用带键对象；下面的样本使用带键对象。

### 片段索引

`data/fragments.json`

```json
{
  "fragments": [
    {
      "fragment_id": "F001",
      "doc_id": "DOC-TRAVEL-2026",
      "paragraph_id": "P001",
      "paragraph_index": 1,
      "title": "住宿费报销标准调整通知",
      "text": "一线城市每人每晚上限800元……",
      "keywords": ["住宿费", "上限", "城市等级"],
      "vector": [0.9, 0.8, 0.7]
    }
  ],
  "inverted_index": {
    "住宿费": ["F001"],
    "上限": ["F001"]
  },
  "vector_space": {
    "住宿": ["住宿", "酒店", "房费"],
    "金额": ["上限", "限额", "800元"]
  }
}
```

约束和兼容字段：

- 片段必须包含 `fragment_id`（或 `id`）和非空 `text`（或 `content`）。
- `doc_id`、`paragraph_id` 用于报告中的文档/段落定位。
- `vector` 支持稠密数组或稀疏对象；也兼容字段名 `embedding`。
- `inverted_index` 可省略，省略时由片段文本确定性生成。
- `vector_space` 的每个维度给出若干别名；查询向量按别名命中构造。

### 查询清单

`data/queries.json`

```json
{
  "queries": [
    {
      "query_id": "Q1",
      "query": "住宿费上限是否仍按城市分级？",
      "expected_intent": "政策解释",
      "relevant_fragment_ids": ["F001", "F002"]
    }
  ]
}
```

`expected_intent` 与 `relevant_fragment_ids` 是可选验收标注。后者用于报告中的标准查询-证据对召回率评估，不参与生成可信答案。

### 答案草稿

`data/drafts.json`

```json
{
  "drafts": [
    {
      "query_id": "Q1",
      "answer": "住宿费上限仍按城市分级[F002]；一线城市每人每晚上限800元[F001]。"
    }
  ]
}
```

支持 `[F001]`、`[F001,F002]`、`[F001、F002]`、`【F001】` 等显式引用写法。引用标记同时作为原子陈述边界；连续引用标记归属于同一陈述。

## 报告结构

报告顶层包含 `schema_version`、`mode`、`summary` 和 `results`。每条成功查询包含：

- `intent`：意图标签、置信度、各意图得分、命中词。
- `rewrites`：按 `total` 降序排列的改写候选，包含意图匹配度、证据覆盖度、草稿术语重合度及标准证据召回率。
- `retrieval_evaluation`：每个改写及并集的 gold 证据召回覆盖。
- `evidence_pool`：合并后的段落证据。每项记录 `doc_id`、`paragraph_id`、命中改写 `hits` 和召回路径。
- `statement_support_table`：逐陈述的引用结果、三因子分量、支持等级和聚合规则。
- `citation_mismatches`：共享引用只支持部分陈述、单条陈述引用不匹配等情况。
- `unsupported_or_weak_statements`：部分支持、不支持、矛盾及无引用陈述，附最接近证据和差距原因。
- `trusted_answer`：最终可信答案，以及保留、限定、移除的陈述编号。

失败查询位于 `results` 中，`status` 为 `error`，并包含稳定的 `error.code`。批处理模式不会因单条失败而中止其他查询。

## 核验规则

蕴含得分为：

```text
score = 0.60 * 词项覆盖
      + 0.25 * 否定极性一致性
      + 0.15 * 数字单位一致性
```

- 词项覆盖使用片段集合上的 IDF 加权，降低“调整”“标准”等通用词的影响。
- 否定极性识别“无需、不得、未、没有、不能、禁止”等否定表达，并忽略“是否”“不同”“不再”等非断言性片段。
- 数字单位提取金额、百分比、工作日、天、小时等，归一化“万元”等量纲；同类数字不同值或单位冲突判为矛盾。
- `存在矛盾` 优先于其他等级；否则 `score >= 0.78` 且覆盖度 `>= 0.80` 为强支持，`score >= 0.48` 为部分支持，其余为不支持。
- 多引用陈述只要有任一引用强支持，则陈述级为强支持；否则依次回退到部分支持、存在矛盾、不支持。
- 可信答案保留强支持陈述；部分支持陈述追加“（仅部分证据支持，需人工复核）”；不支持、矛盾和无引用陈述被移除。

## 业务错误码

| 错误码 | 含义 |
| --- | --- |
| `E_NO_QUERY` | 查询为空或仅含空白字符；或指定 `--query-id` 不存在 |
| `E_MISSING_CITATION` | 整份答案草稿没有任何显式引用标记 |
| `E_UNKNOWN_FRAGMENT` | 引用标识不在片段索引中 |
| `E_EMPTY_ANSWER` | 草稿为空或仅含空白字符 |
| `E_MISSING_DRAFT` | 查询没有对应草稿 |
| `E_INVALID_JSON` | 输入文件不是合法 JSON |
| `E_INPUT` | 输入文件无法读取 |
| `E_INVALID_INDEX` | 片段索引结构无效 |
| `E_INVALID_QUERY` | 查询记录结构无效 |
| `E_INVALID_DRAFT` | 草稿记录结构无效 |
| `E_NO_QUERIES` | 查询清单为空 |
| `E_OUTPUT` | 报告无法写入 |

单条无引用陈述不会让整条查询失败，而是进入 `unsupported_or_weak_statements`；如果整份草稿完全没有任何引用标记，则返回 `E_MISSING_CITATION`。

## CLI 选项

```text
--fragments, --index       片段索引路径
--queries, --questions     查询清单路径
--drafts, --answers        答案草稿路径
--output, --out, --report  报告输出路径
--batch                    批处理全部查询，单条错误隔离
--query-id ID              仅处理指定查询
--quiet                    不输出成功摘要
```

非批处理模式只处理第一条查询（或 `--query-id` 指定查询），查询失败时进程退出码为 `1`。批处理模式只要报告成功写出即退出 `0`，单条失败通过 stderr 和报告呈现；输入/输出级错误退出 `2`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖四类意图、至少三条改写、引用拆分、否定与数字单位矛盾、多引用错配、无依据清单、可信答案、标准证据召回率、批处理错误隔离和 CLI 报告生成。

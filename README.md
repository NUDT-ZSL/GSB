# 公共档案馆开放审核服务

本服务在本机离线运行，面向到期档案开放前的章节划分、敏感条目识别、逐章开放意见和人工裁定复核。中文分词与词性使用 `jieba`，依存句法使用可解释、确定性的本机规则分析器；主题统计使用 NumPy；所有版本、逐句结构、边界依据、敏感证据和裁定保存在 SQLite。

## 运行

```bash
python3 -m pip install -r requirements.txt
python3 run_server.py
```

默认监听 `127.0.0.1:8000`，接口文档位于 `http://127.0.0.1:8000/docs`。可通过环境变量覆盖：

```bash
ARCHIVE_HOST=127.0.0.1 ARCHIVE_PORT=8000 \
ARCHIVE_DB_PATH=/absolute/path/archive_review.db python3 run_server.py
```

SQLite 文件默认是 `data/archive_review.db`，使用 Python 标准库 `sqlite3` 创建，不依赖数据库服务器。服务不下载模型，也不调用外部接口。

## 样本与代码分离

- 处理代码：`app/`
- 输入样本：`sample_data/cases/case_a_input.json`
- 独立人工标注：`sample_data/annotations/case_a_annotation.json`

样本覆盖：

- 主题缓慢渐变与局部窗口差异；
- 单段多主题（`p4`、`p9`）；
- 跨段代称链（`p7` 的“上述办法”“该决定”承接 `p6`）；
- 否定语境（`p5`、`p9`）；
- 多义词及引述干扰（`p9` 的“处分”误写说明）。

人工标注只用于校验，不进入边界或敏感识别逻辑。分析器只通过请求中的 `annotation` 字段计算独立指标。

## 快速验收

```bash
python3 scripts/run_acceptance.py
python3 -m pytest -q
```

也可通过 HTTP 运行样本：

```bash
curl -s -X POST http://127.0.0.1:8000/api/samples/case_a/review | python3 -m json.tool
```

## 主要接口

| 接口 | 用途 |
| --- | --- |
| `POST /api/reviews` | 提交卷宗、目录条目、正文、主题词表、敏感词/规则及可选标注 |
| `POST /api/cases/{case_id}/review` | 同上，路径卷宗号须与请求一致 |
| `POST /api/samples/{sample_id}/review` | 读取分离存放的样本与标注并审核 |
| `GET /api/cases/{case_id}/versions` | 版本列表及当前版本 |
| `GET /api/cases/{case_id}/versions/{version_no}` | 指定版本完整结果；传 `current` 取当前版本 |
| `GET /api/cases/{case_id}/versions/{version_no}/chapters` | 确认章节与逐章意见 |
| `GET /api/cases/{case_id}/versions/{version_no}/chapters/{chapter_id}` | 单章主题、边界、敏感项与复核项 |
| `GET /api/cases/{case_id}/versions/{version_no}/boundaries` | 全部相邻段差异、确认/否决及依据 |
| `GET /api/cases/{case_id}/versions/{version_no}/sensitive-items` | 敏感条目；支持 `confirmed_only`、`status`、`chapter_id` |
| `GET /api/cases/{case_id}/versions/{version_no}/review-queue` | 低置信复核清单 |
| `GET /api/cases/{case_id}/versions/{version_no}/opinions` | 逐章开放审核意见 |
| `GET /api/cases/{case_id}/versions/{version_no}/sentences` | 按段或句查询分词、词性、头词和依存关系 |
| `POST /api/cases/{case_id}/versions/{version_no}/rulings` | 提交裁定，生成并返回新版本 |
| `POST /api/cases/{case_id}/versions/{version_no}/recompute` | 以裁定触发受影响章节重算的别名接口 |
| `POST /api/cases/{case_id}/versions/{version_no}/rerun` | 用该版本的输入快照重跑，产生新机器版本 |
| `GET /api/cases/{case_id}/versions/{version_no}/trace` | 回看某段/某句的边界依据、敏感证据与裁定 |
| `GET /api/cases/{case_id}/versions/{version_no}/evaluation` | 与独立人工标注计算边界命中率、敏感召回率 |

## 提交格式

最小请求示例：

```json
{
  "case_id": "ARCH-001",
  "title": "示例卷宗",
  "paragraphs": [
    {"paragraph_id": "p1", "text": "第一段正文。第二句正文。"},
    {"paragraph_id": "p2", "sentences": ["已分句文本一。", "已分句文本二。"]}
  ],
  "catalog_entries": [
    {"entry_id": "cat-1", "title": "目录题名", "subject_terms": ["机构沿革"]}
  ],
  "topic_lexicon": [
    {"term": "机构", "topic": "机构沿革", "aliases": ["内设机构"], "weight": 1.0}
  ],
  "sensitive_words": [
    {"term": "通报", "category": "人事处分", "severity": "medium"}
  ],
  "sensitive_rules": [
    {
      "rule_id": "R-1",
      "name": "处分通报组合",
      "trigger_terms": ["通报", "处分"],
      "categories": ["人事处分"],
      "required_roles": {"subject": ["person"], "reason": ["event"]},
      "severity": "high",
      "desensitization": "遮盖姓名、事由和文号。"
    }
  ],
  "annotation": {
    "boundary_indices": [0],
    "sensitive_entries": [
      {"sentence_id": "p1-s1", "category": "人事处分"}
    ]
  }
}
```

`paragraphs[].sentences` 和 `paragraphs[].text` 二选一。文本会自动按中文句末标点分句；已分句输入保持原有顺序。主题词表、敏感词和规则均支持字符串的简写形式。

## 判定链

1. 每个句子输出 `tokens` 和 `dependencies`。每个词含原形、词性、语义类型、主题/敏感词命中、`head_position`、`relation`。位置均为句内 0 起始下标，根节点 `head_position=-1`。未登录主题词/敏感词规则的内容词标记为 `is_oov: true`，并保留 `original_form` 与 `oov_marker`。
2. 每个段落输出固定长度句窗的 `score_curve`。分数综合主题词密度、指代链延续和密度骤降惩罚；段落还输出首尾主题向量、内部主题偏移和混段候选位置。
3. 每个相邻段输出 `topic_diff`、`edge_topic_diff`、`aggregate_topic_diff`、词汇重合度、跨段依存连接强度和共享词。确认、否决、待复核三类均有具体理由。低重合但强依存承接时不切分。
4. 敏感识别按敏感词命中叠加依存论元。规则可要求 `subject`、`object`、`person`、`organization`、`reason`、`event`、`penalty`、`document` 等角色。否定、被动转述、引述/误写和多义使用分别记录。
5. 阈值附近的主题差异、混段、否定语境和论元不足进入 `review_queue`，并给出候选边界或候选敏感类别。
6. 每次审核、重跑或裁定都写入新版本。`cases.current_version_no` 只指向最新版本；显式查询旧版本号仍可回看，但任何默认查询只返回当前版本，避免覆盖旧结论后误用。

## 裁定格式

```json
{
  "reviewer": "审核员甲",
  "note": "结合原卷复核",
  "rulings": [
    {
      "target_type": "boundary",
      "target_id": "boundary-p4",
      "decision": "confirm",
      "reason": "人事处分主题已稳定形成"
    },
    {
      "target_type": "sensitive",
      "target_id": "sens-...",
      "decision": "not_sensitive",
      "reason": "否定语境"
    }
  ]
}
```

提交裁定会创建一个 `kind=adjudicated` 的新版本，旧版本保持原样。新版本返回 `affected_chapter_ids`，并重算章节、敏感分级、逐章意见和标注指标。

## 离线与确定性

分析器不使用随机数、远程模型或时钟参与判定。相同输入与相同阈值得到相同的 `result_fingerprint`；版本号、创建时间和裁定历史属于版本元数据，不进入该指纹。规则式依存分析适合本机无网络环境并可逐条解释，但不宣称等同于统计句法模型；在专业档案的复杂长句上，低置信队列会要求人工裁定。

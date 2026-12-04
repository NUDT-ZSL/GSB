# 离线选课召回与冲突排序工作台

本项目面向 Linux/WSL Ubuntu 下的离线教务工作台，只使用 Python 3 标准库。
它读取课程目录、先修关系、容量、学生已修记录、选课请求和人工标注适配样本，
输出个性化候选排序、三路召回依据、冲突标记、覆盖缺口与业务错误码。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-830

# 1. 生成固定种子样本（默认 60 门课、24 条请求）
python3 -m course_workbench generate \
  --output-dir samples \
  --seed 20261204 \
  --course-count 60 \
  --prereq-depth 4 \
  --capacity-tight-ratio 0.2 \
  --request-count 24

# 2. 读取样本并生成全部报告
python3 -m course_workbench run \
  --samples-dir samples \
  --output-dir output

# 或者一次完成生成与运行
python3 -m course_workbench demo \
  --samples-dir samples \
  --output-dir output \
  --seed 20261204 \
  --course-count 60 \
  --prereq-depth 4 \
  --capacity-tight-ratio 0.2 \
  --request-count 24

# 3. 标准库测试
python3 -m unittest discover -s tests -v
```

`run` 也支持 `--regenerate`（先按参数重新生成样本）和
`--generate-if-missing`（样本目录不存在时自动生成）。

入口还可使用 `python3 main.py ...`、`python3 course_workbench.py ...` 或
`python3 -m course_workbench ...`，三者行为相同。

## 输入文件

默认样本目录如下：

```text
samples/
  courses.json          课程目录、教师、时段、学分、容量
  prerequisites.json    先修组；一组内任选一门即满足
  completed.json        学生已修记录
  requests.json         请求文本与学生号
  labels.json           人工标注的学生-课程适配等级
  manifest.json         固定种子与生成参数
```

### `courses.json`

```json
[
  {
    "course_id": "AI102",
    "name": "机器学习导论",
    "description": "聚焦机器学习方向……",
    "teacher": "张伟老师",
    "schedule": [
      {"day": "周二", "start": "10:00", "end": "11:40", "period": "上午"}
    ],
    "credits": 3,
    "capacity": 30,
    "enrolled": 21,
    "category": "人工智能",
    "primary_concept": "机器学习",
    "keywords": ["机器学习", "统计学习", "模型训练"],
    "aliases": ["ML入门"],
    "equivalent_courses": ["AI106"],
    "level": 2
  }
]
```

必填字段为 `course_id`、`name`、`description`、`teacher`、`schedule`、
`credits`、`capacity`、`enrolled`。缺字段课程会被隔离并记录业务码 `1002`，
其余课程继续处理。

### `prerequisites.json`

先修关系按“组”表达；同一组内任一选项满足即可，多组则全部满足：

```json
[
  {
    "course_id": "AI103",
    "requirements": [
      {
        "group_id": "AI103-G1",
        "kind": "any_of",
        "options": ["AI102", "AI106"],
        "note": "机器学习导论或等价课程"
      }
    ]
  }
]
```

加载器也兼容顶层对象映射、单条边记录和 `any_of`/`options` 简写。
若图中存在环，环内课程会从召回目录隔离并记录 `1003`，无环课程与请求继续处理。

### `completed.json` 与 `requests.json`

```json
[
  {"student_id": "S001", "completed_courses": ["DS101", "DS102"]}
]
```

```json
[
  {
    "request_id": "R001",
    "student_id": "S001",
    "text": "对机器学习感兴趣，想学深度学习；周二上午有空，总学分不超过 9 分；已修 DS101。",
    "completed_courses": ["DS101"]
  }
]
```

`requests.json` 中的 `completed_courses` 会与 `completed.json` 合并。
请求文本为空时返回业务码 `1001` 并隔离该请求，其余请求继续处理。

### `labels.json`

等级 `1~4` 表示人工适配判断，默认 `>=2` 视为相关：

```json
[
  {
    "request_id": "R001",
    "student_id": "S001",
    "target_course": "AI103",
    "grades": {"AI103": 4, "AI102": 3, "AI104": 2},
    "relevant_courses": ["AI102", "AI103", "AI104"],
    "notes": "目标课与同兴趣可修课程"
  }
]
```

也兼容“请求号 -> 课程列表/等级映射”的简写。评估输出包括
`Precision@k`、`Recall@k`、`NDCG@k`、`MRR` 和 top-k 命中率。

## 输出文件

运行后写入指定输出目录：

| 文件 | 内容 |
|---|---|
| `candidate_rankings.json` | 每条请求的结构化查询、三路召回、合并候选、分项得分、冲突和覆盖结果 |
| `queries.json` | 独立的查询对象与约束清单 |
| `coverage_gaps.json` | 逐请求需求要素、已覆盖要素和未覆盖缺口 |
| `recall_conflict_report.json` | 逐请求、逐候选列出召回来源、命中词项/关系路径、冲突原因和处置方式 |
| `recall_conflict_report.md` | 可直接人工复核的中文报告 |
| `evaluation.json` | 标注样本上的逐请求与整体排序质量 |
| `business_errors.json` | 业务错误码、隔离范围、退出码映射 |
| `candidate_rankings.csv` | 候选排序与分项分数表格 |
| `coverage_gaps.csv` | 覆盖要素明细表格 |
| `run_manifest.json` | 参数、输入哈希、输出哈希、计数和确定性说明 |

每个候选都保留：

- `route_sources`: `text` / `prereq` / `time` 中实际召入的来源。
- `route_evidence`: 文本命中词项与字段、先修关系路径、教师/时段桶。
- `route_contributions`: 三路固定权重、各路归一化分和加权贡献。
- `score_breakdown`: 个性化偏好、先修满足度、容量余量、召回分和冲突罚分。
- `conflicts` / `conflict_disposition`: 冲突类型和原因；冲突候选只降级，
  `downgraded_not_filtered` 不会从列表中消失。

## 召回与排序

单路截断上限与课程目录规模相关：

```text
limit = max(min_route_limit,
            min(max_route_limit,
                ceil(sqrt(catalog_size) * route_limit_factor)))
```

默认 `factor=2.0`、`min=5`、`max=40`。每路记录 `matched_count`、
`selected_count` 和 `truncated_count`。

- 文本路：课程名、别名、简介、关键词、分类/概念的倒排索引。
- 先修路：目标课程、等价替代课程，以及已修课程可解锁的后续课程；
  先修满足度递归检查整条先修链，而不只检查直接前置课。
- 时段路：教师桶、星期桶、上午/下午/晚上桶和时间桶；明确避开的时段不召回，
  其他路线召入的冲突课程仍会被标记。

默认融合权重：

```text
route = 0.45 * text + 0.30 * prereq + 0.25 * time
preference = 0.45 * interest + 0.20 * target + 0.15 * time
           + 0.10 * credit + 0.10 * teacher
final = 0.42 * preference + 0.28 * prerequisite_fit
      + 0.13 * capacity_fit + 0.17 * route
      - conflict_penalty
```

冲突罚分：未满足先修 `0.42`、容量满 `0.45`、时段冲突 `0.12`、
学分超限 `0.08`、已修课程 `0.35`。排序以 `final_score` 降序、课程号升序
作为稳定打破平局规则。

## 确定性

- 样本由固定种子生成；相同参数产生字节一致的数据文件。
- 所有索引遍历、候选排序和报告列表都有显式稳定排序。
- 输出中不使用时间戳；相同输入、相同参数重复运行得到相同候选排序。
- `run_manifest.json` 记录每个输入和输出文件的 SHA-256，便于逐请求复核。

## 业务错误码

JSON 中保存完整整数业务码；CLI 退出码采用便于 Unix 观察的小整数映射：

| 业务码 | 名称 | 场景 | CLI 退出码 |
|---:|---|---|---:|
| 1001 | `EMPTY_REQUEST` | 请求文本为空，隔离该请求 | 10 |
| 1002 | `COURSE_MISSING_FIELD` | 课程缺必填字段，隔离该课程 | 11 |
| 1003 | `PREREQUISITE_CYCLE` | 先修成环，隔离环内课程 | 12 |
| 1004 | `DUPLICATE_COURSE_ID` | 课程号重复，隔离后出现记录 | 13 |
| 1005 | `REQUEST_MISSING_FIELD` | 请求对象字段缺失/重复，隔离该请求 | 14 |
| 1006 | `INVALID_JSON` | 输入 JSON/编码/文件整体不可用 | 15 |

存在多类错误时 CLI 返回 `20`；整体输入不可用时返回 `30`。
发生可隔离错误时仍会照常写出排序与报告，错误详情见
`business_errors.json` 和 `run_manifest.json`。

## 代码结构

```text
course_workbench/
  generator.py    固定种子目录/先修/容量/请求/标注生成器
  loader.py       字段校验、先修图、环检测和输入归一化
  parser.py       请求文本解析与约束清单
  indexes.py      文本倒排、先修关系、教师时段三路索引
  engine.py       分路截断、合并、冲突校验、排序与覆盖缺口
  evaluation.py   标注评估指标
  reporting.py    JSON/CSV/Markdown 报告
  pipeline.py     端到端编排
  cli.py          命令行入口
tests/
  test_workbench.py
```

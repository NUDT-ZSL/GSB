# 二手房文本房产知识图谱流水线

这是一个只使用 Python 标准库的离线示例工程。它从固定数据目录读取二手房挂牌描述、成交记录、实体词典、实体类型表、关系模式和人工标注，输出实体、别名归一、文本级关系、聚合三元组、知识图谱、冲突、缺失告警及评估报告。

## 快速运行

环境要求：Python 3.10 及以上，无第三方依赖。

```bash
python3 main.py
python3 -m unittest discover -s tests -v
```

默认从 `data/` 读取数据，并将 7 个结果文件写入 `output/`。也可以指定其他输出目录：

```bash
python3 main.py --output-dir /tmp/realestate-output
```

为验证输入顺序不影响结果，可模拟倒序或乱序读取：

```bash
python3 main.py --output-dir /tmp/rkg-reverse --order reverse
python3 main.py --output-dir /tmp/rkg-shuffle --order shuffle --seed 2026
```

流水线最终始终按 `text_id` 和固定字段排序，因此三个目录中的输出文件应逐字节一致。

## 固定数据

| 文件 | 作用 |
| --- | --- |
| `data/texts.jsonl` | 11 条人工编写的挂牌/成交样本文本，含别名、分区、冲突、缺失和重复内容 |
| `data/entity_dictionary.json` | 小区、地铁站点、地铁线路、学校的规范名、别名和规范标识 |
| `data/entity_types.json` | 实体类型、中文标签、标识前缀及必选类型 |
| `data/relation_patterns.json` | 位置、隶属、价格、学区的关系方向、触发模板、依存路径模板和置信度参数 |
| `data/config.json` | 输入路径、小区修饰后缀、总价冲突阈值等规则 |
| `data/annotations.json` | 人工标注的 67 个实体区间和 45 个文本级关系 |

样本文本覆盖以下验收场景：

- `阳光花园北区`、`阳光花园小区`、`阳光花园(北区)`、`阳光花园（东区）` 均归一为 `CMT001 / 阳光花园`，依据分别是修饰后缀和词典别名。
- `碧水湾二期`、`翠湖天地三期` 等分期名归一为基础小区。
- 词典未覆盖的 `星河名苑`、`云栖雅苑` 保留 `UNK_CMT_*` 独立标识，并标记 `pending_review`。
- `两居`、`两室一厅` 是户型实体；`89 平`、`105 平` 是面积片段，不会被并入户型实体。
- 总价、单价和价格区间分别识别；`T007` 的 `310-330 万` 作为一个价格区间实体。
- `T008` 与 `T001` 内容完全相同，用于检验重复文本不重复累加边来源数。
- `T005` 无价格和学区，`T006` 无学区，`T011` 价格待定，均输出显式缺失标记。

## 输出文件

运行后 `output/` 包含：

| 文件 | 内容 |
| --- | --- |
| `entities.json` | 每个实体提及的 `text_id/type/entity_id/start/end/text`，以及小区别名消歧依据 |
| `triples.json` | 按规范实体标识聚合的三元组、来源文本、置信度和分项依据 |
| `knowledge_graph.json` | 节点、边和汇总统计；边与聚合三元组一致 |
| `conflicts.json` | 学区冲突和总价冲突，包含冲突双方文本编号、取值、证据和阈值 |
| `warnings.json` | 未登录小区、缺失学区、缺失价格、小区未识别等告警 |
| `partial_extractions.json` | 按文本/小区输出的部分抽取结果；缺失字段为 `status=missing`、`values=[]` |
| `evaluation.json` | 实体和关系总体/分类型 P/R/F1、别名准确率及错配位置 |

样例运行摘要：

```text
67 个实体提及
45 个文本级关系
25 条聚合三元组/图谱边
4 项冲突（1 项学区冲突，3 项总价冲突）
6 条告警
实体与关系 P/R/F1 = 1.0（以 data/annotations.json 为准）
```

## 实现规则

### 实体识别与区间

- 词典条目按最长匹配优先，并与价格、户型模式共同做区间竞争，重叠时保留更长且优先级更高的区间。
- 价格必须有货币单位（`元`、`万`、`万元`），支持 `元/平`、`元/平方米` 和区间表达，避免把面积 `89 平` 识别成价格。
- 户型只匹配 `两居`、`三居室`、`两室一厅`、`2室1厅` 等模式，不包含面积。
- 除业务要求的五类实体外，增加了辅助类型 `地铁线路`，用于形成“站点—隶属—线路”关系。

### 小区别名归一

1. 规范名或词典别名直接命中：输出 `dictionary_canonical` 或 `dictionary_alias`。
2. 基础名命中词典且后接 `北区/东区/一期/二期/A区` 等修饰后缀：归并到基础小区，输出 `modifier_suffix`，并保留原始完整片段。
3. 词典未覆盖的小区：生成内容指纹型独立标识 `UNK_CMT_*`，状态为 `pending_review`，不会自动并入任何已知小区。

`entities.json` 的 `alias_normalizations` 和实体自身的 `normalization` 字段均给出规范标识、匹配方法、后缀和消歧依据。

### 关系与置信度

关系端点全部使用实体标识，不使用自由文本：

- `地铁站点 —位置→ 小区`
- `地铁站点 —隶属→ 地铁线路`
- `小区 —价格→ 价格`
- `小区 —学区→ 学区学校`

关系模板由 `data/relation_patterns.json` 提供。当前实现是基于句界、实体邻接、触发词和句内路径锚点的确定性浅层依存路径，不依赖第三方 NLP 模型；`dependency_path` 会写入每个关系结果，便于复核。

聚合三元组的置信度：

```text
confidence =
    0.45 * dictionary_hit
  + 0.35 * template_completeness
  + 0.20 * source_support
```

- `dictionary_hit`：每个唯一内容来源中，两个端点的词法命中分均值。规范名、别名、后缀归一、模式识别和未登录名称分别使用不同分值。
- `template_completeness`：每个唯一内容来源选择完整度最高的模板，再取均值。
- `source_support`：`min(1, 唯一内容来源数 / 3)`。
- `confidence_breakdown` 同时输出各项分数、端点观察值、模板观察值、来源数、权重和公式。

### 重复内容与稳定排序

- 输入按 `text_id` 排序，实体按 `(text_id, start, end, type, entity_id)` 排序。
- 三元组按关系模式顺序、主体标识、客体标识排序；冲突、告警和错配也使用固定排序键。
- 文本去除空白后计算 SHA-1 内容指纹。`source_count` 只统计唯一内容指纹；`source_text_ids` 保存每个内容的代表文本编号，`observed_text_ids` 保存全部观察文本编号，`duplicate_content_text_ids` 明确列出未重复计数的重复文本。
- 同一 `text_id` 的完全相同重复行按幂等处理；同一 `text_id` 对应不同内容会直接报错，避免静默覆盖。

### 冲突规则

- 学区冲突：同一规范小区在不同唯一内容来源中对应不同学校标识。
- 总价冲突：只比较 `price_kind=total` 的价格。点和区间统一成金额区间；区间重叠视为不冲突。无重叠时：

```text
relative_difference = gap / min(lower_max, upper_min)
```

当相对差超过 `0.15` 时输出冲突。每条冲突都包含双方取值、规范实体标识、代表文本编号、观察文本编号和原文证据。

### 缺失与未登录信息

- 每个“文本 × 规范小区”都生成一条部分抽取记录。
- 未找到学区或价格关系时，不删除字段、不补默认值，而是输出：
  - 关系字段 `status=missing`
  - `values=[]`
  - `missing_fields` 包含中文字段名
  - `warnings.json` 输出 `MISSING_SCHOOL` 或 `MISSING_PRICE`
  - `default_fill_applied=false`
- 未登录小区额外输出 `UNKNOWN_COMMUNITY` 告警和 `pending_review` 状态。
- 若整条文本没有任何小区实体，输出 `COMMUNITY_NOT_RECOGNIZED` 和一条以 `community_id=null` 表示的部分抽取记录。

### 评估

- 实体匹配键：`(text_id, start, end, type)`。
- 关系匹配键：`(text_id, predicate, subject_id, object_id)`。
- 分别汇总总体和每个实体类型、关系类型的精确率、召回率、F1、TP、FP、FN。
- 别名归一额外按标注小区的规范标识计算准确率。
- `mismatches` 给出漏识别、误识别、关系误报和漏报的文本编号、区间、实体/关系端点和原文片段。

## 目录结构

```text
main.py                     # 固定入口
realestate_kg/
  config.py                 # 数据读取、排序和重复输入处理
  entities.py               # 五类实体、价格/户型模式、别名归一
  relations.py              # 四类关系及文本级关系实例
  graph.py                  # 聚合三元组、置信度和知识图谱
  conflicts.py              # 学区/总价冲突检测
  quality.py                # 缺失、未登录和部分抽取结果
  evaluation.py             # P/R/F1、别名准确率和错配明细
  pipeline.py               # 端到端编排和输出
data/                       # 样本、词典、类型表、关系模板、标注
output/                     # 默认生成结果
tests/test_pipeline.py      # 9 项端到端与稳定性测试
```

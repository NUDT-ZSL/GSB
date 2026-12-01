# 离线 UI 组件多路检索服务

本项目在本地从零构造了 12 类、240 个有效 UI 组件的确定性设计库，并实现文本、视觉、布局三路召回、统一候选去重、动态权重相关性重排、逐路证据、离线 Top-k/NDCG 评价和批量错误隔离。运行只依赖 Python 3 与 NumPy，不依赖 PIL/OpenCV、数据库、模型服务或网络。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 -m component_retrieval.cli generate --data-root data
python3 -m component_retrieval.cli evaluate --data-root data --k 10 \
  --output artifacts/evaluation_report.json \
  --markdown artifacts/evaluation_report.md
python3 -m component_retrieval.cli search --data-root data \
  --text "带副标题的蓝色圆角卡片，横向排列" --top-k 5
python3 -m unittest discover -s tests -v
```

也可安装为命令：`pip install -e .` 后使用 `component-retrieval ...`。

## 交付内容

- `component_retrieval/`：服务、解析器、三类索引、重排、评价与 CLI。
- `data/components.jsonl`：242 条组件记录，其中 240 条有效记录；另含缺字段、空版式两条故障样本。
- `data/thumbnails/`：240 张纯 NumPy 生成并编码的离线 PNG 缩略图。
- `data/layouts/`：240 个相对坐标版式文件及 1 个空版式故障文件。
- `data/screenshots/`：截图查询及坏 PNG 样本。
- `data/queries.json`：17 条有效查询、5 条错误查询；每条含 0–3 级人工相关性。
- `artifacts/evaluation_report.json`：完整逐条指标、来源分布、失败分类、Top-1 分数分解。
- `artifacts/evaluation_report.md`：便于运营查看的汇总与逐条对比。
- `artifacts/batch_results.json`：22 条批量结果与 5 条逐条错误码、组件装载错误。
- `tests/`：20 项单元与集成测试。

当前样本的 Top-10 评价结果：

| 模式 | Hit Rate | Mean NDCG | MRR |
|---|---:|---:|---:|
| 三路融合 | 1.0000 | 0.9283 | 1.0000 |
| 仅文本单路 | 0.9412 | 0.9012 | 0.9412 |
| 融合增益 | +0.0588 | +0.0271 | +0.0588 |

5 条错误查询均被逐条返回错误码，不中断整批；其余 17 条继续完成评价。纯截图 `q04_visual_only` 在文本单路下为 `NO_RESULTS`，融合后命中，是整体增益的主要来源。

## 查询解析

`parse_query` 将自然语言拆成以下结构化字段：

- `component_type`：卡片、按钮、列表项、横幅、弹窗、表单、表格、标签页、菜单、提示条、头像、徽标。
- `rounded`：圆角/直角/胶囊。
- `subtitle`：带副标题/无副标题。
- `orientation`：横向/纵向、左右/上下。
- `primary_color`：蓝、红、绿、橙、紫、青、黄、黑、白。
- `screenshot`：可选截图引用。
- `layout`：可选显式相对坐标框序列。
- `screenshot_constraints`：截图查询可携带的截图侧约束元数据。
- `layout_target`：由类型和方向生成的规范版式意图；显式 `layout` 优先。

同时有文本和截图时，按字段合并约束。文本显式值与截图值不同即生成冲突记录：

```json
{
  "field": "primary_color",
  "text_value": "red",
  "screenshot_value": "blue",
  "winner": "text",
  "preserved_overridden_screenshot_constraint": "blue"
}
```

冲突时文本约束进入 `effective_constraints`，截图原值保留；视觉权重置零，重排走 `degraded_conflict_text_authoritative`，保留文本、布局、约束和热度特征。离线环境不做 OCR/视觉语义识别，截图侧的方向等语义由查询集的 `screenshot_constraints` 适配层提供；缩略图像素本身仍独立进入视觉召回。

## 文本索引

`TextIndex` 对名称、标签、说明分别赋权 `3.0 / 2.4 / 1.2`，使用 IDF、词频饱和和字段权重计分。查询同时执行两种中文切分：

- 按字：召回更宽，可覆盖命名差异和部分错字，但“卡”“标”等常用单字会扩大弱相关候选集合。
- 按二元组：连续短语精度更高，利于“圆角”“横向排列”“副标题”等标签；字序错位、未登录词会漏召回。

最终文本分将按字与二元组分数融合（`0.40 * char + 0.70 * bigram`，封顶 1）。响应中的 `mode_stats` 分别输出两种查询词、命中词、未命中词、候选数与召回差异说明。

未登录词不会直接丢弃。实现会先在短分句中排除已能精确命中的标签，再对剩余片段做标签/名称的近似窗口匹配，并以 `unknown_query_term_fuzzy_tag` 证据返回近似标签。例如“副标提、园角、蓝”可以近似到“副标题、圆角、蓝色”。近似项权重低于精确项，不会伪装成精确命中。

## 视觉索引

PNG 编解码完全由 `zlib + struct + NumPy` 实现，支持 8-bit 灰度/RGB/RGBA 及 PNG filter 0–4。缩略图与截图统一双线性缩放到 `64x48`，再按 `3x4` 网格统计：

- 每个网格单元 `4x4x4=64` 维联合 RGB 直方图；
- 每个网格单元 1 维平均边缘密度；
- 共 `12 * (64 + 1) = 780` 维，整体 L2 归一化，用余弦相似度。

缩放与网格影响：

- 固定尺寸双线性缩放抹平源图尺寸差异，并减轻最近邻缩放造成的圆角与文字块锯齿；代价是细边缘略被柔化。
- 网格越细，空间与版式区分越强；但截图裁剪、1–2 px 平移或抗锯齿差异会更敏感。当前 `3x4` 网格在色块位置和稳定性之间折中。
- 单个网格直方图独立归一化，使大面积纯色不会仅凭面积支配整张签名；边缘密度补充色块无法表达的纹理/文字区域信息。

## 布局索引

组件版式是相对 `[x, y, w, h]` 框。索引先按元素面积降序排列，再：

1. 减去所有元素联合外接框中心，使整体平移不改变距离；
2. 除以联合外框跨度，使轻微整体缩放基本不改变距离；
3. 对齐同一面积序位的元素，比较中心偏移、相对宽高、面积差与角色族差异。

距离项权重：位置 `0.46`、尺寸 `0.30`、面积 `0.14`、角色族不匹配 `0.35`；相似度为 `exp(-2.4 * distance)`。测试中“左图标右文字”与“上图标下文字”的距离显著更大，而整体平移的同一布局距离接近 0。响应包含规范化目标/候选顺序、距离、截断和完整距离定义。

## 多路召回、去重与重排

每路召回上限随组件库规模变化：

```text
limit = max(8, min(60, ceil(coefficient * sqrt(library_size))))
text   coefficient = 2.3
vision coefficient = 2.0
layout coefficient = 1.8
```

240 个有效组件时为文本 36、视觉 31、布局 28。响应 `recall.per_route[].cutoff` 明确给出公式、系数、库规模与最终截断值；`merged_candidates` 保留每个组件的 `sources` 和逐路分数。同一组件标识只进入统一候选集一次，`duplicate_contributions_merged` 记录被合并的重复路贡献。

重排使用统一五维特征：

```text
text_match
visual_similarity
layout_similarity
constraint_satisfaction
popularity
```

基础权重按查询类型动态选择，并在视觉路关闭/冲突/无截图时移除视觉权重后重新归一化：

| 查询类型 | text | vision | layout | constraint | heat |
|---|---:|---:|---:|---:|---:|
| text | 0.66 | 0 | 0.14 | 0.17 | 0.03 |
| text_layout | 0.55 | 0 | 0.22 | 0.20 | 0.03 |
| text_visual | 0.35 | 0.25 | 0.10 | 0.25 | 0.05 |
| visual | 0 | 0.63 | 0.10 | 0.20 | 0.07 |

约束满足度为字段重要度加权分数。显式 `component_type` 是硬门槛：类型不符时约束分为 0，其余修饰仍保留软匹配信息。视觉关闭、冲突、仅文本基线等场景均不会整体失效，并输出 `fallback_path`、`fallbacks`、权重变化原因。

每个 Top-k 结果包含：

- `score` 与 `score_decomposition`：五项原始值、权重、加权贡献和约束逐字段命中/违反详情；
- `evidence.participating_routes`：参与路；
- 各路的 `rank`、`cutoff`、原始分数和具体证据；
- 未参与路的原因 `not_recalled_by_route_cutoff`。

## 离线评价与错误边界

`evaluate_comparison` 同时跑三路融合和仅文本基线，输出：

- `top_k_hit_rate`：Top-k 是否至少命中一个正相关组件；
- `mean_ndcg`：使用 `2^grade - 1` 增益的 graded NDCG；
- `mean_reciprocal_rank`；
- 逐条查询的融合/文本命中、NDCG、失败分类；
- 逐条 `recall_source_distribution`：各路候选数、候选占比、Top-k 参与数与占比；
- 聚合 `failure_reason_counts` 与每条 Top-1 的五维分数分解。

失败分类包括 `NO_RESULTS`、`RECALL_MISS`、`RERANK_MISS`、`TOP1_MISS`、`DEGRADED_CONFLICT_MISS`、`DEGRADED_VISION_OFF_MISS`、`INPUT_ERROR`。

业务错误码：

| 错误码 | 场景 |
|---|---|
| `E_EMPTY_QUERY` | 文本与截图都为空 |
| `E_QUERY_INVALID` | 查询结构、字段类型或 `top_k` 非法 |
| `E_SCREENSHOT_NOT_FOUND` | 截图路径不存在 |
| `E_SCREENSHOT_DECODE` | PNG 签名/数据块/解码失败 |
| `E_COMPONENT_INVALID` | 组件缺必需字段、重复 ID、缩略图或版式文件错误 |
| `E_EMPTY_LAYOUT` | 版式元素列表为空 |
| `E_LAYOUT_INVALID` | 相对坐标越界、宽高非正或非数值 |
| `E_INDEX_EMPTY` | 无有效组件可检索 |
| `E_UNSUPPORTED_ROUTE` | 未知召回路径或未启用任何路径 |

每个错误响应包含 `code`、中文 `message`、`trace_id`、`retryable` 和 `details`。批量运行按查询 ID/批序号追溯；坏组件在装载阶段跳过并记录行号，坏查询在结果中单独返回，其余查询继续。

## 主要模块

| 模块 | 职责 |
|---|---|
| `query_parser.py` | 中文意图解析、截图约束合并与冲突标记 |
| `text_index.py` | 三字段倒排索引、按字/二元组、近似标签 |
| `pngio.py` | 纯 NumPy/zlib PNG 编解码 |
| `imageops.py` | 双线性缩放、780 维视觉签名、余弦相似度 |
| `layout_index.py` | 面积排序、平移/缩放容忍布局距离 |
| `service.py` | 装载校验、三路召回、去重、动态权重重排、批量错误隔离 |
| `evaluation.py` | Hit Rate、NDCG、MRR、来源分布、失败分类、双模式对比 |
| `dataset.py` | 确定性组件库、版式、缩略图、截图和查询生成 |
| `cli.py` | generate/search/batch/validate/evaluate 命令 |

## 已知边界

- 查询解析是可解释规则系统，面向当前离线设计体系词汇；新增类型/同义词需扩展词典。
- 视觉路径只做颜色、边缘与网格相似度，不做 OCR 或组件语义分类。
- 截图方向约束依赖查询集附带元数据；文本与截图的冲突处理、视觉召回与融合仍独立完整。
- 样本热度为确定性合成值，仅用于验证热度特征与排序分解，不代表真实业务分布。

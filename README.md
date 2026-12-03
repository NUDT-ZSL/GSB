# 医学影像教学资源探索内核

这是一个离线、可复现的检索排序与探索预算内核。它从查询文本中分别识别解剖部位与影像征象，结合冷启动质量/时间先验和置信上界（UCB）选择展示资源，并通过 SQLite 持久化每日探索预算、曝光位置、覆盖事件和归因结果。

## 快速开始

要求 Python 3（已在 Python 3.14 验证）和 NumPy：

```bash
python3 -m pip install -r requirements.txt
python3 generate_sample.py
python3 main.py --reset --output sample_data/run_output.json
```

`sample_data/` 固定生成以下可复现输入：

- `resources.json`：资源、部位、征象、标注质量和上传日期
- `queries.json`：查询文本、日期及内嵌的已知主题/相关度等级
- `exposures.json`：初始历史曝光与点击
- `config.json`：每日预算、展示槽位、先验与覆盖参数
- `manifest.json`：固定随机种子及各输入文件 SHA-256

默认数据库为 `sample_data/exploration.db`。再次运行同一批查询时，内核会重放已持久化的查询结果，不会再次消耗预算或重复写入曝光。需要从第一天重新演示时使用 `--reset`。

回看某日或某资源的曝光账目：

```bash
python3 main.py --history-date 2026-12-04
python3 main.py --history-resource R02
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 处理流程

### 1. 部位与征象分别匹配

查询和资源标签先做 NFKC、大小写和空白归一化。查询通过显式词表识别主题，资源标签通过规范名/别名映射为同一 canonical 主题。比较资源与查询时使用 canonical 相等，不使用原始子串包含关系；词表拒绝单字中文别名，避免“肝”误命中“肝门”这类情况。

- 部位分：命中任一查询部位为 `1`，否则为 `0`
- 征象分：`命中征象数 / 查询征象数`
- 主题匹配分：`(0.35 × 部位分 + 0.65 × 征象分) / 1.0`
- 相关资源：必须同时有部位命中、至少一个征象命中，且主题匹配分不低于 `relevance_floor`

每个查询结果中的 `resources` 都包含 `theme_match_score`、`matched_topics` 和 `matched_signs`；顶层 `uncovered_query_topics` 列出没有任何资源标注覆盖的查询征象。

### 2. 冷启动先验

冷启动定义为该资源在历史记录和内核账目中的曝光数均为 0：

```text
freshness = 0.5 ^ (max(查询日 - 上传日, 0) / freshness_half_life_days)
prior_score = (0.65 × quality_score + 0.35 × freshness) / 1.0
冷启动排序分 = 0.75 × theme_match_score + 0.25 × prior_score
非冷启动排序分 = theme_match_score
```

输入 `prior_adjusted_resources` 会列出参与修正的资源、先验分、实际先验权重、质量分量和时间新鲜度；同样相关度下，高质量、较新的冷启动资源排名更高。

### 3. 探索选择与预算

每次查询只让相关资源竞争 `display_slots` 个位置。候选选择分：

```text
UCB 宽度 = min(1, sqrt(log(总曝光数 + 2) / (该资源曝光数 + 1)))
探索候选分 = 排序分 + ucb_weight × UCB 宽度 + coverage_gap_weight × 最大主题缺口
```

满足以下条件的资源才是探索候选：相关、曝光数小于 `sufficient_exposure_count`、且有正的主题覆盖缺口。每日预算剩余大于 0 时，选中探索候选会消耗 1 个预算并标记 `is_exploration=true`。预算耗尽后，同一资源只能按普通排序分竞争展示位，不能再获得探索标记；曝光数已达到充分曝光阈值的资源不会进入探索候选。

查询结果包含 `display`、`display_order`、`budget_before`、`remaining_budget`、`exploration_slots_spent` 和每个展示项的 `candidate_position`、`selection_score`、`confidence_bound`、`is_exploration`、`budget_after`。

### 4. 主题覆盖

某个征象主题的覆盖率为“至少曝光过一次的该主题资源数 / 该主题资源总数”。覆盖曲线按曝光事件顺序记录每次首次覆盖带来的比例变化：

```json
{
  "coverage_curve": [
    {
      "topic": "低密度灶",
      "points": [{"resource_id": "R03", "position": 1, "coverage_ratio": 0.2}],
      "final_coverage_ratio": 0.8
    }
  ],
  "low_coverage_topics": [{"topic": "胸腔积液", "gap_ratio": 0.33333333}]
}
```

`gap_ratio = 1 - coverage_ratio`。下一次查询的探索候选会直接读取该缺口，因此新增曝光会立即改变后续选择与曲线。低于 `min_coverage_ratio` 的主题进入 `low_coverage_topics`。

### 5. 冷落资源归因

默认将曝光数不超过 `neglect_exposure_threshold` 且从未点击的资源视为冷落资源，输出三类主因：

- `low_topic_match`：最佳查询的主题匹配分低于门槛，提示 `supplement_annotations`
- `budget_limited`：资源与请求相关、从未获得曝光，且对应查询日预算已耗尽，提示 `increase_budget`
- `low_position`：资源有少量曝光但从未点击，记录实际曝光位置；若从未进入展示位但预算未耗尽，则记录该查询的候选展示位

每条归因包含 `match_score`、`rank_score`、`position`、`position_type`、`position_query_id`、`exposure_count` 和 `click_count`。分数来自对应查询已持久化的资源评估，曝光位置来自 `exposure_events`；`position_type` 明确区分 `exposure` 与 `candidate`，避免把候选位当成实际曝光位。

## 数据契约

资源：

```json
{
  "resource_id": "R01",
  "body_part": "肝脏",
  "signs": ["低密度灶"],
  "quality_score": 0.9,
  "uploaded_at": "2026-12-01",
  "title": "可选标题"
}
```

查询：

```json
{
  "query_id": "Q01",
  "query_text": "肝脏CT：可见低密度灶，伴环形强化",
  "query_date": "2026-12-04"
}
```

历史曝光：

```json
{
  "exposure_id": "H01",
  "resource_id": "R01",
  "query_id": "QH01",
  "query_date": "2026-11-20",
  "position": 4,
  "explored": false,
  "clicked": true,
  "theme_tags": ["低密度灶"]
}
```

历史记录中的 `explored` 仅用于审计，不自动扣减当天探索预算；当日预算只由内核新产生的 `source='kernel'` 探索事件扣减。新点击可调用 `kernel.record_click(query_id, resource_id, position)` 回填，归因会按最新点击状态重新计算。

## 持久化

SQLite 表：

- `resources`：当前资源标注快照
- `exposure_events`：历史与内核曝光、位置、点击、探索成本、排序分
- `query_decisions`：每次查询的完整结果、预算前后值与 `decision_key`
- `attribution_records`：按归因运行键持久化的分类、分数、位置和提示

`decision_key = query_date + query_id`。重启后再次处理同一查询会直接读取 `result_json`，当日已花预算从 `exposure_events` 汇总恢复，覆盖比例从资源和曝光事件重建；因此不会重复发放已花掉的探索位。

也可使用 Python API：

```python
from med_explore import ExplorationKernel

with ExplorationKernel(config, "kernel.db") as kernel:
    report = kernel.run_batch(resources, queries, initial_exposures)
    print(report["queries"][0]["display_order"])
    print(kernel.coverage_state()["low_coverage_topics"])
    print(kernel.exposure_history(resource_id="R02"))
```

## 错误处理

所有错误对象都含 `code` 与中文 `message`，代码以 `E_` 开头。批次内单条资源异常会被加入 `skipped_resources` 后跳过，其余资源和后续查询继续处理。

| 错误码 | 场景 |
| --- | --- |
| `E_BUDGET_INVALID` | 每日探索预算不是非负整数 |
| `E_CONFIG_INVALID` | 其他配置值非法 |
| `E_QUERY_MISSING_BODY` | 查询未识别出解剖部位 |
| `E_QUERY_MISSING_SIGN` | 查询未识别出影像征象 |
| `E_QUERY_INVALID_TEXT` / `E_QUERY_INVALID_DATE` | 查询字段非法 |
| `E_RESOURCE_MISSING_BODY` / `_SIGNS` / `_QUALITY` / `_UPLOAD_TIME` | 资源必填标注缺失 |
| `E_RESOURCE_INVALID_QUALITY` / `_UPLOAD_TIME` / `_SIGNS` | 资源标注值非法 |
| `E_EXPOSURE_UNKNOWN_RESOURCE` | 历史曝光引用了未知或已跳过资源 |
| `E_EXPOSURE_INVALID_POSITION` / `_DATE` | 历史曝光字段非法 |
| `E_DATA_NOT_FOUND` / `E_DATA_INVALID` | 输入文件缺失或 JSON 无法解析 |

## 复现性

样本生成器使用固定种子 `20261204`，排序在所有分数相同时按资源 ID 稳定决胜。所有输出数值统一保留 8 位小数，不包含运行时间戳；同一输入和空数据库重跑会得到相同排序、探索标记、预算账目与覆盖曲线。数据库非空时同一查询重放也不会改变这些结果。

# 手稿整理室主题兴趣与整理顺序内核

本仓库实现一个完全离线、确定性运行的手稿版本整理内核。它读取版本元数据、编辑操作事件流、会话初始兴趣与半衰期配置，输出装载错误清单、逐事件主题衰减轨迹、会话末兴趣分布、版本推荐顺序及逐条名次依据，并将区间回溯结果与独立全量重算逐版本、逐主题比对。结果同时写入 SQLite 版本快照库。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 -m manuscript_room
```

默认命令使用固定种子 `20261207` 生成本地样本，并产出：

- 终端人读报告；
- `artifacts/manuscript_room_report.json`：完整机器可读报告；
- `artifacts/manuscript_room.sqlite3`：会话兴趣分布、逐版本名次与名次依据快照库。

其他入口：

```bash
# 只输出 JSON
python3 -m manuscript_room --format json

# 指定种子、数据库和报告路径
python3 -m manuscript_room --seed 42 \
  --db artifacts/room.sqlite3 \
  --out artifacts/report.json

# 读取自定义输入
python3 -m manuscript_room --input my_dataset.json --format both

# 保留已有 SQLite 库并在其上追加版本
python3 -m manuscript_room --keep-db
```

程序在全部验收检查通过时返回 `0`，否则返回 `1`。没有外部服务、网络请求或运行时随机性；样本由 Python 标准库 `random.Random(seed)` 确定性生成。

## 输入结构

最小输入示例：

```json
{
  "topic_aliases": {
    "历史源流": "历史源流",
    "源流": "历史源流",
    "译注比较": "译注比较",
    "译本比较": "译注比较"
  },
  "action_weights": {
    "view": 1.0,
    "search": 1.8,
    "annotate": 2.5,
    "compare": 2.2
  },
  "increment_tau_seconds": 180,
  "recommendation_weights": {"interest": 0.6, "similarity": 0.4},
  "tie_threshold": 0.05,
  "top_n": 3,
  "versions": [
    {
      "version_id": "V001",
      "topic_tags": ["源流"],
      "manuscript_year": 1592,
      "page_count": 412
    }
  ],
  "sessions": [
    {
      "session_id": "batch-1",
      "started_at": "2026-01-05T09:00:00Z",
      "initial_weights": {"历史源流": 2.6},
      "half_life_seconds": 600
    }
  ],
  "events": [
    {
      "event_id": "E1",
      "session_id": "batch-1",
      "version_id": "V001",
      "action_type": "search",
      "timestamp": "2026-01-05T09:01:00Z",
      "search_term": "源流",
      "topic": "历史源流"
    }
  ],
  "incremental_case": {
    "session_id": "batch-1",
    "base_event_count": 0
  }
}
```

事件主题解析顺序为：显式 `topic`、可规范化的 `search_term`、该版本的首个规范主题。显式的未知主题、未知版本、未知会话、未知操作类型和无效时刻都会进入装载错误清单，不会静默跳过。重复版本元数据保留首个有效条目并记录冲突。别名链支持多级映射；循环或无法映射的标签均记录错误。

`sessions` 可提供全局 `half_life_seconds`，也可通过 `topic_half_lives` 给主题单独配置半衰期。`compare_to_session_id` 用于跨批次名次依据和整理建议比较。

## 数值模型

### 1. 事件时间衰减与增量

事件按 `(timestamp, 原输入序号)` 稳定排序。每个事件先在会话内推进时间，对所有主题做指数衰减：

```text
decay(t, dt) = 2 ** (-dt / half_life[t])
score[t]     = score[t] * decay(t, dt)
```

随后按操作类型和事件间隔叠加增量：

```text
increment_factor = tau / (tau + dt)
increment        = action_weight[action] * increment_factor
score[event_topic] += increment
```

`dt` 越长，增量越小；半衰期越长，历史得分衰减越慢。轨迹中每一步都保存 `elapsed_seconds`、各主题 `decay_factors`、事件主题衰减因子、增量、衰减后的全部主题原始得分和归一化分布。

### 2. 会话末分布与主导主题

```text
normalized[t] = score[t] / sum(score)
```

主导主题取归一化最高项。若最高与次高差值小于 `tie_threshold`，结果标为并列，`dominant_topic` 为 `null`，`dominant_topics` 同时列出两项，不强行指定单一主导主题。若主导主题没有并列，则输出支撑它的具体事件、时刻、操作类型与实际贡献增量。

### 3. 版本推荐分

给定版本主题标签集合 `T(v)` 和会话末归一化分布 `p`：

```text
topic_interest_score(v) = mean(p[t] for t in T(v))
similarity_score(v)     = cosine(p[T(v)], uniform(|T(v)|))
score(v) = interest_weight * topic_interest_score(v)
         + similarity_weight * similarity_score(v)
```

排序使用稳定排序，同分保持版本输入顺序。每个版本都返回总分、两个得分分量、分量名次、全体版本名次及名次依据。名次依据包括上一批次名次、名次变化、前后得分、分量变化及 `interest_rise`、`interest_decay`、`similarity_close`、`similarity_change`、`peer_pressure` 等来源标识。

### 4. 区间回溯与全量复核

追加事件后，先更新事件主题和随会话时间推进而变化的全部分布项，再计算依赖集合：

- `core_dependency_versions`：与新增事件主题共享标签的版本；
- `score_dependency_versions`：标签涉及原始得分或归一化分布变化的版本，并并入新事件直接涉及的版本；
- `rank_interval`：受影响版本新旧名次的动态包络区间。

仅对依赖版本重新计算版本得分；区间外版本沿用缓存值。动态名次区间覆盖因版本升位/降位而被挤动的中间名次，因此区间外得分与名次必须逐项保持不变。报告明确列出受影响区间标识、重算得分条目数、变化名次条目数和区间外保持数量。

同一事件流另走一次从头逐事件、逐版本、逐主题的全量重算路径。报告不比较耗时或重算次数，而比较：

- 每个版本每个标签主题的原始兴趣值和归一化兴趣值；
- 兴趣分量、相似度分量、总分和全体名次；
- 会话每个主题的原始得分和归一化分数。

输出 `first_difference`（版本、主题、字段、回溯值、全量值、绝对差）、最大绝对差、逐版本检查与逐主题检查；无差异时明确标记 `consistent: true`。

## SQLite 快照

`SnapshotStore` 建立以下表：

- `session_snapshots`：每次完整快照的 JSON，含会话分布、主导主题、推荐名次与名次依据；
- `session_current`：每个会话唯一当前快照指针；
- `session_topic_distribution`：显式主题原始分与归一化分；
- `recommendation_entries`：显式逐版本名次、分数分量和名次依据。

保存时先按完整快照内容哈希判重。若同会话结果变化，则在同一事务内插入全新 `trajectory_version`、写入全部分布与推荐明细，并切换 `session_current` 指针；旧版本行不删除，可按 `(session_id, trajectory_version)` 回查。重复保存完全相同内容会复用当前版本而不制造空版本。

## 批次建议

对设置了 `compare_to_session_id` 的批次，报告比较前后前列顺序，输出：

- `decay_drop`：兴趣分量下降导致版本跌出前列；
- `new_topic_rise`：携带新主导主题标签的版本升入前列；
- `similarity_change`：相似度分量变化主导名次变化。

每条建议包含前后名次、名次变化量、前后得分、兴趣/相似度分量变化、仍保留的相关主题及其当前兴趣，以及跨批次主导因素说明。

## 验收样本

固定种子生成器内置两个批次：

1. 先集中查看“历史源流”版本，随后频繁检索“译注比较”，验证旧主题衰减与新主题超车；
2. 长间隔后切换至“刊刻工艺”，验证旧批次前列版本跌出、新主题版本上位，并触发 SQLite 旧快照保留。

样本同时注入重复元数据、未知版本、未知主题、未知操作类型、无效时刻和未知会话，便于检查装载错误清单。

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖规范化与冲突处理、半衰期单调性、并列主题、偏好切换真值、稳定推荐排序、区间回溯与全量数值一致、区间外保持、SQLite 事务式版本替换与旧快照回查，以及完整 CLI 管线的全部验收项。

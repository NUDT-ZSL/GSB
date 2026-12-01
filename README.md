# 科研项目与成果条目离线聚类工作台

本工作台读取本地 JSON 中的项目/成果条目、查询意图技能词、成果类型权重和聚类阈值，输出可复核的条目簇、簇代表、代表依据、落选条目覆盖差异、异常清单和检索覆盖摘要。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 generate_sample.py --output examples/sample_input.json --seed 20261202
python3 run_workbench.py --input examples/sample_input.json --output examples/sample_output.json
python3 -m unittest discover -s tests -v
```

运行仅依赖 Python 标准库与 NumPy。样例输入由固定种子生成，同一 seed 生成同一份输入；结果不含运行时间戳，同一输入重复执行应得到字节一致的结果。

## 输入 JSON

```json
{
  "query_intent": {
    "skill_terms": [
      {
        "family_id": "F_GRID_STABILITY",
        "canonical": "新能源并网稳定性",
        "aliases": ["并网稳定", "grid stability"],
        "superset_terms": ["高比例新能源并网稳定性分析"]
      }
    ],
    "outcome_type_weights": {
      "重点项目": 1.0,
      "软著": 0.75,
      "标准": 0.90
    }
  },
  "clustering": {
    "similarity_threshold": 0.37,
    "title_duplicate_threshold": 0.80,
    "threshold_scan": {"start": 0.25, "stop": 0.65, "step": 0.05}
  },
  "entries": [
    {
      "id": "A01",
      "title": "高比例 新能源 Grid 并网 稳定性 分析",
      "abstract": "摘要文本",
      "skills": ["高比例新能源并网稳定性分析", "电网频率稳定"],
      "outcome_types": ["重点项目"],
      "source": "项目库"
    }
  ]
}
```

兼容字段名：条目标识可用 `id` 或 `entry_id`；技能词可用 `skills`、`skill_keywords` 或 `skill_terms`；成果类型可用 `outcome_types`、`result_types` 或 `types`。`threshold_scan` 也可直接给出 `points` 数组。

## 算法口径

### 规范化与技能词族

- 标题先做 Unicode `NFKC`（统一全角/半角），再做内置常用繁转简映射和 `casefold`。
- 按空白、标点和符号切分；相邻 CJK 与拉丁字母也按脚本边界切分，因此 `Grid并网` 会得到 `grid`、`并网`。
- 技能词使用同样的宽度、繁简和大小写规范化，并移除切分空白/标点后进行匹配。
- 查询意图中的规范词、别名和超集词都映射到 `family_id`；最长包含匹配命中时，将更长/更具体的超集词归入对应词族。未命中的技能词保留为 `__unmapped__:<规范词>` 族，不会静默丢弃。
- 每个条目的规范化标题片元、技能词族集合和映射表均写入结果，供复核和独立复算。

### 条目相似度

固定采用以下公式，所有相似度位于 `[0, 1]`：

```text
title_jaccard = Jaccard(规范化标题片元集合)
skill_jaccard = Jaccard(技能词族集合)

base_similarity = 0.50 * title_jaccard + 0.50 * skill_jaccard

shared_type_weight =
  两者共有成果类型在查询意图中的权重均值
  （无共有类型或任一侧成果类型缺失时取中性值 0.50）

similarity = 0.80 * base_similarity + 0.20 * shared_type_weight
```

- 任一侧标题或技能集合为空时，对应组件使用中性值 `0.50`，避免缺失字段直接把条目判为孤立。
- 成果类型权重只取两条目交集；不同成果类型或缺失成果类型不产生额外惩罚，只以中性权重参与。
- 查询类型权重先按非负值读取；若最大权重大于 1，则按最大值归一化，否则保持原值。

### 完全连接凝聚聚类

- 初始每条可聚类条目为一簇，簇间相似度为两簇任意条目对的**最小**相似度。
- 每轮合并完全连接相似度最高的簇对，直到最高值低于 `similarity_threshold`。
- 相似度差在 `1e-12` 内视为并列；并列时按两簇最小条目标识、再按完整成员元组排序裁决。
- 结果保留全部合并记录，并单独写出阈值停止裁决；`threshold_scan` 输出每个扫描阈值、簇数和簇间最小相似度，以及去重后的候选簇数列表。

### 代表选取

每个簇按以下固定权重计算综合得分并降序选第一条：

```text
skill_coverage             = 条目技能词族 ∩ 查询技能词族 / 查询技能词族数
outcome_type_coverage      = 条目成果类型 ∩ 查询成果类型 / 查询成果类型数
cluster_average_similarity = 条目与簇内其他条目的平均相似度（单条簇取 1.0）

combined =
  0.50 * skill_coverage
  + 0.30 * outcome_type_coverage
  + 0.20 * cluster_average_similarity
```

综合得分完全并列时按条目标识升序选取。每个簇的 `representative_basis.candidates` 会列出全部候选及三项得分、综合得分和名次。

### 覆盖差异与异常

- 每个落选条目均输出相对代表的四组差集：条目有而代表缺的技能族/成果类型，代表有而条目缺的技能族/成果类型。
- 若落选条目拥有簇内其他所有条目都没有的技能词族，则标记 `coverage_gap: true` 并列出缺口词族。
- 技能词与成果类型**同时全部缺失**的条目不参与聚类，进入 `manual_completion_queue`。仅缺一类字段时仍参与聚类并使用中性分。
- 标题片元 Jaccard 达到或超过 `title_duplicate_threshold` 的条目对写入 `suspected_duplicates`，包含双方所属簇和标题相似度。
- `coverage_summary` 给出簇总数、每簇条目数、代表、覆盖缺口数、待补录数、疑似重复数和查询技能覆盖情况；并校验各簇条目数之和等于参与聚类条目数。
- 聚类结果仅有一个簇时，摘要写出 `differentiation_warning: "区分度不足"` 且 `alerts` 包含同一文案。

## 输出结构

主要字段：

- `parameters`：阈值、相似度公式、代表权重、并列裁决规则和阈值扫描规则。
- `normalization`：繁简映射、技能族定义、原始技能词到词族映射、每条条目的规范标题片元与词族集合。
- `clusters`：按簇代表优先、其余按与代表相似度降序稳定排列的条目；含代表依据、候选名次、落选覆盖差异和缺口。
- `manual_completion_queue`：待人工补录条目。
- `suspected_duplicates`：疑似重复条目对。
- `threshold_sensitivity`：阈值扫描点与候选簇数。
- `algorithm_trace`：完全连接凝聚合并历史与最终停止裁决。
- `coverage_summary`：检索覆盖摘要及一致性校验。

## 样例预期

固定种子样例覆盖新能源并网稳定性、氢能储运安全、碳捕集封存三个方向，共 17 条输入：

- 3 个簇，分别 5、6、4 条，参与聚类 15 条，待补录 2 条。
- 代表为 `A01`、`B01`、`C02`。
- `B06` 带有 `F_FREQUENCY_SUPPORT` 覆盖缺口。
- 疑似重复 4 条（2 对）：`B01`/`B05` 标题相似度 1.0，`A01`/`A04` 为 0.85714286。
- 阈值扫描观察到多个候选簇数；候选列表会给出每个簇数对应的簇间最小相似度。

测试中的 `tests/independent_reference.py` 不导入工作台的相似度与聚类模块，仅根据输出中的规范字段独立重算相似度、完全连接合并、代表和覆盖缺口，再与工作台结果比对。

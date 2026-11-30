# 车险理赔反欺诈图分析组件

本地可运行的 Python 3 分析组件。它生成固定种子的合成车险理赔数据，构建“案件-参与方”异构图，以历史欺诈参与方标签为种子执行带重启的最大合并式标签传播，完成可疑案件排序、团伙发现、逐案路径解释，并与单案规则基线对照。

全流程不访问网络、不需要真实账号或外部数据服务。

## 环境

- Linux / WSL Ubuntu
- Python 3.10+
- NumPy
- NetworkX 3.2+

```bash
python3 -m pip install -r requirements.txt
```

## 快速开始

在项目根目录运行：

```bash
python3 fraud_graph_analyzer.py run --workdir .
```

首次运行会在 `data/` 下生成固定种子输入；后续运行直接复用已有输入。若需重新生成完全相同的基准数据：

```bash
python3 fraud_graph_analyzer.py run --workdir . --force-regenerate
```

只生成输入数据：

```bash
python3 fraud_graph_analyzer.py prepare --workdir .
```

默认种子为 `20261130`。完整参数见：

```bash
python3 fraud_graph_analyzer.py --help
```

## 输入文件

`data/` 下包含：

- `cases.csv`：60 起已结案理赔，含金额、事故类型、报案延迟、人伤、历史出险次数等字段。
- `participants.csv`：车主、驾驶员、维修厂、医院、查勘员实体；含同名同证件尾号的重复原始记录。
- `relations.csv`：案件-参与方关系，含重复登记、未知参与方、非法金额、非法日期和未知案件等异常链路。
- `fraud_labels.csv`：历史欺诈标签。`subject_type=participant` 的标签用于传播种子；`subject_type=case` 的标签用于评测，不进入传播。
- `manifest.json`：固定种子、行数和四个 CSV 的 SHA-256。

合成数据包含三个有组织的欺诈团伙（10、8、8 起案件）及 34 起正常案件。正常案件中也包含高金额、人伤、延迟报案等单案高风险特征，用于检验图传播相对单案规则的增量价值。

## 输出文件

默认在工作目录根下生成：

- `fraud_analysis_report.json`：综合报告，含输入摘要、图规模、去重日志、传播残差、排序、团伙、逐案解释、评测、错误清单和案件核对账本。
- `suspicious_cases.json`：完整可疑案件排序清单。
- `fraud_gangs.json`：团伙编号、成员案件、组内关联强度和核心参与方。
- `case_explanations.json`：每起案件的前 K 条传播路径、边权/衰减乘积、规则命中项和分数分解。
- `baseline_comparison.json`：基线对比表、两套完整排序和团伙召回明细。

所有 JSON 使用 UTF-8、固定键排序、固定小数位显示字段，不写入运行时间等非确定信息。

## 方法口径

### 实体与关系去重

- 参与方按“规范化名称 + 证件尾号”合并，不区分原始记录编号。合并后保留 canonical ID、全部原始 ID 和实体类型。
- 案件、canonical 参与方、关系类型相同的重复登记只保留一条边，并把重复记录的 `relation_source` 合并保存为 `relation_sources`。
- 同案同一参与方若有多个关系类型，聚合到一条无向案件-参与方关系，取最高关系基础权重，并保留所有关系类型。

### 异构图边权

- 案件到参与方：按关系类型给定基础权重，再按案件出边归一化为转移概率。
  - 车主 `0.45`、驾驶员 `0.50`、维修 `0.90`、治疗 `0.65`、查勘 `0.80`。
- 参与方到案件：
  - 历史关联案件数分档缩放；
  - 历史涉案总金额分档缩放；
  - `scaled_weight = min(1, base_weight × count_scale × amount_scale)`；
  - 再按参与方出边归一化为转移概率。
- 每次传播跳数同时乘以 `hop_decay=0.82`。

### 最大合并式重启传播

传播使用带重启的随机游走式标签传播，种子只来自历史欺诈参与方标签。

- 重启概率：`0.15`
- 阻尼：`0.85`
- 跳数衰减：`0.82`
- 收敛阈值：`1e-10`
- 最大轮数：`100`

同一节点收到多条路径时，取“阻尼 × 边概率 × 跳数衰减”后的最大值，不累加路径，避免风险虚高。每轮记录案件风险向量的最大绝对变化；达到阈值后停止。若超过最大轮数，报告写入 `warning` 并使用最后一轮结果继续。

### 团伙发现

先把案件-参与方二部图投影为案件共现图，共现边权由共享参与方的关联强度聚合。再执行固定种子的加权 Louvain 社区发现，并过滤：

- 团伙至少包含 2 起案件；
- 团伙内案件平均传播分数必须高于全体案件平均分的 `1.25` 倍。

每个团伙输出成员案件、组内总/平均关联强度、密度及关联至少两起成员案件的核心参与方。

### 逐案路径解释与分数核对

每起案件从种子参与方反向搜索最多 7 跳的简单路径，输出前 5 条：

- 种子参与方；
- 中间案件；
- 每跳边概率与关系类型；
- 边权乘积、跳数衰减乘积、阻尼乘积；
- 原始衰减路径分值。

传播终值先由最大值合并，再分配解释贡献。最大路径为胜出路径，承载全部归因贡献；其他路径作为有效证据保留，但贡献记为 0，避免重复计分。这样既遵守“最大值合并”，又满足：

```text
sum(top_paths[*].contribution) ≈ case.risk_score
```

报告中的 `score_decomposition.within_tolerance` 给出逐案核对结果。

### 单案规则基线

基线只读取当前案件行字段，不使用跨案件参与方重合：

- 金额分档；
- 人伤；
- 肇事逃逸；
- 翻车；
- 报案延迟；
- 近 12 个月出险次数；
- 新保单。

传播模型与基线在同一 60 案评测集上计算 `Precision@10`、`Precision@20` 和团伙召回率。单案基线没有团伙划分能力，其团伙召回率按 0 记录。

若传播模型未同时在 `Precision@10` 与 `Precision@20` 上不劣于基线，`fallback_applied=true`，最终清单回退到基线排序，并在报告中保留两套完整排序和回退原因。

## 异常处理与退出码

以下输入异常会写入 `errors.items` 并逐条跳过：

- 关系引用不存在的案件或参与方；
- 关系金额非正数、非数字或非有限值；
- 关系日期不是合法 ISO 日期；
- 欺诈标签指向不存在的案件或参与方；
- 标签值不是 0/1；
- 案件行、参与方行重复或关键字段非法。

退出码：

- `0`：完整成功，无跳过条目；
- `2`：部分成功，存在输入异常且已逐条跳过；
- `1`：致命错误，未能完成分析。

默认合成数据刻意包含 6 条异常记录，因此正常验收运行的退出码为 `2`。`errors.by_category` 的计数之和与 `errors.count` 一致。

## 复验

运行集成测试：

```bash
python3 -m unittest discover -s tests -v
```

复验同一输入与参数下的逐字节一致性：

```bash
python3 fraud_graph_analyzer.py run --workdir .
sha256sum fraud_analysis_report.json suspicious_cases.json fraud_gangs.json case_explanations.json baseline_comparison.json
python3 fraud_graph_analyzer.py run --workdir .
sha256sum fraud_analysis_report.json suspicious_cases.json fraud_gangs.json case_explanations.json baseline_comparison.json
```

两次 SHA-256 应完全一致。

## 当前合成基准结果

默认参数下：

| 指标 | 单案规则基线 | 图传播模型 |
| --- | ---: | ---: |
| Precision@10 | 0.0 | 1.0 |
| Precision@20 | 0.1 | 1.0 |
| 团伙召回率 | 0.0 | 1.0 |

图传播识别出 3 个团伙，成员数分别为 10、8、8；60 起案件的分数分解均在 `1e-6` 容差内一致，传播在 3 轮内收敛。

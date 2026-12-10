# archaeodensity 协议与估计口径

## 1. 输入

### 1.1 探方记录 `trenches.jsonl`

每行一个 JSON 对象，最少包含：

```json
{"trench_id":"T000001","area_m2":12.5,"layer":"L2","x":34.0,"y":12.0,
 "zone":"east_slope","completeness":"complete",
 "counts":{"pottery":123,"charcoal":4,"microlith":0,"bone":12}}
```

- `trench_id`：探方唯一编号。
- `area_m2`：发掘面积，必须为正。
- `layer`：层位，可写 `L3`、`3` 或 `layer3`。
- `x`、`y`：发现位置坐标；若缺省为 0，仍可参与层位/面积分层。
- `zone`：地形侧/区域。也可用 `terrain`、`side`、`slope_side`。
- `completeness`：`complete`、`partial`、`missing`；缺省时按计数是否存在推断。
- `counts`：类别到计数的对象；`null` 或缺失表示该类别未记录。
- `observed_categories`：可选，显式限定实际观测的类别。

内核也接受 `id`/`unit_id`、`area`、`level`、`stratum` 等别名。CSV 不是
必需路径；如需 CSV，请先转成上述 JSONL。

### 1.2 参照框架 `frame.jsonl`

每行一个总体探方单元，字段同上但不需要 `counts`/`completeness`。框架给出
每个后分层单元的总体面积，是“从样本外推到全遗址”的分母来源。没有框架时
内核退回把输入记录当作框架，并仍输出逐探方权重，但外推结论会明确标为
仅对已记录探方成立。

### 1.3 配置 `config.json`

关键字段：

```json
{
  "categories": ["pottery","charcoal","microlith","bone"],
  "layer_splits": [
    {"id":"layer_6way","groups":[["L1"],["L2"],["L3"],["L4"],["L5"],["L6"]]},
    {"id":"layer_3way","groups":[["L1","L2"],["L3","L4"],["L5","L6"]]}
  ],
  "area_bin_schemes": [
    {"id":"area_4bin","edges":[0,6,10,18,1000000],
     "names":["area[0,6)","area[6,10)","area[10,18)","area[18,inf)"]}
  ],
  "main_layer_split": "layer_3way",
  "main_area_scheme": "area_4bin",
  "sampling": {
    "bootstrap_reps": 200,
    "coverage_experiments": 200,
    "coverage_sample_size": 12000,
    "confidence": 0.95,
    "ci_inflation": 1.25,
    "ci_inflation_by_category": {
      "pottery": 1.6, "charcoal": 1.3, "microlith": 1.1, "bone": 0.98
    },
    "seed": 20261211
  },
  "diagnostics": {
    "k_neighbors": 12,
    "grid_size_m": 10.0,
    "tile_size_m": 18.0,
    "selection_response_threshold": 0.75,
    "selection_relative_threshold": 0.02,
    "zone_gap_threshold": 0.15,
    "supplementary_limit": 20000,
    "batch_size": 4096
  }
}
```

- 层位切分与面积档位取笛卡尔积；验收语料为 4×3=12 种组合。
- `main_*` 指定主汇总使用的组合；其余组合在同一轮内一起计算。
- `ci_inflation_by_category` 是区间覆盖校准；不填时使用 `ci_inflation`。
- `selection_response_threshold` 是空间瓦片的完整记录面积响应率阈值。

### 1.4 独立参照 `reference.json`

仅用于验收/对照，**估计器不读取它**。格式：

```json
{"categories":["pottery","charcoal","microlith","bone"],
 "total_area_m2":1254515.7,
 "count":{"pottery":5780000,"charcoal":1716000,"microlith":80300,"bone":632000},
 "density":{"pottery":4.611,"charcoal":1.368,"microlith":0.0641,"bone":0.5039}}
```

`tools/oracle.py` 从 `truth.jsonl` 独立重算该参照；`verify_acceptance.py`
要求 oracle 与随附参照在 1e-12 内一致。

## 2. 估计器

对类别 `c`、层位切分 `g`、面积档 `a`、地形侧 `z` 定义后分层单元
`h=(g,a,z)`。令 `A_h` 为框架面积、`s_h` 为样本面积、`y_{ih}` 为探方 `i`
的有效计数。

1. **观测计数**：`y_{ih}` 等于记录计数。
2. **缺失/部分类别**：对未观测类别，在同层位、同面积档的近邻捐赠者中取
   `k` 个，按 `1/(距离+1)` 加权平均探方密度，再乘以本探方面积得到
   `y_{ih}`。捐赠不足时依次回退到同层位、全部层位、全局观测密度。
3. **单元总量**：`\hat T_{ch} = (Σ_{i∈h} y_{ih}) · A_h/s_h`。
4. **全遗址密度**：`\hat d_c = (Σ_h \hat T_{ch}) / (Σ_h A_h)`。

这等价于“面积后分层 + 非响应插补”的比值估计：小探方只按其面积贡献，
不会被当作与大型探方等权的独立观测；缺失样方仍留在样本面积中，并通过
插补进入分子。

区间：在每个 `(g,a,z)` 单元内有放回重抽样探方，重复计算 `\hat T_{ch}`，
取分位数得到基础 bootstrap 区间；再以配置的类别校准因子围绕点估计对称
放宽。验收器同时检查覆盖率与同类区间宽度比。

## 3. 缺失选择诊断

- 将遗址划为 `tile_size_m` 空间瓦片。
- 对每个瓦片计算完整记录面积响应率
  `r_t = 完整记录面积 / 框架面积`。
- `r_t < selection_response_threshold` 的瓦片记为低响应瓦片；其中
  `completeness != complete` 的探方标记 `selection_effect=true`。
- 对每个类别比较：
  - `naive_pooled_density`：仅用已观测计数的面积加权密度；
  - `complete_case_density`：仅完整记录；
  - `density`：后分层+插补估计；
  - `selection_bias_relative = (density-naive)/naive`；
  - `zone_gap_relative`：地形侧之间的后分层密度相对差；
  - `bias_contribution_share = |selection_bias_density| / Σ_c |...|`。
- 归属规则：
  - 选择信号强且地形差强：`both`；
  - 仅选择信号：`missing_selection`；
  - 仅地形差：`true_distribution`；
  - 都弱：`none`。

补挖清单按“探方面积 + 插补密度×面积”排序，列出触发类别与原因；它不
改变参与估计的探方集合。

## 4. 命令

```bash
archaeodensity estimate \
  --records trenches.jsonl --frame frame.jsonl --config config.json \
  [--reference reference.json] --out DIR \
  [--bootstrap N] [--seed N] [--batch-size N] [--no-details] [--no-groups]

archaeodensity coverage \
  --records trenches.jsonl --frame frame.jsonl --config config.json \
  --reference reference.json --out FILE \
  [--experiments N] [--sample-size N] [--bootstrap N] [--confidence Q] [--seed N]
```

`estimate` 的 `performance.core_records_per_second` 只计读取、插补与主估计；
`end_to_end_records_per_second` 还包含 12 组合、明细与报告写盘，两者都写进
`summary.json`。

## 5. 确定性与资源

- 探方按编号排序；分组输出按层位组、面积档、地形侧排序。
- 所有随机过程使用 splitmix64 固定整数种子。
- 相同输入、构建与固定整数参数下，密度、缺失判定、分组结果、补挖清单
  与 `details.jsonl` 逐字节一致（性能读数除外）。
- 120k 语料实测：峰值 RSS 约 110 MiB，核心吞吐约 9.6 万条/秒，p95 批耗时
  远低于 300 ms，整轮约 2.4 s。

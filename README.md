# 分子图确定性邻域聚合

该工作区提供一套不依赖外部数据库/网络的分子图邻域聚合示例。输入是人工构造的原子-化学键图，内核按节点度分桶，在一个融合循环中完成边消息读取与逐节点归约，并与独立的朴素逐邻域循环逐节点核对。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 aggregate.py
```

默认读取：

- `samples/molecular_graphs.json`：10 个合法人工分子图。
- `samples/invalid_molecular_graphs.json`：5 个非法图，用于验证可定位错误对象。

默认输出：

- `artifacts/aggregation_report.json`：逐节点结果、桶统计、参考实现对比、确定性检查、低精度误差/饱和记录、运行账目与重建账目。

也可以用参数指定路径：

```bash
python3 aggregate.py \
  --samples samples/molecular_graphs.json \
  --invalid-samples samples/invalid_molecular_graphs.json \
  --output artifacts/aggregation_report.json
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

重新生成人工样本：

```bash
python3 tools/generate_samples.py
```

## 聚合语义

对节点 `v` 的每个逻辑邻居 `u`，先在该邻域项中读取边表并局部归约：

```text
message(v, u) = self_coefficient(if u == v else 1)
                * (sum(weight_e * edge_feature_e for e in group(v, u))
                   + neighbor_feature_scale * node_feature_u)
```

- `duplicate_policy = "merge"`：同一节点对的多条平行边在 `group(v, u)` 中按边编号顺序归约一次。
- `duplicate_policy = "dedupe"`：保留边编号最小的那条边及其权重。
- `duplicate_policy = "error"`：重复边进入 `errors`，图不进入聚合。
- 空邻域：直接使用配置中的 `empty_neighborhood_contribution`，并输出 `empty_neighborhood=true`。
- 自环：`u == v` 的逻辑邻域项单独使用 `self_loop_coefficient`，输出独立贡献与标记，不与平行边混淆。

融合循环只在每个节点保留一个累加器；每条边的特征向量在扫描时立即读取并加入该累加器。代码不会先创建 `E x F` 的边消息矩阵。

## 输入格式

顶层包含聚合配置、精度配置、图列表与可选更新对：

```json
{
  "aggregation": {
    "neighbor_feature_scale": 0.125,
    "self_loop_coefficient": 0.5,
    "duplicate_policy": "merge",
    "tolerance": 1e-12,
    "buckets": [
      {"name": "low", "min_degree": 0, "max_degree": 1},
      {"name": "medium", "min_degree": 2, "max_degree": 4},
      {"name": "high", "min_degree": 5, "max_degree": null}
    ]
  },
  "precision": {
    "mode": "low",
    "fraction_bits": 10,
    "accumulator_limit": 128.0,
    "compensated_sum": true,
    "empty_neighborhood_contribution": [0.05, 0.05, 0.05]
  },
  "graphs": [
    {
      "id": "example",
      "nodes": [
        {"id": "C0", "features": [0.1, 0.2, 0.3], "degree": 1,
         "adjacency": [{"neighbor": "C1", "edge": "e0"}]},
        {"id": "C1", "features": [0.4, 0.5, 0.6], "degree": 1,
         "adjacency": [{"neighbor": "C0", "edge": "e0"}]}
      ],
      "edges": [
        {"id": "e0", "source": "C0", "target": "C1",
         "features": [1.0, -0.5, 0.25], "weight": 1.0}
      ]
    }
  ],
  "update_pairs": []
}
```

每个图也可以用 `config.aggregation` / `config.precision` 覆盖顶层配置。节点度必须等于邻接项数；邻居必须存在于节点表；边编号必须存在于边表；边端点和邻接项必须一致。

校验错误统一带有 `code`、`molecule_id`、`message`，能定位时还带有 `node_id`、`adjacency_index`、`edge_id`、`neighbor_id`。非法图只出现在 `validation` 报告中，不进入聚合。

## 样本覆盖

| 图 | 覆盖点 |
|---|---|
| `single_atom` | 空邻域与空邻域常量 |
| `chain_butane` | 链状图与低/中 degree 桶 |
| `dense_ring` | 稠密环、高度中心节点 |
| `isolated_salt` | 孤立原子与有键节点混合 |
| `duplicate_bond_merge` | 平行边 merge 规则 |
| `duplicate_bond_dedupe` | 平行边 dedupe 规则 |
| `self_loop_metal` | 自环系数与独立标记 |
| `saturation_stress` | 低精度累加器饱和 |
| `revision_demo_v1/v2` | 拓扑更新导致 degree 桶迁移 |

非法样本覆盖 `DEGREE_MISMATCH`、`DANGLING_EDGE_ID`、`NEIGHBOR_OUT_OF_RANGE`、`DUPLICATE_EDGE` 和 `EDGE_ENDPOINT_MISMATCH`。

## 确定性与精度

确定性顺序契约：

1. 节点 ID 使用与哈希无关的全序。
2. 桶内按 `(degree, node_id)`、节点内按 `(neighbor_id, edge_id, 原邻接索引)` 排序。
3. 平行边归约按排序后的边编号顺序执行。
4. 桶遍历顺序和分子批切分只改变节点/图的访问先后，不改变任一节点内部的贡献顺序。
5. 累加器为节点局部对象，不跨桶或跨批共享。

报告会重复运行、反转桶顺序，并以 batch size `1`、`2`、`3` 和全量执行，比较逐节点指纹与最大绝对误差。

低精度模式将贡献和每一步累加器量化到 `fraction_bits` 位二进制小数，使用 ties-to-even 舍入，并按 `accumulator_limit` 饱和。对未饱和节点，单分量理论绝对误差界为：

```text
n * 2^(-fraction_bits)
```

其中 `n` 是该节点的逻辑邻域项数；空邻域节点使用 `0.5 * 2^(-fraction_bits)`。报告逐节点给出量化前后最大偏差、理论上界、饱和事件数和饱和分量数。`saturation_stress` 中的 `S0` 是故意构造的饱和案例：它会被明确记录，并且不宣称满足未饱和累加误差界；其余节点均检查该上界。

## 报告结构

- `graphs[].nodes[]`：逐节点聚合值、全精度值、朴素参考值、空邻域/自环/重复边标记、量化偏差与饱和计数。
- `graphs[].buckets[]`：每桶节点数、邻域总项数、原始邻接项数、观测 degree 范围、最大 degree 差、稠密填充槽位与节省量。
- `graphs[].summary.reference_comparison_*`：与独立朴素循环的最大绝对误差、最大相对误差、不一致节点清单。
- `graphs[].summary.determinism`：重复运行、桶顺序变化、逐节点指纹。
- `run_accounting`：桶重建耗时、聚合耗时、桶重建占比、扫描项数、边特征读取次数、累加器分配次数。
- `rebuild_accounting`：更新前后桶统计、桶迁移节点、重建耗时占比，以及沿用旧桶/旧邻域计划的逐节点偏差。
- `validation_fixtures`：非法样本的拒绝结果与错误码统计。

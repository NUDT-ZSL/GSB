# Block-Sparse Molecular Attention

一个只用 NumPy 实现的固定种子分子图序列块稀疏注意力实验项目。它会：

- 生成长度可变、按块边界补齐后拼接的分子图序列；
- 用查询块/键块相关性 TopK 选择键块，并保留局部块与全局块；
- 只对选中的块执行分块在线 Softmax 注意力；
- 用独立的全注意力实现计算参考输出；
- 报告稀疏索引、注意力输出、逐元素误差、关键原子对权重保持情况，以及跳过块比例和分数计算量节省。

## 环境

要求 Python 3.10 及以上：

```bash
python3 -m pip install numpy
```

## 运行

```bash
python3 main.py --config config.example.json --output-dir results
```

也可使用：

```bash
python3 -m block_sparse_attention --config config.example.json --output-dir results
```

结果写入 `results/result.json`，同时生成便于发现的 `results/report.json`。每个 run 的完整 NumPy 数组保存在 `results/artifacts/run_XX/`，均为可复现的 `.npy` 文件。

非法配置会：

- 退出码为 `2`；
- 将 `E_BAD_CONFIG`、出错字段名和原因写入 `result.json`；
- 将 `E_BAD_CONFIG field=<字段> <原因>` 写到 stderr；
- 在进入注意力计算前拒绝执行。

## 配置

必填字段：

| 字段 | 含义 |
| --- | --- |
| `num_graphs` | 图数量 |
| `min_nodes` / `max_nodes` | 每图节点数范围 |
| `embedding_dim` | 节点嵌入维度 |
| `block_size` | 序列块大小，必须整除 `embedding_dim` |
| `sparsity` | 目标跳过键块比例，`[0, 1]` |
| `random_seed` | 固定随机种子 |

可选字段：

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `top_k` | 由 `sparsity` 推导 | 每个查询块保留的键块数；必须不超过键块总数 |
| `local_window_blocks` | `1` | 查询块自身两侧保留的局部块半径 |
| `global_block_offsets` | `[0]` | 每个图内始终保留的全局块偏移 |
| `key_pair_count` | `6` | 自动标注的关键原子对数量 |
| `key_atom_pairs` | 自动生成 | 显式关键原子对，格式 `[graph_index, query_local, key_local]` |
| `tolerance` | `0.001` | 输出误差与关键原子对权重容差 |
| `attention_score_scale` | `1.0` | 在标准 `1 / sqrt(d)` 缩放之上额外乘以的分数缩放系数 |
| `edge_probability` | `0.2` | 随机分子边概率 |
| `block_signal` | `5.0` | 同块共享隐向量的幅度，用于生成块相关的分子嵌入 |
| `use_adjacency_mask` | `false` | 是否只允许原子与自身/成键邻居交互 |

`sparsity_configs`、`comparison_sparsities` 或 `runs` 可以让同一份配置执行多次：

- `sparsity_configs`: 按数组中的每一组稀疏度运行；
- `comparison_sparsities`: 先运行基础 `sparsity`，再运行数组中的对比值；
- `runs`: 用每项覆盖基础配置。

若未显式给出 `top_k`，每个 run 用 `ceil((1 - sparsity) * key_block_count)` 推导，并至少保留一个块。不同 `sparsity` 只改变索引和注意力覆盖，不会消耗额外随机数，因此同一随机种子下节点嵌入、邻接和块划分逐字节一致。

## 结果字段

每个 `runs[i]` 包含：

- `sample`: 嵌入、邻接、块布局的摘要与 SHA-256；
- `sparse_index`: 形状为 `[query_blocks, top_k]` 的升序块索引及跳块账目；
- `attention.output`: 稀疏注意力输出；
- `reference_attention.output`: 全注意力参考输出；
- `errors`: 最大/平均绝对误差、容差判断、有限性检查；
- `key_atom_pairs`: 关键原子对权重、所在行的误差和保持判断；
- `compute`: 按查询块、按键块汇总的选择/跳过数量、比例和分数计算量节省；
- `reproducibility`: 同一 run 重新生成并重算后的哈希核对结果；
- `artifacts`: 所有 `.npy` 数组文件及 SHA-256。

顶层 `comparison` 给出各稀疏度摘要、相同样本核对和确定性核对，便于比较稀疏度变化对误差和关键原子对保持率的影响。

## Python API

```python
from block_sparse_attention import (
    generate_molecular_samples,
    build_sparse_index,
    block_sparse_attention_forward,
    full_attention_reference,
)
```

`generate_molecular_samples(num_graphs, min_nodes, max_nodes, embedding_dim,
block_size, sparsity, random_seed)` 是固定种子生成器入口。投影矩阵可用
`block_sparse_attention.attention.project_sample` 构造。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

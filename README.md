# 射箭撒放姿态关键点确定性归约算子

本仓库提供一套完全本机、固定种子的算子，用于对射箭撒放阶段的姿态关键点
索引执行分块 `Gather`、按索引升序的确定性 `Scatter-Add`、块间二叉归约，
并持久化合并次序、来源分块、误差分区与饱和记录。输入和输出均为本地文件，
不依赖外部服务。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 -m archery_operator all \
  --output-dir artifacts/archery_demo \
  --capacities 3,7,17
```

完整验收结果位于：

- `artifacts/archery_demo/verification/acceptance.json`
- `artifacts/archery_demo/SUMMARY.md`
- `artifacts/archery_demo/run_ledger.json`

分步运行：

```bash
python3 -m archery_operator generate --out-dir artifacts/my_input
python3 -m archery_operator analyze \
  --manifest artifacts/my_input/input_manifest.json \
  --chunk-capacity 7 \
  --output-dir artifacts/my_run_7
python3 -m archery_operator verify \
  --manifest artifacts/my_input/input_manifest.json \
  --output-dir artifacts/my_verify \
  --capacities 3,7,17
```

跨训练轮次查询某个 `frame_id:index` 来自哪些分块：

```bash
python3 -m archery_operator lookup \
  --result-dir artifacts/archery_demo \
  --frame-id 0 \
  --index 3
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 输入格式

固定种子生成器输出 `input_manifest.json`、`embedding_table.npy` 和
`generation_stats.json`。默认输入包含：

- 12 帧、帧长不等，其中一帧为空；
- 单帧内重复关键点与跨帧重复关键点；
- 待聚合权重；
- 一个越界索引，用于验证拒绝路径不中断；
- `24 x 12` 的 `float16` 嵌入表和行号、维度、存储/累加/输出精度描述；
- 帧数、总索引条数、平均/最小/最大帧长及重复度统计。

清单结构如下：

```json
{
  "schema_version": 1,
  "seed": 20261208,
  "embedding_table": {
    "path": "embedding_table.npy",
    "rows": 24,
    "dim": 12,
    "storage_dtype": "float16",
    "accumulator_dtype": "float32",
    "output_dtype": "float16",
    "rounding": "round_to_nearest_even"
  },
  "frames": [
    {
      "frame_id": 0,
      "entries": [
        {"index": 3, "weight": 1.25}
      ]
    }
  ]
}
```

## 算子语义

- 分块容量按原始索引条目计数，包含后续会被拒绝的越界条目；空帧不进入块。
- 一个帧可以跨越多个块，一个块也可以包含多个帧。块记录给出帧范围、条目数、
  帧内有效条目数和块内关键点重复度。
- 空帧与越界/非整数索引、非法权重分别生成带帧位置和条目位置的拒绝记录，
  其余块继续处理。
- 块内只合并本块出现的重复键：键按 `(frame_id, index)` 升序，重复贡献按
  `float32` 权重位模式、嵌入行字节和来源序号确定次序。跨块相同索引保持为
  独立叶子，不在块内提前归并。
- 块间对每个 `(frame_id, index)` 使用固定相邻配对二叉归约树。帧特征向量再
  跨关键点按维度汇总；每个索引的计数与完整树轮次写入账目。
- 嵌入表以 `float16` 存储。Gather 行转成 `float32`，乘权重后仍按就近偶数
  舍入到 `float32`；快速分块路径使用 Neumaier 补偿求和并记录补偿向量。
- 为消除分块边界对最终数值的影响，确定性审计主干把每个 `float32` 加权贡献
  表示为精确二进制有理数，在两棵固定树中精确相加，最后一次舍入到
  `float16`。因此改变块容量只会改变物理账目，不改变规范化的帧向量。
- 规范化误差报告比较最终 `float16` 向量与精确有理数和；超过 `65504` 的
  分量按符号截断并记录 `frame_id`、`index`、维度和截断值。物理块报告还记录
  块内键和饱和。

## 产物

每次运行目录 `runs/chunk_XXXX/` 包含：

| 文件 | 内容 |
| --- | --- |
| `blocks.json` | 分块帧范围、条目数、块内重复度分布 |
| `rejections.json` | 空帧与无效索引的可定位拒绝记录 |
| `gather_ledger.json` | 逐块读入行数、元素数、字节数、无效跳过次数 |
| `scatter_add_blocks.json` | 块内索引升序中间向量、计数、补偿与误差 |
| `tree_merge.json` | 块间固定二叉归约树的叶子、轮次和结果 |
| `block_error_report.json` | 逐块误差与饱和分区 |
| `frame_aggregates.json` | 规范化逐帧姿态特征向量与索引计数 |
| `merge_order.json` | 与块容量无关的来源顺序和二叉树合并次序 |
| `error_partition.json` | 帧/关键点误差、最大误差位置、饱和事件 |
| `provenance.json` | 按 `frame_id:index` 保存来源块与误差量级 |
| `reference_result.json` | 独立逐条参考结果 |
| `reference_comparison.json` | 逐元素不一致清单、最大误差位置 |

`verification/` 还包含三类合并分布样本、饱和探针、逐字段复现比较和总体验收
结论。`run_ledger.json` 记录输入哈希、各次块容量运行的规范化文件哈希，可跨
训练轮次定位同一输入与同一结果。

## 验收口径

1. `reference_comparison.json` 以逐条 Gather/顺序 Scatter-Add 的独立实现
   精确逐元素核对帧向量和重复索引键结果。
2. 三类人工样本分别覆盖全同关键点、全不重复、跨块重复；饱和探针额外展示
   截断账目。
3. `reproducibility.json` 只比较块容量无关的 `frame_aggregates.json`、
   `merge_order.json` 和 `error_partition.json`，逐字段差异路径为空才算通过；
   物理分块布局必须确实发生变化，防止空跑。

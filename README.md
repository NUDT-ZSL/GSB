# 花粉计数分块前缀和

读取可变长花粉视场计数与有效掩码，在给定内存预算下为每个样本独立选择分块大小，计算：

- 掩码感知的 FP64 累计计数曲线；
- 固定视场宽度下的有效计数分段；
- 最小、最大和自动分块路径的逐位一致性报告；
- 多个内存预算下的分块选择、不可行样本和实际处理块数。

项目只依赖 Python 3 和 NumPy，不需要外部服务或真实显微数据。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 scripts/generate_fixtures.py
python3 -m pollen_batch \
  --samples data/samples.json \
  --config config/run_config.json \
  --output-dir output
```

也可以安装命令入口：

```bash
python3 -m pip install -e .
pollen-batch --samples data/samples.json --config config/run_config.json
```

输出：

- `output/report.json`：分块选择、内存预估、累计/分段一致性、首个差异点、错误和批级汇总；
- `output/arrays.npz`：各样本的串行基准、最小/最大/自动参考分块和每个预算下自动分块的 `prefix` 与 `segments` 数组。JSON 中的 `output_arrays` 给出稳定的键名映射。

默认退出码为 0 表示报告已生成；输入文件完全不可读或输出失败时返回 2。使用 `--strict` 时，报告非 `ok` 会返回 1。样本级错误不会抛出未捕获异常，合法样本仍会继续处理。

## 输入格式

样本文件可以是以 `samples` 为键的对象，也可以直接是样本数组：

```json
{
  "seed": 20261202,
  "samples": [
    {
      "sample_id": "core_A",
      "length": 5,
      "counts": [2, 4, 0, 3, 1],
      "valid_mask": [true, false, true, true, true]
    }
  ]
}
```

- `sample_id`：非空且批内唯一；
- `length`：非负整数，必须等于 `counts` 和 `valid_mask` 的长度；
- `counts`：非负有限 JSON 数字，不得为布尔值；
- `valid_mask`：布尔值或精确的 `0/1`，`true` 表示该视场参与累计。

配置：

```json
{
  "chunk_sizes": [64, 128, 256, 512],
  "memory_budgets_bytes": [8388608, 2097152, 1572864],
  "segment_width": 217,
  "fixed_overhead_bytes": 65536
}
```

仓库内的 `data/samples.json` 和 `config/run_config.json` 由固定种子 `20261202` 生成。样本包含 37、211、1200、4096、9000、30000、90000 视场等长度，并包含全无效掩码样本与三种故意损坏的样本，用于展示结构化拒收。

## 精确累计算法

串行基准 `serial_masked_prefix` 对每个视场执行一次 FP64 加法；无效视场不改变累计器。

分块路径不采用“块内从零前缀和，再给每个输出加偏移”的做法，因为第二次加法会引入与分块边界相关的舍入。当前实现为每个块：

1. 将该块计数复制为 FP64 工作数组，无效位置置 0；
2. 把前序块的最终累计量写入工作数组第一个元素；
3. 原地执行 `np.cumsum`，得到该块的全局累计值；
4. 将块末值作为下一块初始累计量。

这使每个有效视场的加法顺序与串行基准完全相同，所以比较使用 `np.array_equal` 和字节级检查，不设容差。无效位置自然保持前一个有效累计值。

## 分块选择与内存模型

每个样本的预估峰值内存为：

```text
fixed_overhead_bytes
+ length * 8                      # FP64 counts
+ length * 1                      # Boolean mask
+ length * 8                      # FP64 prefix output
+ ceil(length / segment_width) * 8 # segment output
+ chunk_size * 8                  # one FP64 chunk workspace
```

自动选择规则：

- 只考虑不大于样本长度的候选块；
- 在预算内选择最大的合法候选；
- 样本比所有候选都短时，将最小候选截断到实际长度，避免短样本套用大块；
- 若最小合法块仍超预算，样本在该预算下标记为 `MEMORY_BUDGET_INFEASIBLE`，不做降级正确性的静默处理；
- 自动选择路径的 `memory_estimate.peak_bytes` 保证不超过对应预算。

一致性实验额外运行最小和最大候选路径。它们是正确性参考路径，不受自动选择预算约束；实际选定分块始终采用带预算校验的自动路径。

## 分段计数

区间按视场轴固定切分：`[0, width)`, `[width, 2*width)`, ...，最后不足一个宽度的区间仍保留并标记 `complete: false`。区间独立于分块边界统计，只累加有效视场；全无效样本会得到每个区间计数为 0 的明确定义结果。报告中的 `segment_sum_equals_total_valid_count` 检查区间和是否等于该样本有效视场计数总和。

## 报告与错误码

`report.json` 的主要部分：

- `sample_registry`：每个原始样本的处理或拒收状态；
- `samples[*].segmentation.intervals`：区间边界、有效视场数、基准分段计数；
- `samples[*].comparisons`：累计曲线和分段计数的精确比较，不一致时包含 `view_index`、`block_index`、两侧数值；
- `consistency_report`：串行基准对照、跨路径对照、批级最大绝对/相对差汇总；
- `budgets[*].samples[*].selection`：选定块、候选、原因、内存预估和预算内标志；
- `budgets[*].summary`：处理块数、无效视场跳过数、不可行样本数。

常见结构化错误码：

| 错误码 | 含义 |
| --- | --- |
| `LENGTH_MISMATCH` | `length` 与计数数组长度不符 |
| `MASK_LENGTH_MISMATCH` | 掩码长度与计数数组长度不符 |
| `NEGATIVE_COUNT` | 计数为负 |
| `COUNT_NOT_FINITE` | 计数不是有限数 |
| `INVALID_MASK_VALUE` | 掩码不是布尔或 0/1 |
| `DUPLICATE_SAMPLE_ID` | 样本 ID 重复 |
| `MEMORY_BUDGET_INFEASIBLE` | 最小合法块仍超过该样本预算 |
| `MEMORY_BUDGET_INVALID` | 配置中的预算不是正整数 |
| `SEGMENT_WIDTH_INVALID` | 区间宽度不是正整数 |
| `OUTPUT_WRITE_ERROR` | 输出写入失败 |

错误记录带有 `sample_id`、`source_index`、`field`、以及可用时的数组下标或预算信息。

## 测试

```bash
python3 -m pytest
```

测试覆盖：

- 多种块大小下与逐元素串行前缀和的逐位一致性；
- 无效位置保持前值、全无效样本和零长度样本；
- 区间边界落在块内部、尾部不完整区间和区间和恒等式；
- 自动分块随预算收紧而变小，以及最小块仍不可行的报告；
- 结构化样本/配置错误和合法样本继续处理；
- CLI 生成 JSON/NPZ 及 90k 视场数组核验。

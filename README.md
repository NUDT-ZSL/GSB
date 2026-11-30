# 分块 TopK + Nucleus 采样内核

纯 Python 3 + NumPy 实现，面向端侧解码的完整词表 logits。主路径使用
分块局部 TopK、显式平局规则和两两归并；nucleus 采样在完整词表上分块排序并
惰性归并，不把概率质量截断在局部 TopK 内。独立参考实现直接对完整向量全排序。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 run_demo.py
```

也可执行 `python3 -m pip install -e .` 后使用 `topk-nucleus` 命令。

等价命令：

```bash
python3 -m topk_nucleus \
  --config configs/sample_config.json \
  --output reports/sample_report.json
```

也可使用 `python3 main.py`，参数完全相同。

成功时返回码为 `0`，`reports/sample_report.json` 可通过
`reports/sample_report.benchmark.json` 查看真实墙钟耗时。

## 输入格式

配置文件示例：

```json
{
  "k": 4,
  "p": 0.85,
  "block_sizes": [1, 2, 3, 5, 8],
  "seed": 20261201,
  "precision": "fp16",
  "tolerance": 1e-9,
  "data_file": "../data/sample_logits.json"
}
```

- `k`：TopK 大小，必须为 `1 <= k <= vocab_size`。
- `p`：nucleus 阈值，必须满足 `0 < p <= 1`。
- `block_sizes` / `block_size`：一个或多个正整数分块大小。
- `seed`：固定随机种子，范围 `[0, 2**64)`。
- `precision`：`fp32`、`fp16` 或 `bf16`；默认 `fp32`。
- `tolerance`：概率和、参考实现数值对比的绝对/相对容差。
- `data_file`：相对于配置文件目录的数据路径；也可用 CLI 的 `--data` 覆盖，
  或直接在配置中放 `steps`。

数据文件可直接是步骤数组，或使用以下结构：

```json
{
  "steps": [
    {"step_id": 0, "logits": [2.5, 1.0, 2.5, 3.0]},
    [1.0, 0.5, 0.0, -1.0]
  ]
}
```

## 确定性规则

- 所有排序统一按 `(logit 降序, token 索引升序)`。
- TopK 在每块内维护有界最差堆，再按确定顺序做两两归并；结果不依赖数组稳定性。
- nucleus 在稳定 softmax 后按同样顺序累计，首次达到 `p` 的位置为截断位置。
- softmax 先减去全向量最大 logit，避免指数溢出。
- 每步 RNG 由 `(seed, step_id)` 派生，分块大小不参与随机数生成。
- 主报告不写时间戳、绝对输出路径或墙钟数据，同输入重复运行逐字节一致。

## 报告内容

`report.json` 包含：

- 每步全局 TopK 索引/值、全排序参考结果和一致性标志。
- nucleus 候选 token、重新归一化前概率、重新归一化概率、累计概率、概率和误差。
- 采样 token、均匀随机数、参考实现 token。
- 每块局部 TopK 比较次数、各归并轮次比较次数、总比较次数。
- 每个分块大小的总比较次数、TopK 参考一致性、跨分块一致性和采样一致性。
- FP16/BF16 模式下的量化前后 TopK 差异、采样 token 变化、截断边界翻转位置。
- 任何主算子/参考差异的字段级明细；失败时顶层为
  `status: "validation_failed"` 且 `error_code: "E_VALIDATION_FAILED"`。

墙钟耗时与“逐字节可复现”天然冲突，因此单独写入
`<report stem>.benchmark.json`。该文件包含每种分块大小的
`min_ms`、`median_ms`、`mean_ms`、原始重复测量和一致性标志。使用
`--no-benchmark` 可关闭该文件。

## 结构化错误

非法输入返回码为 `2`；错误对象同时写入 JSON 输出和 stderr，二者错误码一致。
主要错误码：

| 错误码 | 场景 |
| --- | --- |
| `E_TOPK_K_OUT_OF_RANGE` | `k <= 0` 或 `k > vocab_size` |
| `E_NUCLEUS_P_OUT_OF_RANGE` | `p` 不在 `(0, 1]` |
| `E_BLOCK_SIZE_INVALID` | 分块大小为零或负数 |
| `E_LOGITS_NON_FINITE` | logits 含 NaN/Inf |
| `E_QUANTIZED_NON_FINITE` | FP16/BF16 量化后溢出为非有限值 |
| `E_CONFIG_SCHEMA` / `E_DATA_SCHEMA` | 配置或数据缺少/类型错误 |
| `E_CONFIG_IO` / `E_DATA_IO` | 输入文件不可读 |
| `E_CONFIG_PARSE` / `E_DATA_PARSE` | JSON 解析失败 |
| `E_OUTPUT_IO` | 报告写入失败 |
| `E_VALIDATION_FAILED` | 主算子与参考或跨分块一致性校验失败 |

错误对象格式：

```json
{
  "status": "error",
  "error": {
    "code": "E_LOGITS_NON_FINITE",
    "message": "logit must be finite (NaN and Inf are rejected)",
    "location": "data.steps[0].logits[3]",
    "details": {"value": "nan"}
  }
}
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：平局规则、随机数据跨分块参考一致性、nucleus 边界与 `p=1`、
FP16/BF16 舍入、低精度边界翻转、异常输入错误码、参考差异明细和报告字节复现。

# 乳品检测曲线分段质量统计算子

本工作区实现一套可反复本地运行的算子，用于按采样段统计检测曲线的均值、最大值、最小值和有效计数。它只遍历掩码为有效的紧凑数组，不会让设备失效段以零值混入统计。

## 快速运行

环境要求：Linux/WSL Ubuntu、Python 3、NumPy。

```bash
python3 -m pip install -r requirements.txt

# 生成固定种子样本（可重复覆盖写入）
python3 run.py generate

# 读取配置、执行归约并输出结构化报告
python3 run.py

# 运行验收测试
python3 -m unittest discover -s tests -v
```

默认配置为 `config/default.json`，配置中的相对路径以配置文件所在目录为基准。可用参数覆盖：

```bash
python3 run.py --config config/default.json --input data/another_batch.json --output-dir outputs
python3 run.py generate --seed 20261207 --long-segment-length 16384
python3 run.py --quiet
```

## 输入格式

```json
{
  "schema_version": "1.0",
  "batch_id": "MILK-DETECTION-20261207",
  "seed": 20261207,
  "segments": [
    {
      "id": "seg_001",
      "values": [3.1, 3.2, 2.9],
      "valid_mask": [true, true, false]
    },
    {
      "id": "seg_empty",
      "values": [],
      "valid_mask": []
    }
  ]
}
```

每个段必须显式提供与 `values` 等长的 `valid_mask`，位值可为布尔值或 `0/1`。解析后，算子通过一次掩码索引构造仅含有效读数的紧凑视图，再进行补偿求和与极值归约。

## 无效段语义

指标字段在不可用时不返回零，而是使用 JSON `null`，并用配置化标记说明原因：

- 全掩码段：`status = "all_masked"`，`marker = "ALL_MASKED_NOT_AVAILABLE"`，`mean/max/min/sum/sum_sq` 全为 `null`。
- 空集合段：`status = "empty_segment"`，`marker = "EMPTY_SEGMENT_NOT_AVAILABLE"`，数值指标全为 `null`。
- 有效段：`marker = null`，指标为数字。即使真实低读数很小（例如样本中的 `0.000123`），也不会与失效标记混淆。

标记字符串由 `config/default.json` 的 `markers` 字段约定，全掩码与空集合标记必须不同。`valid_count` 始终保留真实数值，因此无效段的有效计数明确为 `0`。

## 计算与核对

- 长曲线分段累计 `sum` 与 `sum_sq` 使用 Neumaier 补偿求和。
- 高精度参考使用 `Decimal.from_float` 对原始二进制浮点值做精确十进制累加。
- 每个有效段记录 `sum_relative_error`、`sum_sq_relative_error`、`mean_relative_error` 和 `within_error_threshold`。
- 独立的逐元素参考实现逐位遍历掩码，不使用紧凑归约代码，并核对状态、标记、长度、段形状、有效计数、均值、极值与和。
- 复检判定规则：有效段最大读数超过 `anomaly_threshold`、全掩码段、空集合段。默认三种情况都触发复检，且每段输出结构化触发原因。

默认样本包含 15 段，包括连续全掩码段、空集合段、单元素有效/全掩码段、真实低读数组、交替掩码段、16384 点高动态范围长段和最大读数超阈值尖峰段。

## 输出文件

运行成功后写入 `outputs/`：

- `segment_reductions.json`：逐段均值、最大值、最小值、计数、状态与标记。
- `all_masked_segments.json`：有效计数为零的全掩码段独立清单。
- `empty_segments.json`：空集合段独立标记清单。
- `error_report.json`：补偿求和相对误差、阈值判定与逐段记录。
- `consistency_report.json`：紧凑归约与逐元素参考实现的逐段核对。
- `recheck_decision.json`：批次复检结论、依据、汇总计数及逐段触发原因。
- `report.json`：上述结果的一体化报告，含验收布尔项。

输出不包含运行时间戳，相同输入与配置重复运行会产生字节级一致的结果。

## 业务错误码

异常输入会在进入统计前终止运行，并写入 `outputs/error.json`：

| 错误码 | 含义 |
| --- | --- |
| `MILK-QA-1001` | 缺少有效掩码位 |
| `MILK-QA-1002` | 掩码长度与读数长度不一致 |
| `MILK-QA-1003` | 掩码位不是布尔值或 `0/1` |
| `MILK-QA-1004` | 读数非有限值或非数字 |
| `MILK-QA-1005` | 缺少读数数组 |
| `MILK-QA-1006` | 输入结构非法 |
| `MILK-QA-1007` | 段 ID 重复 |
| `MILK-QA-2001` | 输入文件不存在或不可读 |
| `MILK-QA-3001` | 配置非法 |

业务/输入错误返回退出码 `2`，配置错误返回退出码 `3`。成功返回 `0`。

## 当前验收结果

使用默认种子 `20261207`：

- 15/15 段紧凑归约与独立逐元素参考一致。
- 5 个全掩码段和 1 个空集合段均返回标记而非零值。
- 全局最大相对误差约为 `9.03e-17`（高动态范围长段自身约为 `5.59e-17`），均低于 `1e-12` 阈值。
- 批次判定为 `RECHECK_REQUIRED`，5 个全掩码段、1 个空集合段、高动态极端段和超阈值尖峰段均有可追溯原因。

# 跨地域医学影像分割梯度压缩核算服务

本项目在本地生成固定种子的合成影像、小模型初始参数、三节点梯度分片和多轮验证集，通过 Flask 回环 HTTP 服务完成以下核算：

- 校验并拼接每个训练节点的梯度分片；
- 按统一块大小执行对称线性量化和块内稀疏化；
- 从实际保留元素逐块累计通信字节；
- 从解压梯度与原梯度直接计算 MSE、最大绝对误差和相对误差；
- 回放未压缩梯度与压缩解压梯度的多轮训练并比较验证损失；
- 扫描多组位宽/稀疏率，按收敛容差筛选并推荐通信字节最小的配置；
- 支持任务查询、取消、部分结果查询和输入幂等。

## 快速开始

WSL Ubuntu 中执行：

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 generate_assets.py
python3 app.py --host 127.0.0.1 --port 5000
```

另开终端提交任务、轮询状态并取回报告：

```bash
python3 client.py --base-url http://127.0.0.1:5000 run --output report.json
```

也可以只做一次提交：

```bash
python3 client.py --base-url http://127.0.0.1:5000 submit
```

默认请求包含 `rounds=6`、块大小 `16`、位宽 `2/4/8` 和稀疏率 `0/0.5/0.9` 的九个组合。所有生成资产均由 `generate_assets.py` 使用种子 `20261130` 在本地产生，不需要访问外部网络。

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/health` | 健康检查 |
| `GET` | `/api/defaults` | 默认配置 |
| `POST` | `/api/jobs` | 提交核算任务；新任务返回 `202`，相同输入返回 `200` 和同一 `job_id` |
| `GET` | `/api/jobs` | 任务列表 |
| `GET` | `/api/jobs/<job_id>` | 状态和进度 |
| `GET` | `/api/jobs/<job_id>/result` | 报告；取消后也返回已完成轮次的部分报告 |
| `DELETE` | `/api/jobs/<job_id>` | 请求取消 |
| `POST` | `/api/jobs/<job_id>/cancel` | 取消的等价接口 |

提交示例：

```bash
curl -sS -X POST http://127.0.0.1:5000/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "block_size": 16,
    "rounds": 6,
    "configurations": [
      {"bitwidth": 2, "sparsity_rate": 0.5},
      {"bitwidth": 4, "sparsity_rate": 0.5},
      {"bitwidth": 8, "sparsity_rate": 0.0}
    ],
    "convergence_tolerance": {
      "max_loss_deviation": 0.02,
      "final_loss_deviation": 0.02
    },
    "include_block_values": true
  }'
```

查询和取消：

```bash
curl -sS http://127.0.0.1:5000/api/jobs/<job_id>
curl -sS http://127.0.0.1:5000/api/jobs/<job_id>/result
curl -sS -X DELETE http://127.0.0.1:5000/api/jobs/<job_id>
```

取消标志在每轮训练开始前检查。取消后不再开始新的训练轮次，当前已完成的轮次及其分块账目保留在结果中。任务标识由规范化请求和资产文件内容的 SHA-256 共同确定，因此相同输入返回同一任务和同一结果内容。

### 请求字段

| 字段 | 类型 | 默认值 |
|---|---|---|
| `model_spec_path` | string | `assets/model_spec.json` |
| `manifest_path` | string | `assets/gradients_manifest.json` |
| `dataset_path` | string | `assets/dataset.npz` |
| `block_size` | integer | `16` |
| `bitwidths` | integer array | `[2, 4, 8]` |
| `sparsity_rates` | number array | `[0.0, 0.5, 0.9]` |
| `configurations` | object array | 未提供时使用上述笛卡尔积 |
| `rounds` | integer | 清单中的全部轮次 |
| `seed` | integer | 资产生成种子 |
| `convergence_tolerance.max_loss_deviation` | number | `0.02` |
| `convergence_tolerance.final_loss_deviation` | number | `0.02` |
| `include_block_values` | boolean | `true` |

`configurations` 中每项可写作 `{"bitwidth": 4, "sparsity_rate": 0.5}`。位宽允许 `2..16`，稀疏率允许 `0..1`。

## 本地资产

- `assets/model_spec.json`：六参数、三分类轻量全卷积分割网络的有序参数形状。
- `assets/dataset.npz`：24 个训练样本、12 个验证样本、初始参数、学习率和种子。
- `assets/gradients_manifest.json`：六轮三节点梯度分片清单。
- `assets/gradients_round_XXX.npz`：每轮实际梯度分片数组。

每轮清单项格式：

```json
{
  "round_index": 1,
  "file": "gradients_round_001.npz",
  "shards": [
    {
      "node_id": "site-north",
      "parameter": "encoder1.weight",
      "shape": [6, 1, 3, 3],
      "start": 0,
      "end": 18,
      "array": "r001__site-north__encoder1.weight"
    }
  ]
}
```

`start`/`end` 是参数按行优先展平后的半开区间，分片数组必须是长度等于区间长度的一维 float 数组。服务逐参数检查：

- 参数名和节点标识存在；
- 声明形状与模型形状一致；
- 数组长度、偏移范围和有限值；
- 是否存在缺失区间；
- 是否出现两个节点区间重叠。

校验失败返回 `invalid_gradient_shards`，`details.issues` 中每条错误均带参数名；涉及分片的错误同时带节点标识。服务不会通过补零或跳过节点掩盖错误。

## 压缩与字节核算

对每个参数按全局顺序每 `block_size` 个元素切块，末块可以更短。对每块独立执行：

1. 目标是置零 `floor(n * sparsity_rate)` 个元素，其中 `n` 是块元素数。
2. 取块内绝对值的目标第 `k` 大值为阈值 `threshold`，保留 `abs(value) >= threshold` 的元素。若该阈值为 0 且请求了稀疏化，则只保留绝对值为正的元素，避免传输全零块；浮点并列可能使实际保留数略大于目标值，报告记录实际掩码。
3. 设保留元素绝对最大值为 `max_abs`，位宽为 `b`，有符号量化级数 `L = 2^(b-1) - 1`，步长 `step = max_abs / L`。
4. 量化码 `q = clip(rint(value / step), -L, L)`，解压值 `decompressed = q * step`。被稀疏掩码排除的位置解压为 `0`。

每个块报告原始值、量化码、保留掩码和解压值，因此上述结果可以逐块独立重算。

通信量不使用“配置比例 × 总元素数”推算，而是由实际掩码统计：

- 一个块由若干节点分片覆盖时，先求块与节点的交集；
- 每个交集的保留元素数为 `k_i`；
- 该交集字节数为 `ceil(k_i * b / 8)`；
- 块字节数等于所有节点交集字节数之和；
- 轮、参数、节点账目均从块明细汇总。

仅统计量化值载荷，不统计阈值、步长、索引或协议头元数据。未压缩载荷按每元素 4 字节 float32 计。压缩率为 `uncompressed_bytes / transmitted_bytes`；若压缩字节为 0，则压缩率为 `null`。

误差定义：

- 块 MSE：`mean((decompressed - original)^2)`；
- 块最大绝对误差：`max(abs(decompressed - original))`；
- 相对误差：`sqrt(sum(error^2) / sum(original^2))`。

参数、轮和配置的误差均由对应解压结果与原梯度直接计算，不使用理论量化误差公式。

## 训练与推荐

`generate_assets.py` 先用固定种子生成训练/验证张量和初始参数，再按训练集真实交叉熵梯度回放学习率固定的 SGD 轨迹，并把每轮 float32 梯度切成三节点分片。服务从同一初始参数和同一验证集开始：

- 基准：每轮应用未压缩梯度并计算验证损失；
- 候选：每轮应用压缩再解压梯度并计算同一验证损失；
- 轮偏差：`candidate_loss - baseline_loss`；
- 配置偏差：所有轮的 `max(abs(deviation))` 和末轮 `abs(deviation)`。

只有最大偏差不超过 `max_loss_deviation` 且末轮偏差不超过 `final_loss_deviation` 的配置才合格。所有配置完成后，在合格集合中按总压缩字节升序选择推荐项；若为空，返回：

```json
{
  "status": "no_feasible_configuration",
  "feasible": false,
  "config_id": null,
  "compressed_bytes": null
}
```

不会在无合格配置时退化选择误差最小或字节最少的配置。

## 报告契约

报告顶层字段及类型：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema_version` | string | 当前为 `1.0` |
| `job_id` | string | 确定性任务标识 |
| `input_fingerprint` | string | 请求与资产内容的 SHA-256 |
| `completion_status` | string | `running/cancelled/completed/failed` |
| `input` | object | 种子、参数顺序、节点、路径和轮次数 |
| `configuration` | object | 块大小、容差和所选组合 |
| `baseline` | object | 逐轮未压缩验证损失 |
| `feasible_configurations` | array | 达到容差的配置标识和总字节 |
| `configurations` | array | 每个组合的完整测量 |
| `recommendation` | object | 推荐或显式不可行结论 |
| `progress` | object | 配置和轮次进度 |

每个 `configurations[]` 项包含：

| 字段 | 类型 |
|---|---|
| `config_id` | string |
| `bitwidth` | integer |
| `sparsity_rate` | number |
| `measurement_complete` | boolean |
| `rounds` | array |
| `communication_totals` | object 或 `null` |
| `gradient_error` | object 或 `null` |
| `loss` | object 或 `null` |
| `meets_tolerance` | boolean |
| `cancelled_after_round` | integer 或 `null` |

每轮的 `compression.parameters[param].blocks[]` 包含：

```text
parameter                 string
block_index               integer
flat_start, flat_end      integer
element_count             integer
quantization.step         number
sparsification.threshold number 或 null
sparsification.retained_elements / zeroed_elements integer
transmitted_elements      integer
transmitted_bits          integer
transmitted_bytes         integer
uncompressed_bytes        integer
compression_ratio         number 或 null
node_contributions[]      array
error.mse                 number
error.max_abs_error       number
error.relative_error      number 或 null
values.original[]         number[]
values.quantized_codes[]  integer[]
values.keep_mask[]        boolean[]
values.decompressed[]     number[]
```

字节、比特、元素数和轮次号均为整数；误差、损失、步长和压缩率为浮点数；不可表示的值使用 `null`，报告不会输出 `NaN` 或 `Infinity`。`include_block_values=false` 可减小报告体积，此时块仍保留 `value_digest_sha256`，但不会输出上述 `values` 数组。

## 默认核算结果

`generate_assets.py` 及默认任务的基准验证损失从 `0.849978` 降至 `0.514648`。默认容差为最大偏差和末轮偏差均不超过 `0.02`：

| 配置 | 六轮压缩字节 | 压缩率 | 最大损失偏差 | 末轮损失偏差 | 合格 |
|---|---:|---:|---:|---:|---|
| `b2_s0.00` | 666 | 14.81 | 0.012107 | 0.000799 | 是 |
| `b2_s0.50` | 367 | 26.88 | 0.012205 | 0.000860 | 是 |
| `b2_s0.90` | 187 | 52.75 | 0.062026 | 0.047203 | 否 |
| `b4_s0.00` | 1242 | 7.94 | 0.001113 | 0.001113 | 是 |
| `b4_s0.50` | 650 | 15.18 | 0.010768 | 0.000993 | 是 |
| `b4_s0.90` | 187 | 52.75 | 0.064460 | 0.053388 | 否 |
| `b8_s0.00` | 2466 | 4.00 | 0.000069 | 0.000056 | 是 |
| `b8_s0.50` | 1236 | 7.98 | 0.010556 | 0.002088 | 是 |
| `b8_s0.90` | 324 | 30.44 | 0.063932 | 0.052632 | 否 |

默认推荐 `b2_s0.50`，压缩后六轮通信共 `367` 字节。该结论只针对本仓库固定种子资产和给定容差；修改资产或容差后应重新运行。

## 测试

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q
```

测试覆盖分片缺失、重叠和形状错误，逐块量化/解压/字节重算，节点与参数账目汇总，HTTP 幂等，取消后部分结果保留，以及推荐配置的字节最小条件。

# SFT 优化器状态分块量化对比实验

本项目在本地离线小模型上完成设备操作说明 SFT 的参考训练与多档优化器状态
压缩训练对比。参考运行使用未压缩动量/方差；压缩运行对动量与方差按参数块做
整数对称量化、反量化回写，再计算参数更新。所有运行共享同一初始化、随机种子
和持久化批次计划，结果使用稳定字段顺序和有限精度序列化，可直接按
`level_id / layer_id / round` 回查。

## 环境与启动

要求 Python 3.10+ 和 NumPy：

```bash
python3 -m pip install -r requirements.txt
python3 main.py \
  --config config/experiment.json \
  --samples data/samples \
  --output results
```

也可以使用模块入口：

```bash
python3 -m sft_quant \
  --config config/experiment.json \
  --samples data/samples \
  --output results
```

仅校验已有结果目录：

```bash
python3 main.py --validate-only --output results
```

默认参数已指向本项目的配置、样本与 `results/`，因此直接运行
`python3 main.py` 即可。`--train-dir` 和 `--validation-dir` 可覆盖配置中的
样本目录。

## 数据与配置

默认训练与验证集由 `tools/generate_fixtures.py` 使用固定种子
`20261202` 生成。有效样本格式如下：

```json
{
  "sample_id": "train-001",
  "length": 2,
  "steps": [
    {
      "step_id": 1,
      "text": "确认设备电源处于关闭状态",
      "omission_label": 0
    },
    {
      "step_id": 2,
      "text": "核对工单与设备编号",
      "omission_label": 1
    }
  ]
}
```

读取器也兼容 `id`、`step_texts/step_labels`、`labels`、`omitted` 等常见
别名，并支持 `.jsonl`。以下情况整条样本剔除并登记到剔除清单：

- 任一步骤遗漏标签缺失或不是 0/1；
- 任一步骤编号缺失、非整数或不为正数；
- 步骤文本缺失、样本为空、样本 ID 缺失或重复、JSON 无法解析。

标签缺失或步骤编号非正会触发 `E_SAMPLE`，其余有效样本仍可用于实验。样本
声明的 `length` 与实际步骤数不一致时仅记录 `W_LENGTH_MISMATCH` 警告。

`config/experiment.json` 给出训练种子、批量、轮数、Adam 参数、模型尺寸、
验证容差、量化块大小、合法位宽范围、累计更新误差阈值和档位文件路径。
`config/compression_levels.json` 可分别配置动量与方差位宽：

```json
{
  "levels": [
    {
      "id": "q8_b8",
      "momentum_bits": 8,
      "variance_bits": 8,
      "block_size": 8
    }
  ]
}
```

也可使用单个 `bits` 同时指定两套状态。位宽不在配置的
`[min_bits, max_bits]` 内、档位 ID 重复、块大小非正等情况会记录
`E_LEVEL`，合法档位继续执行。

## 训练与压缩口径

- 小模型为三层 MLP，每层附一个遗漏分类头。总损失是各层平均 logits 的二元
  交叉熵，同时输出三层各自损失。
- Adam 先更新未压缩动量和方差。参考运行直接使用两者；压缩运行对每个参数
  张量按块求 `max(abs(block)) / (2^(bits-1)-1)` 作为浮点缩放因子，四舍五入
  到对称整数后反量化回写，再计算参数更新。
- 最后一个不足整块的元素块单独量化，块布局与尾块大小写入对比表。
- 方差量化保留“原值大于零则量化整数至少为 1”的保护，避免零分母让 Adam
  更新失真；该保护不改变块内缩放因子规则。
- 优化器状态字节按一个张量独立打包整数位、每个块一个 4 字节缩放因子计算；
  参考状态按动量与方差各 4 字节/元素计算。
- 每个训练轮次逐层保存参考参数更新真值。压缩误差归因为动量状态差项和方差
  状态差项，两项向量和严格等于压缩更新减参考更新。

档位仅在所有层的累计更新误差范数都不超过阈值时视为达标。达标档位中优先选
优化器状态字节最少者，其次比较最大层误差和配置顺序；没有达标档位时输出
`E_NOFIT` 并保留全部实测行。

## 结果文件

| 文件 | 内容 |
| --- | --- |
| `run_manifest.json` | 种子、配置摘要、共享初始化、批次摘要、模型布局 |
| `sample_validation.json` | 接收统计、`E_SAMPLE` 剔除清单与警告 |
| `batch_plan.json` | 参考与压缩运行共用的逐轮批次序列 |
| `reference_training.json` | 未压缩验证曲线、逐层状态统计、逐轮参数更新真值 |
| `state_stats.json` | 参考运行和每个压缩档位的逐轮逐层状态统计 |
| `error_ledger.json` | 每档、每轮、每层的当前/累计误差、参考范数和双来源归因 |
| `level_comparison.json` | 各档逐层累计误差、字节占用、压缩率与达标状态 |
| `recommendation.json` | 推荐档位、排序候选或 `E_NOFIT` 结论 |
| `loss_curves.json` | 参考与推荐档位两套原始验证曲线、容差判定及首个超差位置 |
| `report.json` | 汇总状态、业务码、产物哈希和完整性检查 |

`report.json` 与 `level_comparison.json` 等文件保留的 SHA-256 不包含时间戳或
绝对输出路径；同一输入、配置和种子重跑时所有 JSON 文件逐字节一致。

## 错误码与测试

- `E_SAMPLE`：发现标签缺失、步骤编号非正等样本，剔除清单已落盘；
- `E_LEVEL`：压缩档位位宽越界或档位配置非法；
- `E_NOFIT`：没有档位满足误差阈值；
- `E_REPORT`：结果文件缺失、JSON 损坏或必需字段不齐。

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖样本剔除、批次复现、块尾量化、方差非零保护、梯度有限差分、
`E_NOFIT`、`E_REPORT` 以及两次端到端运行的逐文件哈希一致性。

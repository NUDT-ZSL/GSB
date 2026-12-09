# `flightmerge`：飞段遥测分区归并内核

本工作区实现了一套可从零构建的、确定性的飞段遥测归并训练内核。它把乱序到达、可能重复上报的飞段事务，按 `segment_id` 去重并保留窗口凭据，再用掩码稀疏特征送入一个小型 PyTorch 二分类模型。分区归并路径与整批一次参照共享固定初始化、规范化样本顺序和稳定段键归并规则，因此改变归并窗口、分区数、到达顺序或重复副本不会改变逐段判别输出和参数更新。

## 核心口径

- 唯一段：只按 `segment_id` 计权。同一段的所有事务保留原始 `transaction_id`、到达序号和归并窗口凭据，但训练只取一个规范化事务。
- 规范化顺序：去重后的段按 `(report_seq, segment_id)` 排序，不按到达顺序排序，因此模型数值与乱序无关。
- 掩码特征：每个时刻仅 `valid=true` 的位置进入聚合；无效掩码位置不进入特征，也不进入梯度键。
- 高缺测段：`missing_ratio > 0.80` 的段仍作为唯一段参与训练，使用有效时刻上的掩码均值，损失按段等权，不从训练集剔除。
- 全掩码段：作为零稀疏签名段保留在唯一段清单和训练计数中；稀疏梯度为空，偏置梯度仍按段等权参与。
- 单有效时刻段：按单时刻掩码均值正常训练，处置标签为 `single_valid_step`。
- 尾窗不足：最后不足一个窗口的批只做短窗口处理，不跳过；账目标记 `partial_tail_window`。
- 重复冲突：同一段的事务若载荷摘要不一致，段级拒绝为 `CONFLICTING_DUPLICATE_PAYLOAD`，拒绝清单逐条记录段标识、任务卡号、事务标识和窗口。
- 梯度归并：每段独立计算归一化梯度碎片，按规范化段顺序合并。分区只决定碎片来源；同一段出现两次会直接报错，不会静默重计权。
- 训练轮次：一轮为固定初始化的全批一次 SGD 步；每个有效段损失权重相同。

## 快速开始

环境为 Linux/WSL Ubuntu，依赖 `numpy` 与 `torch`。源码布局可直接通过 `PYTHONPATH=src` 使用，也可执行 `python -m pip install -e .`。

```bash
export PYTHONPATH=src

# 1. 生成 128 段、25% 重复、全乱序的确定性本地遥测
python -m flightmerge generate \
  --out artifacts/demo/telemetry.npz \
  --segments 128 --min-steps 8 --max-steps 64 \
  --min-entries 32 --max-entries 128 \
  --duplicates 0.25 --arrival shuffled --seed 20261210

# 2. 跑一轮分区归并，并自动构造整批参照、准入裁定和有界观测
python -m flightmerge run \
  --input artifacts/demo/telemetry.npz \
  --out artifacts/current \
  --window-length 4 --partitions 4 --seed 20261210

# 3. 回读当前准入裁定与耗时/内存摘要
python -m flightmerge inspect --out artifacts/current

# 4. 跑 3 档重复比例 × 3 档窗口 × 4 档分区 × 全乱序验收网格
python -m flightmerge verify \
  --input artifacts/demo/telemetry.npz \
  --out artifacts/verify \
  --windows 2,4,8 --partitions 1,2,4,8 \
  --ratios 0,0.10,0.25 --seed 20261210
```

其他命令：

```bash
# 单独物化整批一次参照
python -m flightmerge reference \
  --input artifacts/demo/telemetry.npz \
  --out artifacts/reference.json \
  --seed 20261210

# 单元测试
python -m unittest discover -s tests -v
```

## 输入契约

`generate` 输出紧凑 `.npz`，避免把数百万个稠密条目变成 Python 标量对象。核心数组为：

| 数组 | 含义 |
| --- | --- |
| `transaction_id`, `segment_id`, `task_card_id` | 事务与任务卡标识 |
| `report_seq`, `arrival_seq`, `label` | 上报序号、到达序号、二分类标签 |
| `n_steps` | 每个事务的时刻数 |
| `step_transaction`, `step_n_entries` | 时刻到事务/条目切片的映射 |
| `feature`, `value`, `valid` | 稀疏维索引、值、逐位置有效掩码 |

也支持 JSON：

```json
{
  "format": "flightmerge.telemetry-json.v1",
  "transactions": [
    {
      "transaction_id": "tx-1",
      "segment_id": "seg-1",
      "task_card_id": "card-1",
      "report_seq": 1,
      "arrival_seq": 9,
      "label": 0,
      "steps": [
        {"indices": [3, 8], "values": [1.0, -0.5], "valid": [true, false]}
      ]
    }
  ]
}
```

约束：稀疏维 `4096`，索引位于 `[0,4096)`，同一时刻索引升序，值有限；生成器按“唯一段 + 重复事务”的总量迭代收紧条目预算，默认上限 2,000,000。

## 输出与准入

`run` 写入固定文件名，重复运行会覆盖当前轮文件，不按重跑次数累积目录：

| 文件 | 内容 |
| --- | --- |
| `segment_ledger.jsonl` | 逐段判别账目：段标识、任务卡号、归并窗口、分区、保留/重复事务凭据、边界标签、分数、参照偏差、梯度碎片校验和 |
| `unique_manifest.json` | 唯一段清单及每段 `training_eligible`、拒绝原因、主窗口 |
| `rejections.json` | 段级拒绝清单，逐条含段标识与原因 |
| `admission.json` | 训练准入裁定、全部阈值检查、边界处置、资源与确定性摘要 |
| `comparison.json` | 逐段/逐参数偏差与梯度独立重算结果 |
| `reference.json` | 整批一次参照的逐段输出和逐分量参数摘要 |
| `merged.json` | 分区归并的逐段输出、参数摘要和窗口清单 |
| `gradient_fragments.npz` | 逐段稀疏梯度碎片、合并后的稀疏位置梯度，供独立复核 |
| `observations.json` | 固定容量观测环，含当轮窗口/分区/重复档位、阶段耗时、峰值 RSS、准入状态 |
| `observations_readback.json` | 观测环的回读汇总 |

准入在以下条件同时满足时返回 `accepted`：

- 逐段 logit/概率最大相对偏差 `<= 1e-5`；
- 参数梯度与更新摘要逐分量最大相对偏差 `<= 1e-4`；
- 参训段计数相对偏差 `<= 1e-3`；
- 段集合、决策、独立梯度重算均无缺失/不一致；
- 无效掩码位置归并数为 0，重复碎片数为 0，尾窗跳过数为 0；
- 单轮分区耗时 `<=` 同机整批参照 `3x`；
- 进程峰值 RSS `<= 640 MiB`。

相对偏差使用逐分量 `abs(actual-reference) / max(abs(reference), 1e-12)`；两边都为零时为零。

## 边界处置

| 边界输入 | 处置 |
| --- | --- |
| 单时刻有效 | 正常训练；`single_valid_step`，掩码均值分母为 1 |
| 全掩码缺失 | 正常保留与计数；`all_masked`、`accepted_zero_signature`，无稀疏梯度键 |
| 唯一段少于一个窗口 | 作为短窗口批次处理；`batch_shorter_than_window`，不整批拒收 |
| 同一段重复到达 | 按段标识只计权一次；账目保留所有事务/窗口，训练碎片只有一个 |
| 高缺测（>80%） | 正常训练；`high_missing_masked`，不从训练集剔除 |
| 重复载荷冲突 | 段级拒绝 `CONFLICTING_DUPLICATE_PAYLOAD`，不静默合并 |

## 有界留档

- `segment_ledger.jsonl`、`gradient_fragments.npz` 等当前轮凭据大小随输入规模线性增长；
- `observations.json` 是固定容量环，默认只保留最近 24 条关键统计，同时记录累计运行次数；
- 每轮固定文件被覆盖，不创建无限增长的运行目录；
- 观测条目包含 `window_length`、`partitions`、`duplicate_ratio_tag`、阶段耗时、峰值 RSS、准入状态和结果摘要；
- 长跑重复提交时，完整逐段账目只保留当轮，历史仅保留有界关键统计。

## 已验证结果

在本机 WSL CPU 环境完成了以下验收：

- 36 组 `window ∈ {2,4,8}`、`partitions ∈ {1,2,4,8}`、`duplicate ∈ {0,10%,25%}`、全乱序网格：全部 `accepted`，逐段与参数最大相对偏差为 `0`；
- 512 唯一段、683 事务、1,964,409 稀疏条目的最坏档：峰值 RSS 约 `579 MiB`，分区训练约 `271 ms`，整批参照约 `794 ms`，耗时比约 `0.34`，当前轮落盘约 `36 MB`；
- 同一输入重复执行的逐段分数、参数摘要和逐段账目摘要完全一致；
- PyTorch autograd 对照的最大绝对误差为 `~1e-17` 量级（随模型初值数值不同略有变化），独立逐段梯度重算不一致段计数为 `0`；
- 6 项自动化测试覆盖网格不变性、掩码位置、重复计权、冲突拒绝、短窗口、全掩码和观测环容量。

资源数字会随机器与 WSL 配置变化；代码中的准入检查始终以当轮实测摘要为准。


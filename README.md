# 生态样地文本小型语言模型并行训练实验

本工程用固定种子生成三类生态样地文本，校验样地编号、植被术语和恢复阶段，
并训练一个小型 Transformer，完成数据并行、梯度累积、张量并行、课程采样、
检查点续训、单卡基线核对和配置推荐。

工程不依赖外部语料或题目脚本。`bootstrap` 会一次生成全部语料、词表、模型配置、
课程配置、并行配置与共享初始参数快照。

## 环境与快速运行

要求 Python 3、PyTorch 与 NumPy。当前环境已经安装，也可重新安装：

```bash
python3 -m pip install -r requirements.txt
```

完整实验与验收：

```bash
python3 -m ecological_lm --seed 20261207 all
```

也支持把全局参数写在子命令后：

```bash
python3 -m ecological_lm all --seed 20261207
```

全流程在 CPU 上约需 10 秒，生成 `data/` 与 `artifacts/`。最终结论位于：

- `artifacts/acceptance_report.md`
- `artifacts/config_comparison.md`
- `artifacts/data_validation.json`
- `artifacts/baseline_equivalence.json`
- `artifacts/tp_gradient_report.json`
- `artifacts/resume_alignment.json`
- `artifacts/reproducibility_report.json`

`scripts/run_all.sh` 是同样的完整实验入口。

## 分步运行

```bash
# 1. 固定种子生成语料、验证集、模型/课程/并行配置和初始参数快照
python3 -m ecological_lm bootstrap

# 2. 字段、词表、样地编号校验和三类 token/术语统计
python3 -m ecological_lm validate

# 3. 构造课程采样与共享样本顺序快照
python3 -m ecological_lm prepare

# 4. 训练单个配置
python3 -m ecological_lm train --plan grad_accum

# 5. 全部配置
python3 -m ecological_lm train-all

# 6. 单卡基线、张量并行梯度、续训对齐
python3 -m ecological_lm verify

# 7. 配置对比与推荐
python3 -m ecological_lm compare
```

## 数据与校验

生成目录：

| 路径 | 内容 |
|---|---|
| `data/corpus/vegetation.jsonl` | 植被组成记录 |
| `data/corpus/restoration.jsonl` | 恢复阶段记录 |
| `data/corpus/survey.jsonl` | 样地调查报告 |
| `data/validation/domain_validation.jsonl` | 固定领域验证集 |
| `data/configs/schema.json` | 记录类型、样地编号约束、术语和阶段词表 |
| `data/configs/model_config.json` | 模型结构与训练参数 |
| `data/configs/curriculum.json` | 三阶段课程权重 |
| `data/configs/parallel_plans.json` | 单卡、数据并行、累积、张量并行配置 |
| `data/snapshots/initial_model.pt` | 所有配置共享的初始参数快照 |
| `data/snapshots/sample_order.json` | 共享样本顺序、掩码种子和课程统计 |

校验会逐行读取 JSONL，并输出包含 `file`、`line`、`field`、`code` 和 `value`
的错误清单。合法记录按类别聚合 `token_count`、植被术语频次和恢复阶段频次。

## 模型与并行实现

- 模型：2 层 Transformer，`d_model=32`、4 个注意力头、前馈宽度 64、
  字符/领域词混合分词器，MLM 损失忽略 padding。
- 数据并行：进程内维护 2 个同初始参数副本，每个微批次反向传播后按样本贡献
  聚合梯度；优化器只更新主副本，再同步到其他副本。
- 梯度累积：把有效批量均匀切成 4 个微批次，只有累积完成后才执行一次
  AdamW 更新和梯度范数记录。
- 张量并行：2 个独立进程通过 `127.0.0.1` 上的 Gloo TCP 进程组通信。
  Q/K/V 与 `fc1` 按输出维列切分；`out_proj` 与 `fc2` 按输入维切分。
  行并行的局部输出和列并行的输入梯度使用 all-reduce；复制参数梯度先求和再取平均。
- 张量并行本地权重分片保留坐标对应的局部梯度，不做错误的跨坐标求和；
  全局梯度范数通过 all-reduce 汇总各分片的平方贡献，再重新拼装成全参数范数。
- 启动进程前会绑定并释放一个临时回环端口，再检查该端口确实未被占用。

主要并行配置：

| 配置 | DP | 累积 | TP | 有效批量 | 单设备微批次 |
|---|---:|---:|---:|---:|---:|
| `single` | 1 | 1 | 1 | 8 | 8 |
| `grad_accum` | 1 | 4 | 1 | 8 | 2 |
| `data_parallel` | 2 | 1 | 1 | 8 | 4 |
| `dp_accum` | 2 | 4 | 1 | 8 | 1 |
| `tensor_parallel` | 1 | 1 | 2 | 8 | 8 |

## 课程与可复现性

课程包含“植被组成强化”“恢复阶段强化”“调查报告强化”三个阶段，每阶段
12 次参数更新。阶段切换时销毁并重建采样器，使用阶段独立种子和打乱后的记录池。
每阶段记录配置权重、期望频次、实际频次、最大绝对偏差和容差结论。

所有配置共享：

- 初始参数张量的 SHA-256 快照；
- 样本 ID 顺序与逐样本掩码种子的 SHA-256 快照；
- 分词器词表哈希；
- 固定 `PYTHONHASHSEED`、Python/NumPy/PyTorch 随机种子和单线程确定性设置。

配置对比会逐项校验这些哈希。只要任一配置的参数、样本顺序或词表来源不一致，
报告中就标记为不可比，并拒绝生成推荐。

## 检查点与续训

每次更新都会持久化损失、梯度范数、同步记录和运行配置。本地并行配置保存：

```text
artifacts/runs/<run_id>/record.json
artifacts/runs/<run_id>/checkpoint.pt
artifacts/runs/<run_id>/snapshots/
```

张量并行保存每个模拟设备的分片快照和独立检查点：

```text
artifacts/runs/<run_id>/shards/rank_0/
artifacts/runs/<run_id>/shards/rank_1/
```

部分训练后按运行标识续训：

```bash
python3 -m ecological_lm train --plan grad_accum --run-id demo --max-updates 6
python3 -m ecological_lm train --plan grad_accum --run-id demo --max-updates 6 --resume
```

续训恢复模型、AdamW 状态和 RNG 状态。验收会另跑一条连续训练曲线，核对损失、
梯度范数和最终参数哈希是否逐位一致。

## 指标与推荐规则

固定验证集上计算 MLM 损失。报告中的“植被术语覆盖率”表示验证集中每个植被
术语类型在模型 Top-20 候选里至少出现一个领域术语的比例；另附：

- 领域术语被模型词表完整表示的比例；
- 掩码术语 Top-1/Top-5/Top-20 精确命中率；
- 每类实例、token 总量和术语频次。

推荐先过滤初始化参数/样本顺序/词表快照不一致、课程频次超容差、
并行梯度核对失败或单设备微批次超过 2 的配置；剩余方案按验证损失取容差内
最优，再以术语覆盖率和吞吐作为并列排序依据。

当前固定种子下的验收结果：数据校验通过，数据并行/梯度累积与单卡基线最大
梯度范数相对误差低于 `3.4e-8`，张量并行拼装梯度相对误差约 `1.5e-8`，
课程频次偏差低于 `0.0021`，续训与同配置重跑的损失曲线和最终参数逐位一致。推荐
`grad_accum`，原因是它在 2 个样本的设备微批次约束下达到与其他配置相同的
验证损失，并具有优于 `dp_accum` 的吞吐。

## 测试

```bash
python3 -m pytest -q
```

测试覆盖固定种子生成、初始参数可复现、带行号装载错误、三类统计、独立基线与
Transformer 数值一致、数据并行/累积一致性、张量并行梯度拼装、续训对齐和
课程频次容差。

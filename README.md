应急物资调度员面对的是一份把长段需求文本映射到物资标签的小型语言模型，最近推理延迟持续攀升，按经验均匀比例剪掉通道后，帐篷、发电机等标签的判定开始频繁出错，而另一些标签却几乎不受影响，调度员既说不清问题出在哪一层哪一组通道，也不敢把剪枝模型上线。为在离线本机复现这一判断过程，需要从固定种子合成的需求文本与物资标签样本出发，在校准样本上逐层收集通道激活统计估计重要性，按组裁剪到目标比例，对保留通道重新校准缩放系数，再用验证集逐标签比对剪枝前后的预测一致性与准确率，最终给出是否接受该剪枝配置的裁决报告。

任务环境与准备：
在 Linux（WSL Ubuntu）本机准备 Python 运行环境，并安装 NumPy 作为通道激活统计与重要性计算的依赖。
从零创建工作目录，运行入口接受样本生成种子、剪枝比例、组宽与退化容忍阈值等配置。
本地 SQLite 使用 Python 标准库 sqlite3，无需另行部署数据库服务，样本与权重文件均放在仓库内。

业务要求：
1. 实现一个固定种子的应急物资需求样本生成器：按预设的多组物资标签（如帐篷、发电机、净水片、急救包）合成带标签的需求文本与校准子集，每条样本记录标签、词元序列与所属分组，并允许注入只依赖少数通道的“窄依赖”标签样本和全通道均匀依赖的对照样本，输出样本与标签真值供后续激活统计和退化比对共用。
2. 在校准样本子集上对模型逐层前向传播，收集每个线性层与注意力输出通道的激活绝对值，按样本聚合出每层每个通道的激活绝对值均值，并给出通道重要性降序排名以及每条校准样本对重要性统计的贡献计数，作为后续分组裁剪的依据。
3. 按配置的通道组宽度把相邻通道归组，以组内通道重要性均值作为组得分，降序保留至目标剪枝比例，输出每层的保留通道索引、被裁通道索引与逐层稀疏度，并在剪枝比例越界或组宽不能整除通道数时返回 E_PARA 业务码而不是静默截断。
4. 对剪枝后保留下来的通道重新估计并写入缩放系数，用校准样本在裁剪后网络上的激活均值补偿分布偏移，不新增可训练参数，输出每层每保留通道的校准系数以及与校准前激活均值的偏差对照，供判断补偿是否到位。
5. 在验证集上逐物资标签统计剪枝前后模型的预测结果，输出每个标签的准确率前后值、一致率、发生翻转的样本编号以及标签间混淆对，并定位出第一个出现退化的标签及触发它的样本，供调度员追查根因。
6. 统计剪枝后模型的激活稀疏度、非零参数量与单批推理耗时，与剪枝前同口径对照，输出逐层稀疏度和整体前后变化，作为接受或拒绝该剪枝配置的量化依据之一。
7. 综合逐标签退化清单、稀疏度与推理耗时变化，按可配置的退化容忍阈值给出该剪枝配置的接受或拒绝裁决，拒绝时须指明是不可接受的标签退化还是收益不足，并输出结构化的裁决报告。
8. 将剪枝模型权重、保留通道索引、校准系数、逐标签退化清单与裁决报告持久化到本地 SQLite，调度员可按标签或层号回看某条退化结论所依据的通道、校准系数与翻转样本，配置缺失或索引越界时返回可读业务错误码。

验收：
用内嵌标签真值逐类核对剪枝前后一致性与首个退化标签，并以窄依赖与均匀依赖样本检验重要通道是否被保留。

---

## 实现与复现

本仓库已实现一套仅依赖 NumPy 与 Python 标准库 `sqlite3` 的离线通道剪枝裁决流水线。核心代码位于 `emergency_pruning/`，入口为 `run_pipeline.py`，测试位于 `tests/`。

### 环境准备

当前交付环境已用 `uv` 创建 `.venv` 并安装 NumPy 2.5.5；也可以使用系统 Python（已验证 Python 3.14 + NumPy 2.5.5）。

```bash
# 方式一：项目虚拟环境（本仓库已执行）
uv venv --clear .venv --python python3
uv pip install --python .venv/bin/python -r requirements.txt

# 方式二：标准 venv（WSL Ubuntu 如缺少 ensurepip，先安装 python3-venv）
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

运行测试：

```bash
./scripts/run_tests.sh
# 或
.venv/bin/python -m unittest discover -s tests -v
```

### 运行剪枝评估

```bash
.venv/bin/python run_pipeline.py \
  --seed 42 \
  --pruning-ratio 0.25 \
  --group-width 4 \
  --degradation-tolerance 0.05 \
  --batch-size 64 \
  --benchmark-batch-size 512 \
  --benchmark-repeats 50 \
  --benchmark-warmup 10 \
  --run-id run-seed42-p025-w4-tol005
```

也可以直接运行 `./scripts/run_default.sh`。`--pruning-ratio` 表示拟裁剪通道比例，必须位于 `[0, 1)`；`--group-width` 必须整除每个可裁剪层的通道数，否则 CLI 返回业务码 `E_PARA`，不会静默截断。

参数同时支持连字符和下划线写法，例如 `--group-width 4` 与 `--group_width 4` 等价。完整参数还包括样本数量、基准重复次数、加速比门槛、SQLite/权重/报告路径和 `--config <json>`。

### 回看 SQLite 证据

```bash
.venv/bin/python run_pipeline.py query --label tent \
  --run-id run-seed42-p025-w4-tol005

.venv/bin/python run_pipeline.py query --layer 2 \
  --run-id run-seed42-p025-w4-tol005

.venv/bin/python run_pipeline.py query --sample-id V-tent-standard-000 \
  --run-id run-seed42-p025-w4-tol005
```

`query --layer` 使用 1-based 层号，顺序为 `attn.out`、`ffn.fc1`、`ffn.fc2`。数据库或运行记录缺失返回 `E_CONFIG`；标签、样本或层号越界返回 `E_INDEX`。

### 产物

- `data/samples.jsonl`：固定种子生成的全部样本、文本、词元序列、标签、分组、依赖类型和关键通道。
- `data/pruned_weights.npz`：剪枝后的切片权重与每层校准系数。
- `data/emergency_pruning.sqlite3`：样本、通道统计、贡献计数、分组计划、校准系数、标签评估、翻转记录、混淆对、效率指标、权重张量和裁决报告。
- `reports/verdict_report.json`：最新一次运行的完整结构化报告。
- `reports/runs/<run_id>.json`：按运行 ID 保存的报告副本。

### 流水线设计

- `emergency_pruning/data.py`：生成帐篷、发电机、净水片、急救包四类样本及其 `shelter`、`energy`、`water_safety`、`medical` 分组；注入 `standard`、`narrow`、`uniform` 三类依赖剖面。
- `emergency_pruning/model.py`：NumPy 实现的小型编码器，包含词元嵌入、位置编码、多头注意力（含 `attn.qkv` 与 `attn.out`）、两层 FFN 线性层和标签分类头。
- `emergency_pruning/stats.py`：在校准集上按样本和有效词元聚合每层每通道激活绝对值均值，生成降序排名、每通道贡献样本数和每样本贡献记录。
- `emergency_pruning/pruning.py`：相邻通道按 `group_width` 分组，以组内重要性均值排序；输出保留/裁剪索引、组得分、逐层稀疏度；随后按 `参考均值 / 裁剪后均值` 逐层估计正缩放系数，不新增可训练参数。
- `emergency_pruning/evaluate.py`：在验证集上比较剪枝前后预测，输出逐标签准确率、一致率、翻转样本、混淆对、首个退化标签及触发样本，并测量激活稀疏度、非零参数和同批延迟。
- `emergency_pruning/report.py`：执行窄依赖通道保留、均匀依赖激活质量和真值审计，并按容忍阈值与收益门槛生成 `ACCEPT`/`REJECT` 裁决。
- `emergency_pruning/persistence.py`：使用 `sqlite3` 持久化全部证据和 BLOB 权重，提供标签/层号/样本查询。

### 裁决规则

- 任一标签的准确率下降严格超过 `--degradation-tolerance`：`REJECT / UNACCEPTABLE_LABEL_DEGRADATION`。
- 关键窄依赖通道未全部保留或均匀依赖样本预测一致性失败：按不可接受标签退化风险拒绝。
- 标签退化可接受，但中位延迟加速比低于 `--min-speedup`（默认 `1.0`）或非零参数没有下降：`REJECT / INSUFFICIENT_BENEFIT`。
- 其余情况：`ACCEPT / ACCEPTABLE`。

评估正常完成时 CLI 退出码为 `0`，即使裁决是 `REJECT`；参数或查询业务错误输出 JSON 错误体并返回退出码 `2`。

### 本次默认配置验证结果

默认种子 `42`、剪枝比例 `0.25`、组宽 `4`、容忍阈值 `0.05` 的已提交报告为 `reports/verdict_report.json`，运行 ID 为 `run-seed42-p025-w4-tol005`：

- 校准集 96 条、验证集 96 条；四类标签剪枝前后准确率均为 `1.000`，总体一致率 `1.000`，翻转数 `0`。
- 三个可裁剪层的通道稀疏度均为 `0.25`；32 条窄依赖样本的 96 项关键通道检查全部保留。
- 均匀依赖验证样本剪枝前后准确率和一致率均为 `1.000`，校准集保留激活质量最低层仍为 `0.86` 以上。
- 非零参数 `14464 → 12632`，下降 `12.67%`。
- 延迟基准将 96 条验证样本按同一顺序平铺为 512 的固定批次，50 次重复的一次脚本复现中位延迟 `55.009 ms → 41.648 ms`，加速比约 `1.321`，延迟下降 `24.29%`；每次运行的精确分位数以 `reports/verdict_report.json` 为准。
- 裁决：`ACCEPT / ACCEPTABLE`。

回归测试还包含 `pruning_ratio=0.75` 的压力场景：该配置会裁剪帐篷专用组，系统返回 `REJECT / UNACCEPTABLE_LABEL_DEGRADATION`，并定位首个退化标签为帐篷、触发样本为 `V-tent-standard-000`，可通过 SQLite 回看对应通道、校准系数和翻转记录。

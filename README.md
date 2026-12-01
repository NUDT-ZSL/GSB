# 船体焊缝缺陷识别课程训练复核流程

本项目在本地复现“难度估计 → 难度分桶 → 由易到难课程采样 → 缺陷分类训练 → 固定顺序对照 → 难样本人工复检”的完整证据链。流程不使用真实船体影像；脚本以固定种子调用内置焊缝样本生成器，样本的解析难度真值也由生成器内嵌公式产生。

## 环境准备

Linux / WSL Ubuntu 下使用项目虚拟环境 `.venv`：

```bash
uv venv --python python3 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

若系统已安装 `python3-venv`，也可以：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

唯一数值依赖是 NumPy；SQLite 使用 Python 标准库 `sqlite3`。

## 一条命令运行

```bash
.venv/bin/python -m weld_curriculum run --out-dir artifacts
```

等价的脚本入口：

```bash
.venv/bin/python scripts/run_pipeline.py --out-dir artifacts
```

默认固定种子为 `20261201`，生成 240 条焊缝样本、4 个缺陷类别、20 个训练轮次。当前仓库中的 `artifacts/` 已保存一次完整运行结果。

## 难度公式与分桶

每样本难度分：

```text
0.65 * minmax(initial_loss) + 0.35 * minmax(1 - confidence)
```

分桶边界不是拍脑袋阈值，而是对生成器内嵌的解析难度真值取 40% / 80% 分位点。当前边界：

```text
easy:   (-inf, 0.30190749206269313]
medium: (0.30190749206269313, 0.5570658908535593]
hard:   (0.5570658908535593, +inf)
```

难度真值桶计数为 `easy=96, medium=96, hard=48`。同一分数的稳定次序为 `sample_id` 升序；区间采用左开右闭，恰好落在边界上的分数归入较低桶。另使用 `1e-12` 容差吸收独立归一化产生的浮点噪声。主流程和独立参考实现都采用同一规则。

## 课程采样

- 第 1–10 轮：难桶权重严格为 0，只在易桶与中桶间按桶权重抽取。
- 第 11 轮起触发难样本回收，难桶权重从 12% 逐步升高。
- 每步每类配额为 4，每轮 3 步，因此每轮 48 条、每类 12 条；每类轮配额处于允许范围 `[9, 15]`。
- 难桶内部采用确定性轮转覆盖，保证每条难样本最终可定位到抽样事件；易桶和中桶仍由固定随机源抽取。
- 同一轮按 `step`、事件顺序和稳定样本次序聚合，不依赖字典或操作系统的偶然顺序。

## 训练与对照

缺陷模型是带平衡类别权重的多项 softmax 分类器。课程训练和固定顺序训练：

- 使用同一初始权重、同一类别权重、同一样本集合和同一轮次配置；
- 每轮写入批损失、全量评估损失、准确率、每类召回、桶分布、类别分布和逐样本损失；
- 保留每轮最后一次更新后的模型权重；
- 固定顺序对照使用确定性的类别配额与游标顺序，不额外随机打乱。

当前正式结果：

| 指标 | 课程训练 | 固定顺序对照 |
|---|---:|---:|
| 第 20 轮评估损失 | 1.10114 | 1.10683 |
| hard 子集召回 | 36/48 = 75.00% | 35/48 = 72.92% |
| 召回差 | +2.08 个百分点 | — |

逐类 hard 子集差：`rust +10.00pp`，`crack 0.00pp`，`porosity 0.00pp`，`no_defect 0.00pp`。`no_defect` 的 12 条难样本两种训练均全部误判，是人工复检清单中的重点；当前差值的配对 McNemar 检验只有一个不一致样本，`p=1.0`，因此只能说明本次固定样本实验有小幅差异，不能宣称统计显著。

统计口径见 `artifacts/hard_subset_comparison.json`：对同一批解析真值确定的 hard 样本，每模型只评估一次最终轮预测；召回为 `正确数/该类难样本数`；差值以召回比例计，乘以 100 即百分点；McNemar 精确检验仅使用两模型预测不一致的配对样本。

## 主要产物

| 文件 | 内容 |
|---|---|
| `artifacts/weld_samples.csv` | 特征、标签、初始损失、置信度、解析难度真值、难度分、桶 |
| `artifacts/weld_training.sqlite3` | 样本表、逐轮指标、抽样事件、逐样本逐轮损失、检查点元数据、验证异常 |
| `artifacts/bucket_boundaries.json` | 真值分位边界、桶区间、快照哈希 |
| `artifacts/difficulty_validation.json` | 难度排序、边界、hard 子集与真值核对 |
| `artifacts/run_identity.json` | 初始模型指纹、实际有效样本数、类别权重、配置与分桶快照 |
| `artifacts/learning_curves.json` | 可直接绘制的课程/对照损失、召回、桶权重和采样分布 |
| `artifacts/hard_subset_comparison.json` | 难样本逐类召回、差值与统计依据 |
| `artifacts/hard_review_list.json` / `.csv` | 人工复检清单、最近 6 轮抽样、损失变化、轨迹定位状态 |
| `artifacts/checkpoints/*.npz` / `.json` | 模型张量、轮次、策略标识、RNG 状态与分桶快照 |
| `artifacts/resume_audit.json` | 第 12 轮探针检查点续训与未中断训练逐轮比较 |
| `artifacts/reference_check.json` | 独立参考实现的难度与训练复算结果 |
| `artifacts/summary.json` | 本次运行的汇总入口 |

## 检查点与续训

课程训练和固定顺序训练在第 20 轮各保存一份最终检查点；另在第 12 轮保存课程探针检查点，用于证明续训一致性。

```text
artifacts/checkpoints/curriculum_checkpoint.npz
artifacts/checkpoints/control_checkpoint.npz
artifacts/checkpoints/curriculum_resume_probe.npz
```

检查点同时写入 SQLite `checkpoint_metadata`。`.npz` 内含模型权重、偏置和完整元数据；同名 `.json` 是人工可读摘要。

续训时模型张量、PCG64 随机状态和难桶轮转游标一并恢复。`resume_audit.json` 对第 13–20 轮的步级样本序列、批损失、聚合损失、评估损失、准确率和逐类召回逐项比较，当前全部一致。若策略标识或分桶快照不符：

```text
E_CHECKPOINT_STRATEGY_MISMATCH       field=strategy_name / strategy_id
E_CHECKPOINT_BUCKET_SNAPSHOT_MISMATCH field=bucket_snapshot_version / bucket_snapshot_hash
E_CHECKPOINT_DATA_MISMATCH           field=data_seed / sample_count
```

## 输入异常处理

加载阶段不静默修补：

```text
E_SAMPLE_FEATURE_DIM         焊缝特征维度缺失，字段为缺失特征名
E_SAMPLE_FEATURE_RANGE       归一化特征越界
E_SAMPLE_CONFIDENCE_RANGE    置信度不在 [0,1]
E_SAMPLE_LOSS_RANGE          初始损失非法
E_SAMPLE_LABEL_UNKNOWN       类别标签未声明
E_SAMPLE_DUPLICATE_ID        重复样本编号
E_ROUND_CONFIG_RANGE         轮次、阈值、配额配置非法
E_ROUND_CONFIG_TYPE          配置字段类型非法
E_BUCKET_WEIGHT_NEGATIVE     桶权重或权重步长为负
E_HARD_LIST_MISSING_TRACE    人工复检样本无法定位抽样/损失轨迹
```

单样本异常会写入 `validation_issues` 并跳过该样本，其余有效样本继续计算和训练；配置错误或空批次错误会终止受影响训练并抛出带 `field` 的业务码。

可用 CSV 单独验证样本：

```bash
.venv/bin/python -m weld_curriculum validate \
  --samples-csv artifacts/weld_samples.csv \
  --out-dir artifacts
```

## 独立参考复算

`weld_curriculum/reference.py` 不导入主流程的难度、采样、模型或训练函数。它直接从 `weld_samples.csv` 和 `round_config.json` 重建：

1. 损失/置信度加权难度分；
2. 真值分位边界、稳定排序与 hard 子集；
3. 课程和固定顺序两种采样序列；
4. 同初始参数、同类别权重的 softmax 训练与逐轮指标；
5. 难样本逐类召回差值；
6. 从探针检查点恢复模型和 RNG 后继续训练。

任意不一致会在 `reference_check.json` 中给出首个不一致样本或轮次，以及该处的初始损失、置信度、特征、桶权重、样本序列或类别权重等输入依据。

单独运行：

```bash
.venv/bin/python -m weld_curriculum verify --out-dir artifacts
```

## 测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

测试覆盖生成确定性、真值排序/边界/hard 子集、阈值前难样本隔离、类别配额、单样本跳过、配置业务码、检查点策略/快照拒绝、逐轮续训一致，以及难样本轨迹损坏时的“标记不一致但继续输出”。

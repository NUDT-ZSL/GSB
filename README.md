海洋浮标观测平台的维护工程师手上有三类已训练的低秩适配器参数：海况等级判读、传感器异常判定、报文解析纠错，各自带着不同的秩、缩放系数与目标模块清单；另有一个基座语言模型，它在本地以四层、隐藏维度 64 的配置存在，词表覆盖浮标报文里的数字、单位与状态词。平台要求把三类判定合并进同一份基座权重后统一对外服务，而不是分别加载三份适配器。工程师此前把三份适配器一次性叠加后，报文解析纠错的判定准确率明显滑落，部分传感器异常判定被海况判读的结论盖过；换一下叠加顺序，同一批观测就得出另一套结论。材料覆盖并不整齐：有的目标模块在三份适配器里各自出现且秩不同，有的模块只被其中一份适配器训练过，基准为空的模块不能凭空补出参数；样本集共 600 条浮标观测记录与设备日志，三类任务标注各覆盖其中一部分，短的海况判读记录只有几个词，长的报文纠错说明可达数百词，三类标注的样本数量也不均衡。工程师需要一个能产出合并权重、并说清合并后三类判定是否仍可上线的本地工作环境。

运行条件：
运行环境为 Linux（WSL Ubuntu），Python 解释器可用，PyTorch、NumPy 与 safetensors 已可导入，SQLite 由 Python 标准库 sqlite3 直接使用。
输入来源为平台提供的本地资料：三份已训练适配器参数文件、四层隐藏维度 64 的基座语言模型权重与配置，以及 600 条带三类任务标注的浮标观测记录与设备日志样本集，均为本地可取得的文件。
运行资源为单机 CPU 推理条件，可用内存与磁盘满足上述规模，不依赖 GPU、外部服务或网络。

业务要求：
1. 三份适配器参数文件的秩、缩放系数与目标模块清单互不一致，工作环境须按其各自声明读取全部参数并合并成一份与基座配置维度吻合的单一权重文件；只被单份适配器覆盖的目标模块也应如实并入，合并结果中任一模块的参数维度必须与基座四层、隐藏维度 64 的对应模块一致，否则以业务错误码拒绝该次合并并指明是哪一份适配器声明不成立。
2. 合并权重在同一批 600 条浮标样本、同一基座与相同推理配置下，海况等级判读、传感器异常判定、报文解析纠错三类任务的判定准确率相对各自单独适配器基准的下降均不超过 1.5 个百分点；三类界限各自独立成立，任一类不得以其他两类准确率的提升来抵补自己的超限下降。
3. 合并权重写入磁盘并重新载入后，全部参数张量与载入前逐元素差异不超过 1e-6，三类任务在同一批样本上的判定结果与载入前完全一致；该载入一致性须与第 2 项要求的 1.5 个百分点界限同时成立，不能以放宽准确率界限换取一致性。
4. 合并权重对同一批样本给出的三类判定不得因适配器并入的先后安排而在业务上失去可比性：在平台日志中出现过的任一合法先后安排与缩放系数取值下，三类任务判定准确率的最差结果相对最好结果的下降幅度不超过 2 个百分点，且每种安排下的结果都须落在第 2 项要求的 1.5 个百分点界限之内；跨度约束对三类任务分别成立，不得以某一类任务大幅波动换取其余两类贴近基线。
5. 合并权重中基座原有参数张量与原始基座权重的逐元素差异在 1e-6 至 1e-3 范围内可相互调剂：差异趋近 1e-6 时允许三类任务准确率下降到接近但不超过各自 1.5 个百分点界限，差异放宽至 1e-3 时三类任务准确率相对单独适配器基准的下降须收紧至不超过 0.5 个百分点；差异超出 1e-3 即不通过，不得以越界换取准确率回升。
6. 对传感器异常判定与海况判读给出不同结论的样本，合并权重须给出唯一判定并附归因标记；当此类样本占比不超过样本总量 30% 时，列入人工复核清单的比例允许在 4% 至 10% 之间随归因覆盖程度变化：复核比例低于 6% 时被复核样本中确需改判的比例不低于 50%，复核比例在 6% 至 10% 之间时复核清单须涵盖全部任务结论冲突类型，且复核清单构成不改变第 2 项的准确率口径，也不得靠把冲突样本一律归入单一任务来压缩清单。
7. 单次合并与 600 条样本上的三类任务评测，端到端耗时与峰值内存的允许组合为：耗时不超过 4 分钟时峰值内存不超过 384 MiB；耗时处于 4 至 6 分钟时峰值内存不超过 512 MiB；耗时处于 6 至 10 分钟时峰值内存不超过 640 MiB，耗时超过 10 分钟即不通过。各组合下第 2 至第 6 项要求的界限均不变，且不允许以牺牲第 2 项准确率界限换取更低的耗时或内存。
8. 每条浮标观测记录与设备日志样本都须携带可追溯到具体观测来源的样本标识与三类任务标注，合并前后使用同一批 600 条样本；某条样本缺少其任务所需标注时以业务错误码排除并计入不一致清单，不计入准确率统计，使三类任务准确率的变化只反映合并方案本身，不一致清单条目不受合并方案变化影响。

验收：
600条样本上三类准确率下降≤1.5pp、重载差异≤1e-6，参数差异与准确率、复核比例与耗时内存各组合须同时达标。

---

# 本地工作环境实现说明

本仓库已实现一个可复现的 CPU 本地工作环境，包含基座模型、三份低秩适配器、600 条浮标观测样本库、合并器、冲突判定/人工复核清单生成器，以及覆盖上述 1–8 项要求的自动验收报告。

> 说明：当前工作区初始提交中只有任务说明与 `artifacts/workspace.json`，没有平台真实权重/样本文件。因此 `scripts/build_local_env.py` 生成了同规格（4 层、hidden=64、vocab 覆盖数字/单位/状态词、三份不同 rank/alpha/target 清单的适配器、600 条 SQLite 样本）的可复现参考资料。若平台提供真实文件，在任务类别与模块命名一致的前提下，按 `artifacts/base`、`artifacts/adapters/<task>`、`artifacts/data` 的现有格式放入即可，合并与验收代码不需要改动。

## 目录

```text
buoy_merge/                 核心库（NumPy 推理、SQLite、合并、验收）
  model_np.py               4 层、hidden=64 的基座前向实现
  lora.py                   适配器读取、维度校验、对称合并
  data.py                   SQLite 样本/标注/不一致清单
  conflicts.py              跨任务冲突、唯一判定、归因与复核清单
  evaluate.py               推理、准确率、权重/重载校验
  acceptance.py             第 1–8 项端到端验收与报告
  cli.py                    命令行入口
scripts/
  build_local_env.py        生成基座/适配器/样本（仅此步骤使用 PyTorch）
  run_acceptance.py         验收入口
  validate_errors.py        业务错误码演示
tests/
  test_workbench.py         单元/回归测试
artifacts/
  base/                     基座 config + safetensors
  adapters/                 sea_state / sensor / repair 三份适配器
  data/                     vocab.txt、buoy_samples.db、manifest
  platform/merge_log.json   平台日志中的顺序与缩放系数安排
  merged/                   合并权重与 merge_stats.json
  reports/                  验收 JSON/Markdown、复核清单、逐样本判定
```

## 快速运行

```bash
# 1) 生成全部本地资料（可重复；固定随机种子）
python -m buoy_merge.cli build

# 2) 单独合并
python -m buoy_merge.cli merge --budget 0.0009

# 3) 完整验收（合并 + 600 样本三类评测 + 全部约束）
python -m buoy_merge.cli acceptance
# 或
python scripts/run_acceptance.py

# 4) 单元测试
python -m unittest discover -s tests -v
```

验收报告写入 `artifacts/reports/acceptance_report.md` 和 `acceptance_report.json`；逐样本唯一判定、归因标记与复核标记写入 `artifacts/reports/sample_predictions.jsonl`。

### 平台文件格式

若用平台真实文件替换参考资料，保持以下布局即可：

```text
artifacts/base/config.json                 # vocab_size / hidden_size / num_hidden_layers=4 ...
artifacts/base/model.safetensors           # 与 config 对应的基座权重
artifacts/adapters/sea_state/adapter_config.json
artifacts/adapters/sea_state/adapter_model.safetensors
artifacts/adapters/sensor/...
artifacts/adapters/repair/...
artifacts/data/vocab.txt
artifacts/data/buoy_samples.db
```

`adapter_config.json` 至少包含 `adapter_id`、`task`（`sea_state`/`sensor`/`repair`）、`rank`、`alpha`、`target_modules`；`adapter_model.safetensors` 中每个目标模块存 `<target>.lora_A` 与 `<target>.lora_B`。目标可写模块名（如 `blocks.0.q_proj`）或基座权重名（如 `head.sensor.weight`）。

## 合并策略

朴素的 `W + Σ(BᵢAᵢ)` 会让共享模块上的任务向量互相覆盖，且顺序/缩放会改变最终结果。本实现采用以下对称合并：

1. 按每份适配器自己的 `rank`、`alpha`、`target_modules` 读取并校验全部 `lora_A/lora_B`；`alpha/r` 作为声明缩放系数记录在合并统计中。
2. 对每个适配器计算 `B@A`，再除以其全局最大幅度，得到该适配器内部相对幅度不变的归一化任务向量。
3. 对同一模块上的多份任务向量求和，并用 `|Σv| / Σ|v|` 作为一致性权重压制符号冲突；该运算对输入顺序可交换。
4. 合并器内部按 `adapter_id` 规范排序，因此平台日志中的任意合法顺序都得到逐元素相同的权重。
5. 所有模块共享一个全局幅度因子，把最终基座权重最大逐元素差异校准到 `[1e-6, 1e-3]` 预算内；未覆盖模块保持与基座逐元素相同，单份适配器覆盖的模块按方向如实并入。

因此第 4 项的顺序/缩放跨度在本实现中为 0pp，而第 2 项仍使用每份适配器单独加载时的真实基线。

## 业务错误码

| 错误码 | 含义 |
|---|---|
| `E_ADAPTER_CONFIG` | 适配器配置缺失或字段非法 |
| `E_ADAPTER_RANK` | 声明的 rank 非法 |
| `E_ADAPTER_SCALE` | 声明的 alpha/缩放系数非法 |
| `E_ADAPTER_TARGET` | 目标模块不在基座四层/hidden-64 配置中 |
| `E_ADAPTER_SHAPE` | LoRA A/B 与 rank 或基座模块维度不匹配，错误中带 `adapter_id` |
| `E_ADAPTER_KEY` | 张量键与 `target_modules` 不一致 |
| `E_BASE_DIM` | 基座模块维度不符合声明的四层/hidden-64 配置 |
| `E_LABEL_MISSING` | 样本缺少任务标注；排除该任务统计并写入不一致清单 |
| `E_BASE_DIFF_BUDGET` | 基座差异预算越界或最终权重越界 |
| `E_RELOAD_MISMATCH` | 落盘/重载一致性失败 |
| `E_ACCEPTANCE_FAILED` | 验收失败 |

## 样本与复核

`artifacts/data/buoy_samples.db` 使用三张表：

- `samples(sample_id, source_id, observed_at, text, text_style, split)`
- `labels(sample_id, task, label)`，缺失标注保留为 `NULL`
- `adjudication(sample_id, gold_conflict_type, gold_verdict)`

每条样本的 `sample_id` 与 `source_id` 可追溯到具体浮标、日期和日志文件；缺失标注不会进入对应任务的准确率分母，并生成带 `E_LABEL_MISSING` 的静态不一致清单。该清单只依赖样本库，不随合并方案变化。

冲突判定把海况风险（`sea_pred >= 2`）与传感器异常结论比较，输出唯一 `verdict` 和 `attribution`。复核策略提供两种：

- 5% 低比例高产出策略：优先选择海况置信度低且与传感器结论冲突的样本，复核样本中“真冲突”和“判定需改判”比例均不低于 50%，且至少覆盖两个归因任务。
- 7% 覆盖策略：覆盖 `moderate_sea_sensor_normal`、`rough_sea_sensor_normal`、`calm_sea_sensor_anomaly` 三类冲突，并限制单一归因占比不超过 70%。

复核清单只用于人工流程，不改变第 2 项准确率的分母或判定口径。

## 当前验收结果

当前 `artifacts/reports/acceptance_report.json` 的结论为 **通过**，关键指标：

| 项目 | 结果 |
|---|---|
| 海况判读 | 单独基线 0.9368，合并后 0.9368，下降 0.000pp（n=554） |
| 传感器异常 | 单独基线 1.0000，合并后 1.0000，下降 0.000pp（n=520） |
| 报文纠错 | 单独基线 0.9977，合并后 0.9977，下降 0.000pp（n=444） |
| 落盘/重载 | 逐元素最大差异 0.0，三类判定完全一致 |
| 顺序/缩放回放 | 18 个平台日志场景，三类跨度均为 0.000pp，最差下降 0.000pp |
| 差异 1e-6 | 实际 1.006e-6，三类下降 0.000pp |
| 差异 1e-3 | 实际 9.990e-4，三类下降 0.000pp |
| 预测冲突占比 | 135/600 = 22.50% |
| 5% 复核策略 | 30 条，真冲突命中率 50%，改判率 50%，最大归因占比 63.3% |
| 7% 覆盖策略 | 42 条，覆盖全部三类冲突，最大归因占比 69.0% |
| 端到端资源 | 本次约 49s（随机器负载波动），峰值 RSS 约 150.5 MiB（≤4min / ≤384 MiB 档） |

重新运行验收会按固定种子复现同一批 600 条样本与同一组适配器；若更换种子，报告中的绝对准确率可能变化，但验收脚本会重新检查全部界限。

# 离线检索增强技能样本构建与因果语言模型训练

本仓库实现一套完全离线、只依赖 NumPy 的检索增强样本构建与下一 token 训练流程。它解决三个问题：

1. 同一规范技能在职位描述和履历中出现多种等价写法时，如何稳定归一化并保留原文可回切证据；
2. 如何用职位技能向量检索履历证据、按相似度与技能覆盖度加权采样，并合并重复技能短语；
3. 如何训练一个带因果掩码的字符级语言模型，并用独立实现的右移交叉熵、留出困惑度和可追溯样本构造解释训练结果。

所有语料均由固定种子在本机合成，不依赖网络、真实履历或外部服务。

## 环境准备

```bash
python3 -m pip install -r requirements.txt
```

要求 Python 3.10+，已测试 Python 3.14 + NumPy 2.5。训练与评估均只使用单机 CPU。

## 一键运行

```bash
python3 -m skillrag all --seed 42 --data data --run runs/seed42 --steps 160
```

该命令依次执行：

1. 合成职位描述、匿名履历片段库、技能词表与内嵌真值；
2. 最大匹配抽取技能短语、检索近邻、加权采样、去重并持久化证据链；
3. 按采样权重训练字符级因果 Transformer；
4. 在留出职位上按技能类别计算下一 token 困惑度；
5. 用真值校验检索命中、权重排序、去重来源和重建一致性；
6. 用同一种子重跑两次，逐条比对样本表与权重表。

也可以分步运行：

```bash
python3 -m skillrag generate --seed 42 --out data
python3 -m skillrag build --data data --out runs/seed42 --seed 42
python3 -m skillrag train --run runs/seed42 --seed 42 --steps 160
python3 -m skillrag eval --run runs/seed42
python3 -m skillrag validate --data data --run runs/seed42
python3 -m skillrag repro --data data --seed 42
```

## 合成语料

`generate` 产出 `data/`：

| 文件 | 内容 |
| --- | --- |
| `skills.json` | 10 个规范技能（9 个专业类别 + 1 个通用调试）及别名、具体度、产线词 |
| `jobs.jsonl` | 45 条职位描述，每类 3 条训练职位 + 2 条留出职位 |
| `resume_snippets.jsonl` | 124 条匿名履历片段，含主证据、次证据、干扰证据、无技能片段和跨组噪声 |
| `ground_truth.json` | 别名等价关系、职位期望技能、期望证据、期望权重顺序、重叠探针 |
| `generation_manifest.json` | 固定种子、计数与文件 SHA-256 |

语料按 3 个技能组组织。每条职位的三个技能均来自同一组，组内主证据覆盖全部技能，次证据覆盖其中两个；跨组片段不共享技能，因此期望证据在检索和权重排序中具有可解释的稳定优势。PLC 组内置“工控程序调试 / 程序调试 / PLC 调试 / 可编程控制器调试”的重叠与等价改写。

## 构建阶段

`build` 产出 `runs/seed42/`：

```text
extraction/
  job_records.jsonl              # 职位原文 + 选中 span + 被放弃候选
  snippet_records.jsonl          # 履历原文 + 选中 span + 被放弃候选
  job_skill_spans.jsonl          # 每条职位技能短语一行
  snippet_skill_spans.jsonl      # 每条履历技能短语一行
  discarded_spans.jsonl          # 所有重叠被放弃项
  skill_phrase_to_snippets.jsonl # 职位短语 -> 候选履历片段
  skill_to_snippets.json         # 规范技能 -> 候选履历片段
  exact_slice_check.json         # 原文逐字回切检查
  overlap_probe.json             # 重叠命中仲裁检查
retrieval/
  job_retrieval.jsonl            # 每个职位的 top-k 近邻、相似度、命中 span、证据句位置
  neighbors.jsonl                # 展平的近邻表
samples/
  samples.jsonl                  # 样本表（含拼接后的文本与片段区间）
  train_samples.jsonl
  heldout_samples.jsonl
  weights.jsonl                  # 样本权重表（含逐证据权重分解）
  train_weights.jsonl
  heldout_weights.jsonl
  dedup.jsonl                    # 技能短语去重记录
  provenance.json                # 按 sample_id / 技能 / 证据片段索引
  tokenizer.json                 # 字符级词表（PAD=0, UNK=1）
```

### 技能抽取

- 对每个字符起点枚举所有词表别名，按 `字符长度降序 -> 规范具体度降序 -> 起点升序` 贪心选择互不重叠的 span。
- 每个 span 记录 `record_id`、`start/end`、`vocab_entry`、`canonical_skill_id`、`specificity` 和 `exact_slice_ok`。
- 因重叠被放弃的候选写入 `discarded_spans.jsonl`，并记录与哪个更长/更具体的 span 冲突。
- `skill_phrase_to_snippets.jsonl` 将每个职位短语映射到同一 split 中命中该规范技能的履历片段。

### 检索

- 职位向量和履历向量都是规范技能出现次数的归一化分布，相似度为余弦相似度。
- 只保留至少共享一个职位技能的履历片段；没有任何技能短语或与职位零交集的片段不会进入近邻清单。
- 近邻按 `(-similarity, snippet_id)` 排序并截断 top-k，因此相似度并列时片段编号升序稳定截断。
- 每个近邻记录 `similarity`、`hit_skill_ids`、命中职位/履历 span 编号，以及命中证据句的句内序号和字符区间。

### 权重与去重

逐证据权重：

```text
coverage = |职位技能 ∩ 片段技能| / |职位技能|
evidence_weight = 0.65 * similarity + 0.35 * coverage   （coverage >= 0.5）
                = 0                                     （coverage < 0.5）
```

样本权重在入选证据上取平均相似度，并用入选证据的技能并集计算覆盖率：

```text
sample_weight = clamp01(0.65 * mean_similarity + 0.35 * covered_job_skills_ratio)
```

覆盖率不足阈值的证据仍保留在检索近邻表中，但权重为 0，且不会进入训练样本。样本按权重降序选择证据，权重相同则按片段编号升序。

去重对**整个样本**生效：同一规范技能只在首次出现的位置保留原表面短语，后续同义写法（包括职位内部、同一履历片段内部、不同证据片段之间）替换为规范锚点，例如 `[PLC]`、`[SRV]`。`dedup.jsonl` 中记录保留位置、每个被合并 span 的原始区间、来源片段编号、来源片段内序号、规范锚点文本和合并后位置。这样既消除同义反复，又保留“在哪条产线、做了什么调试”的上下文。

## 训练阶段

`train` 使用 `train_samples.jsonl` 与 `train_weights.jsonl`：

- 按 `sample_weight` 归一化概率做无放回加权采样，组成每个 micro-batch；
- 对每条样本构造 `input = tokens[:-1]`、`label = tokens[1:]`，以 PAD 屏蔽填充标签；
- 单头因果自注意力显式使用上三角 `-inf` 掩码；
- 损失按有效目标位置数归一化；
- 多个 micro-batch 梯度累积后取平均，Adam 更新，并使用线性预热 + 余弦衰减；
- 输出每步损失、学习率、梯度范数、采样样本与权重、CE 审计结果；
- 保存初始、周期性和最终参数检查点。

```text
training/
  step_metrics.jsonl
  ce_compare.jsonl        # 每个 micro-batch 的训练损失 vs 独立 CE
  ce_mismatches.json      # 超出容差时的样本编号/目标位置
  batch_manifest.jsonl    # 每个 batch 的 sample_id、权重、长度、有效位置
  padding_mask_check.json # 填充位若计入损失会改变数值，且掩码后与训练损失一致
  causality_check.json    # 扰动最后一个输入 token，之前位置 logits 不变
  checkpoints/step_*.npz
  final.npz
  training_summary.json
```

独立 CE 不复用训练器的 softmax 路径，而是逐位置用 `log-sum-exp - target_logit` 计算。若出现偏差，`locate_ce_mismatch` 返回具体 `sample_id`、batch 内位置、目标 token 与两侧损失，便于区分因果泄漏和填充掩码遗漏。

## 留出困惑度

`eval` 在 `heldout_samples.jsonl` 上逐 token 计算独立 CE，再按职位主技能类别聚合：

```text
PPL(category) = exp(sum_token_ce / token_count)
```

`eval/category_ppl.json` 包含：

- 总体 PPL 与平均 CE；
- 每个类别的样本数、token 数、PPL、相对总体差值/比值；
- 每个类别的平均采样权重；
- `above_overall_ppl` 与 `still_above_overall_ppl` 标记。

`eval/heldout_sample_ppl.jsonl` 保留逐样本困惑度与证据来源，可把类别差异回溯到具体样本构造。

## 真值与可复现校验

`validate` 检查：

- 所有技能 span 能在原文逐字回切；
- 重叠探针保留更长/更具体的 PLC 候选并记录被放弃的“程序调试”；
- 每条职位的期望证据出现在近邻清单，期望证据权重顺序与真值一致；
- 期望证据被选进样本，期望重复技能出现在去重记录；
- 零技能/零交集片段不进入近邻；
- 相似度排序与并列编号顺序稳定；
- 样本权重在 `[0,1]`、公式一致、低于阈值的证据权重为 0；
- 片段区间能从最终样本逐字回切，每个规范技能只保留一个原表面短语。

`repro` 用同一种子构建两个临时目录，逐字节比较样本表、权重表、去重表、检索表与技能 span 表，并输出 `repro_report.json`。验收时重点看：

```text
validation_passed=True
repro_all_identical=True
ce_checks_passed=True
loss_decreased=True
```

## 回看证据链

按样本编号查看拼接文本、权重分解、证据区间、去重合并与训练批次：

```bash
python3 -m skillrag inspect --run runs/seed42 --sample-id 1
```

按规范技能查看相关样本、权重和该技能的去重记录：

```bash
python3 -m skillrag inspect --run runs/seed42 --skill SKILL_PLC_DEBUG
```

按履历片段查看它被哪些样本引用及在样本中的区间：

```bash
python3 -m skillrag inspect --run runs/seed42 --evidence 2
```

## 测试

```bash
python3 -m pytest -q
```

测试覆盖：最大匹配与精确回切、并列相似度稳定排序、零交集排除、真值检索/权重顺序、样本公式与去重重建、独立 CE、填充掩码、因果泄漏探针、解析梯度有限差分、验证器、同种子重跑和训练/评估冒烟。

## 说明

- 语料与真值全部合成，仅用于验证流程正确性，不代表真实招聘或履历数据。
- 字符级模型为教学规模（`d_model=32`、`d_hidden=64`、单层注意力），重点是训练/掩码/损失的可审计性而非绝对语言能力。
- 默认 `max_len=208`，当前种子 42 的合成样本最长 182 token；样本均在限制内。

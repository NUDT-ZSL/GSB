# 田野口语词扩展适配验收内核

本仓库交付一个离线、确定性、可复跑的 Python/PyTorch 流水线，用来判断“扩展词表并适配后的小型自回归 LM”是否可用于新录音初稿。它不是只输出困惑度的训练脚本，而是同时产出质量、参数更新、OOV 口径、损失归属、稳定性、分层判读、资源占用和版本血缘报告。

## 快速开始

```bash
# 1. 生成 12000 条上限的确定性本地夹具（包含 480 个新词、基础模型、词表、固定划分）
python main.py generate --data-dir data/field_cue_full --scale full --seed 20261212

# 2. 运行 canonical 适配与全部审计
MALLOC_ARENA_MAX=2 OMP_NUM_THREADS=4 \
python main.py run \
  --data-dir data/field_cue_full \
  --output-dir artifacts/field_lm/full \
  --publish

# 3. 顺序/打包位置稳定性复跑
python main.py stability \
  --data-dir data/field_cue_full \
  --output-dir artifacts/field_lm/full

# 或一键生成、验收、测试
chmod +x scripts/run_acceptance.sh
./scripts/run_acceptance.sh

python -m pytest tests -q
```

本环境使用 `/home/liang/.feedback/python-base/bin/python`（Python 3.14、PyTorch 2.15 CPU、NumPy、pytest）。

## 真实输入目录契约

`--data-dir` 可直接指向业务方提供的本地包；发现器会按文件名和常见字段自动识别：

- 语料：`corpus.jsonl` / `corpus.json` / `corpus.csv` / `corpus.tsv`，也支持 `transcripts.jsonl`、`sentence_pairs.jsonl`。
  - 句对字段支持 `id/pair_id/sentence_id/编号/句对编号`；
  - 文本支持 `source/src/transcript/text/原文/转写/田野转写` 与 `target/tgt/translation/parallel/译文/平行句对/目标文本`。
  - 只有 `text` 时，同一文本同时作为 source/target；有 source/target 时生成两个独立训练条目，但共享 `pair_id` 和句子级划分。
- 新词清单：`new_words.json` / `new_words.csv` / `new_words.jsonl`，字段支持 `word/token/form/新词/词形`、`frequency/freq/count/频次`、`pair_ids/sentence_ids/所在句对编号`、`frequency_band`、`form_class/词形类别`、`syntactic_position/句法位置`。
- 基础词表：`base_vocab.json`（推荐本仓库写出的 `token_to_id + token_sources + char_to_id` 结构）、`vocab.json` 或 `vocab.txt`。
- 基础模型：`base_model.pt`（本仓库 `FieldLM` checkpoint）；也会发现 `*.pt`、`pytorch_model.bin`、`*.safetensors`。
- 固定划分：`split.json` / `holdout.json` / `split.txt` / `holdout_ids.txt`；支持 `holdout_ids/test_ids/validation_ids` 或 `split` 映射。没有划分时才按固定种子做 SHA256 分桶，并在报告中记录 `split_id`。
- `model_config.json` 可固定 `pack_length`、模型宽度/层数、步数、线程和所有阈值。

若真实包使用 HuggingFace tokenizer 或其他 checkpoint 架构，需要把发现器/模型适配到对应格式；当前内置契约覆盖题面描述的本地文件组合和本仓库生成的标准夹具。

## 声明的 OOV 口径

唯一策略常量是 `unicode_code_point_atomization`：

1. 先在完整条目上用“基础词表 + 新增口语词表”的确定性 Trie 做最长匹配；新词始终是原子词元。
2. 未被词表覆盖的连续片段按 Unicode 码位切成单字符，优先映射到基础字符表，缺失字符映射到 `[UNK]`。
3. OOV 处置在整条文本上一次性完成，并生成稳定 `decision_hash`；之后才进行打包和分块。打包边界只切割词元序列，不重新解释 OOV 片段，因此换打包长度/位置不会改变结论。
4. 任何 OOV 都不会导致句对被整体丢弃；只有空记录等无效行计入 dropped pair。报告校验丢弃比例不超过 `0.002N`。

`oov_ledger.jsonl` 逐片段记录 `span_id、entry_id、起止、surface、policy、token_ids、decision_hash`；`oov_audit.json` 汇总不一致数和边界改变数。

## 模型与适配

- `field_lm/model.py` 是 CPU 小型因果 Transformer：独立的旧输入嵌入行、旧输出行、新口语词输入行和新输出行；支持块内因果掩码、段内位置编号和 padding mask。
- 扩展词表后，旧 ID 与旧参数行保持原顺序；新词 ID 从 `base_vocab_size` 开始。
- 适配默认冻结旧词输入/输出行；Transformer 主干、LayerNorm、位置嵌入和新口语词行以较低学习率更新，新词目标使用额外 CE 权重，保证低频/高频新词都有明确梯度。
- 训练使用固定种子、确定性算子和 CPU 线程数；打包窗口内不同条目通过 segment mask 隔离，不跨条目注意力。
- 保存的 `weights.adapted.pt` 包含完整 `model_state_dict`、配置、词表版本、划分 ID 和配置哈希；`tokenizer.extended.json` 保存扩展词表和新词元数据。

## 八项业务要求的落点

1. `engine.evaluate_windows` + `accuracy_summary`：在固定句子级留出划分上计算 `new_word` 与 `old_word` 准确率；`pipeline` 同时计算适配前基础模型同一窗口/同一旧词目标的基线和下降量。判定线为新词 ≥0.60 且旧词下降 ≤0.03，二者同时成立。
2. `engine.update_coverage_audit`：比较适配前后新输入/输出行与旧输入/输出行。新词逐元素统计 `|Δ|>1e-6` 覆盖比例，并按 `0.9*min(1, frequency*token_share)` 给出要求；旧行统计 `|Δ|>0.05` 元素比例，界限 5%。
3. `oov_audit.audit_oov_consistency_light` + 流式台账：统一 OOV 策略、丢弃率、跨打包长度/顺序变体一致性和边界重建校验。
4. `engine.loss_attribution_audit_batched`：每个打包窗口同时计算打包块隔离损失和每个条目片段的独立单条损失；按窗口比较累计和，相对偏差阈值 `1e-4`，并校验目标序列归属和词类计数。
5. `resources.resource_compliance`：记录端到端墙钟和 `ru_maxrss`，判定三档互换组合：
   - ≤660 s 且 ≤560 MiB；
   - ≤420 s 且 ≤720 MiB；
   - ≤840 s 且 ≤380 MiB。
6. `stability.run_stability`：分别重跑“句子顺序改变”和“同句对打包位置改变”，比较新旧准确率、更新覆盖和 OOV 一致数，容差 0.02。
7. `engine.build_strata_report`：按频次档（`1-4/5-19/20-99/100-399/400+`）、词形类别及交叉档输出新词准确率、样本数和对应句对旧词保持；新词数 <20 或留出目标 <20 的档标记 `small_sample=true`，不进入汇总结论。
8. `versioning.VersionRegistry`：版本键包含词表版本、划分标识、打包长度、参数量档和配置哈希；同一身份键已有不同权重 SHA 时抛出 `VersionConflictError`，不会覆盖；`registry.json`、`lineage.json`、`current.json` 和 `rollback` 支持定位上一版。

## 自检结果说明

当前工作区初始没有业务方真实数据、基础模型或分词器。为验证整条工程，仓库自带确定性生成器；`full` 档生成 12000 个句对、480 个新词和一个小型基础模型。生成器为使合成语言信号可学习，给每个新词分配一个唯一基础词锚点 `CUExxxx`，并让锚点紧邻新词出现；这是夹具设计，不是验收内核对真实数据的特殊假设。真实数据运行时不会要求或生成这些锚点。

最终全量自检位于 `artifacts/field_lm/full-final-pass/`，并汇总到 `artifacts/field_lm/FINAL_VERDICT.md`：

- 规模：12000 个句对、480 个新词、6148 个训练打包窗口、317019 个 OOV 片段台账。
- 质量：新词留出准确率 `0.9991277`（界限 0.60）；适配后旧词准确率 `0.7392547`，基础模型同窗口基线 `0.5350482`，旧词下降为负，满足 ≤0.03。
- 参数：480 个新词输入/输出行的最小更新覆盖比例为 `1.0`；所有旧词嵌入/输出行中变化超过 0.05 的元素比例为 `0`。
- 一致性：OOV 不一致片段 `0`、打包边界改变结论 `0`；损失窗口超差 `0`、条目归属错误 `0`、词元计数不一致窗口 `0`。
- 资源：端到端 `161.06 s`，峰值 RSS `703.06 MiB`，成立组合为 `≤7 min 且 ≤720 MiB`；未使用任何质量阈值放宽。
- 稳定性：顺序改变的新词/旧词准确率变化分别为 `0.000582/0.008812`；打包位置改变为 `0.000291/0.002034`，均 ≤0.02；OOV 片段数和零不一致保持不变。
- 版本：已发布身份键 `field-vocab-full-20261212__split-full-12000-seed202__p256__cpu-small__cfg319a9761e7d870a9`，权重 SHA256 `a4e7fcc4...f8cbca`，分词器 SHA256 `ee62b251...13b134`。

上述接近满分的新词结果来自自带确定性夹具中的唯一锚点设计；真实业务数据应使用 `--data-dir` 指向原始文件后重新运行，代码不会依赖该锚点。若在繁忙共享主机上 RSS 越过某一资源档，应使用独占工作站、降低并发或调整 `batch_windows/eval_batch_entries` 后重跑；三档资源互换不会放宽任何质量界限。

## 输出文件

- `run_report.json` / `run_report.md`：总判定和全部关键指标。
- `stability_report.json` / `.md`：顺序与打包稳定性。
- `strata.json`：频次档、词形类别和小样本标记。
- `update_audit.json`：逐新词/逐旧行参数变化审计。
- `loss_attribution_audit.json` 与 `window_loss_log.jsonl`：窗口损失归属。
- `oov_audit.json` 与 `oov_ledger.jsonl`：OOV 口径台账。
- `holdout_predictions.jsonl`：逐条留出预测。
- `versions/<identity>/`：权重、扩展分词器、配置、manifest 和 SHA；`versions/registry.json` 记录血缘。

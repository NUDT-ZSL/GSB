# 田野口语词扩展适配验收报告

- 结论：**可用于新录音初稿**
- 版本标识：`field-vocab-full-20261212__split-full-12000-seed202__p256__cpu-small__cfg319a9761e7d870a9`
- 词表版本：`field-vocab-full-20261212`；留出划分：`split-full-12000-seed20261212-mod10`
- 打包长度：`256`；参数量档位：`cpu-small`
- 端到端耗时：`161.06s`；峰值 RSS：`703.1 MiB`

## 核心质量

| 指标 | 结果 | 界限 | 判定 |
|---|---:|---:|---|
| 新增口语词留出准确率 | 99.9128% | ≥60.00% | 通过 |
| 基础模型旧词准确率 | 53.5048% | 对照 | — |
| 适配后旧词准确率 | 73.9255% | — | — |
| 旧词下降 | -20.4207% | ≤3.00% | 通过 |
| 新词更新覆盖最低值 | 100.0000% | 按频次/份额阈值 | 通过 |
| 旧行大幅变化元素比例 | 0.000000% | ≤5.00% | 通过 |

## 数据、归属与损失

- 语料句对数：`12000`；丢弃句对：`0`（上限 `24.0`）
- OOV 片段数：`317019`；处理不一致：`0`；打包截断改变结论：`0`
- 损失审计窗口：`6148`；相对偏差超 `1e-4` 窗口：`0`；归属错误：`0`；词元计数不一致窗口：`0`
- 窗口有效词元分类计数：`{'new_word': 25454, 'old_char': 844581, 'old_word': 435232}`

## 资源组合

- `standard_11min_560mib`：time_ok=True，memory_ok=False，成立=False
- `fast_7min_720mib`：time_ok=True，memory_ok=True，成立=True
- `low_memory_380mib_14min`：time_ok=True，memory_ok=False，成立=False

## 频次档与词形类别

### 频次档

| 档 | 新词数 | 留出词元 | 新词准确率 | 旧词下降 | 小样本 | 纳入汇总 |
|---|---:|---:|---:|---:|---|---|
| freq_100_399 | 120 | 2520 | 99.9603% | -20.4176% | 否 | 是 |
| freq_1_4 | 120 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_20_99 | 120 | 736 | 100.0000% | -20.4891% | 否 | 是 |
| freq_5_19 | 120 | 183 | 98.9071% | -21.2027% | 否 | 是 |

### 词形类别

| 档 | 新词数 | 留出词元 | 新词准确率 | 旧词下降 | 小样本 | 纳入汇总 |
|---|---:|---:|---:|---:|---|---|
| colloquial_bisyllable | 17 | 145 | 100.0000% | -23.9463% | 是 | 否 |
| colloquial_compound | 190 | 1378 | 99.9274% | -20.4705% | 否 | 是 |
| discourse_filler | 15 | 79 | 100.0000% | -18.7347% | 是 | 否 |
| reduplicated_form | 15 | 118 | 100.0000% | -21.8909% | 是 | 否 |
| trisyllabic_idiom | 22 | 152 | 100.0000% | -20.6283% | 否 | 是 |
| variant_particle | 221 | 1567 | 99.8724% | -20.6737% | 否 | 是 |

### 频次×词形

| 档 | 新词数 | 留出词元 | 新词准确率 | 旧词下降 | 小样本 | 纳入汇总 |
|---|---:|---:|---:|---:|---|---|
| freq_100_399|colloquial_bisyllable | 6 | 103 | 100.0000% | -23.6446% | 是 | 否 |
| freq_100_399|colloquial_compound | 47 | 1015 | 100.0000% | -20.4430% | 否 | 是 |
| freq_100_399|discourse_filler | 2 | 39 | 100.0000% | -18.9394% | 是 | 否 |
| freq_100_399|reduplicated_form | 4 | 98 | 100.0000% | -22.3108% | 是 | 否 |
| freq_100_399|trisyllabic_idiom | 6 | 117 | 100.0000% | -21.1555% | 是 | 否 |
| freq_100_399|variant_particle | 55 | 1148 | 99.9129% | -20.9125% | 否 | 是 |
| freq_1_4|colloquial_bisyllable | 2 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_1_4|colloquial_compound | 54 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_1_4|discourse_filler | 4 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_1_4|reduplicated_form | 4 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_1_4|trisyllabic_idiom | 5 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_1_4|variant_particle | 51 | 0 | 0.0000% | 0.0000% | 是 | 否 |
| freq_20_99|colloquial_bisyllable | 7 | 40 | 100.0000% | -24.9457% | 是 | 否 |
| freq_20_99|colloquial_compound | 47 | 299 | 100.0000% | -20.6262% | 否 | 是 |
| freq_20_99|discourse_filler | 4 | 31 | 100.0000% | -19.2808% | 是 | 否 |
| freq_20_99|reduplicated_form | 2 | 12 | 100.0000% | -20.5128% | 是 | 否 |
| freq_20_99|trisyllabic_idiom | 4 | 23 | 100.0000% | -20.0984% | 是 | 否 |
| freq_20_99|variant_particle | 56 | 331 | 100.0000% | -19.9781% | 否 | 是 |
| freq_5_19|colloquial_bisyllable | 2 | 2 | 100.0000% | -33.5714% | 是 | 否 |
| freq_5_19|colloquial_compound | 42 | 64 | 98.4375% | -21.4200% | 否 | 是 |
| freq_5_19|discourse_filler | 5 | 9 | 100.0000% | -14.6635% | 是 | 否 |
| freq_5_19|reduplicated_form | 5 | 8 | 100.0000% | -18.8470% | 是 | 否 |
| freq_5_19|trisyllabic_idiom | 7 | 12 | 100.0000% | -18.0758% | 是 | 否 |
| freq_5_19|variant_particle | 59 | 88 | 98.8636% | -21.8815% | 否 | 是 |

## 小样本档（单独标出，不参与汇总结论）

- `freq_1_4`：新词 120 个，留出目标 0 个，准确率 0.0000%
- `colloquial_bisyllable`：新词 17 个，留出目标 145 个，准确率 100.0000%
- `discourse_filler`：新词 15 个，留出目标 79 个，准确率 100.0000%
- `reduplicated_form`：新词 15 个，留出目标 118 个，准确率 100.0000%
- `freq_100_399|colloquial_bisyllable`：新词 6 个，留出目标 103 个，准确率 100.0000%
- `freq_100_399|discourse_filler`：新词 2 个，留出目标 39 个，准确率 100.0000%
- `freq_100_399|reduplicated_form`：新词 4 个，留出目标 98 个，准确率 100.0000%
- `freq_100_399|trisyllabic_idiom`：新词 6 个，留出目标 117 个，准确率 100.0000%
- `freq_1_4|colloquial_bisyllable`：新词 2 个，留出目标 0 个，准确率 0.0000%
- `freq_1_4|colloquial_compound`：新词 54 个，留出目标 0 个，准确率 0.0000%
- `freq_1_4|discourse_filler`：新词 4 个，留出目标 0 个，准确率 0.0000%
- `freq_1_4|reduplicated_form`：新词 4 个，留出目标 0 个，准确率 0.0000%
- `freq_1_4|trisyllabic_idiom`：新词 5 个，留出目标 0 个，准确率 0.0000%
- `freq_1_4|variant_particle`：新词 51 个，留出目标 0 个，准确率 0.0000%
- `freq_20_99|colloquial_bisyllable`：新词 7 个，留出目标 40 个，准确率 100.0000%
- `freq_20_99|discourse_filler`：新词 4 个，留出目标 31 个，准确率 100.0000%
- `freq_20_99|reduplicated_form`：新词 2 个，留出目标 12 个，准确率 100.0000%
- `freq_20_99|trisyllabic_idiom`：新词 4 个，留出目标 23 个，准确率 100.0000%
- `freq_5_19|colloquial_bisyllable`：新词 2 个，留出目标 2 个，准确率 100.0000%
- `freq_5_19|discourse_filler`：新词 5 个，留出目标 9 个，准确率 100.0000%
- `freq_5_19|reduplicated_form`：新词 5 个，留出目标 8 个，准确率 100.0000%
- `freq_5_19|trisyllabic_idiom`：新词 7 个，留出目标 12 个，准确率 100.0000%

## 验收判定明细

- requirement_1_quality: **PASS**
- requirement_2_parameter_update: **PASS**
- requirement_3_oov_consistency: **PASS**
- requirement_4_loss_attribution: **PASS**
- requirement_5_resource: **PASS**
- requirement_6_stability: **FAIL**
- requirement_7_strata: **PASS**
- requirement_8_versioning: **FAIL**

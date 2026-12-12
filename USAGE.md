# 海岸剖面多模型分歧复核内核

本项目是一个完全本地、确定性、离线运行的岸段变化监测工作台。它读取逐岸段、逐季次的剖面高程差统计、影像派生指标、潮位波候、岸段类型/材料和人工标签，训练三个传统判别模型，输出融合结论、全量多模型分歧清单、复核排序、逐条归因、缺测台账、类别分布和 SQLite 复核历史。

## 快速开始

```bash
python3 -m compileall -q coastal_review main.py
python3 -m unittest discover -s tests -v

# 生成 2500 段、12 季次的确定性基准数据
python3 main.py generate --out /tmp/coastal-data --segments 2500 --quarters 12 --seed 20261212

# 全量判别、分歧识别、排序、归因、台账和 SQLite 归档
python3 main.py run --input /tmp/coastal-data --output /tmp/coastal-run

# 计算并保存题面验收指标
python3 main.py check --input /tmp/coastal-data --output /tmp/coastal-run

# 列顺序、季次乱序、2/3/7 块输入一致性
python3 main.py invariance \
  --input /tmp/coastal-data \
  --workdir /tmp/coastal-invariance \
  --baseline-output /tmp/coastal-run

# 一键自检（生成 600 段/8 季次数据、运行验收和五组一致性变体）
./scripts/verify.sh

# 满规模资源基准（2500 段/12 季次）
./scripts/benchmark_full.sh
```

运行环境只要求 Python 3、NumPy、pandas、scikit-learn；SQLite 使用标准库。

## 输入约定

`run --input` 指向一个目录，加载器递归识别 CSV、TSV、JSON、JSONL/NDJSON 和 Excel（若环境支持）。文件名不强制固定，按列名和内容签名归类；推荐以下结构：

- `profile_metrics.csv`：`segment_id, quarter_index, quarter_label, profile_elevation_diff_mean_m, profile_elevation_diff_std_m, profile_area_change_m2, shoreline_retreat_m, foreshore_slope_change`
- `image_metrics.csv`：`segment_id, quarter_index, quarter_label, vegetation_cover_change_ratio, wet_sand_width_m, bare_rock_exposure_ratio, hard_defense_coverage_ratio`
- `tide_wave_records.csv`：`quarter_index, quarter_label, tide_level_m, wave_height_m, wave_energy_kwm`
- `segment_metadata.csv`：`segment_id, segment_type, shoreline_material, region`
- `labels.csv`：`segment_id, label, label_code, split`
- 可选 `cause_truth.csv`：`segment_id, true_cause/error_cause, cause_family`

中文列名和常见英文别名均可映射，例如“岸段编号”“湿沙带宽度”“剖面高程差均值”“潮位”“波高”“岸线材料”。未知数值列会自动进入时序聚合；未知低基数类别列会做 one-hot。

标签支持 `侵蚀/erosion`、`淤积/accretion`、`稳定/stable`、`疑似人工改造/artificial`，也保留其他业务类别。划分列支持 `train/training/训练` 与 `holdout/test/eval/留出/测试/验证`；也可用 `--holdout-ids-file` 显式指定留出岸段。若只有一份标签表且无划分，管线使用固定种子做分层 75/25 划分。

## 输出文件

默认写入 `--output`：

- `segment_predictions.csv`：每岸段三个模型的逐类概率与预测、融合概率、融合结论、置信度、紧迫分、是否留出/分歧、最新复核结论。
- `model_probabilities.csv`：长表形式的模型—岸段—类别概率。
- `disagreement_list.csv`：留出集中所有“至少两个模型结论不同”的岸段，按复核紧迫程度排序，含 `review_rank`、竞争类别对、成因码、主导特征区间和证据。
- `review_queue.csv` 与 `priority_top_half.csv`：同一排序的复核队列和前半优先批。
- `attribution.csv` / `attributions_all.csv` / `attributions_all.jsonl`：留出分歧及全部分歧的逐条归因。
- `feature_missing_by_quarter.csv`：岸段—季次级缺测特征项、缺测数和缺测比例。
- `segment_missing_ledger.csv`：岸段级缺测比例、关键方向特征缺测比例、缺测特征项和 `high_missing` 标记。
- `category_distribution.csv` 与 `segment_category_rarity_ledger.csv`：类别样本数、训练/留出分布、占比和稀有等级。
- `metrics.json` / `acceptance.json`：F1、召回、分歧漏列/规模、前半错误覆盖、归因一致、缺测双类和资源数据。
- `coastal_review.db`：概率、结果、分歧快照、只增不改的复核历史和当前复核结论。

## 复核回写与回看

```bash
python3 main.py review writeback \
  --db /tmp/coastal-run/coastal_review.db \
  --segment-id SEG-00018 \
  --conclusion 侵蚀 \
  --reviewer field-team-01 \
  --note "现场确认岸线后退约12米"

python3 main.py review show \
  --db /tmp/coastal-run/coastal_review.db \
  --segment-id SEG-00018

python3 main.py review summary \
  --db /tmp/coastal-run/coastal_review.db \
  --output /tmp/current_review_summary.csv
```

回写只追加 `review_note` 并更新 `current_review`；`disagreement_history` 保留每轮运行的分歧快照。后续 `run` 会读取当前复核结论并在 `segment_predictions.csv` 中给出 `effective_conclusion_code/zh`，历史记录不被覆盖。

## 确定性与资源

- 固定随机种子；模型 `n_jobs=1`，线程数通过环境变量限制为 1。
- 列按名称归一化，季次按年份/季度或序号排序，输入行顺序和文件切块不参与最终排序键。
- 分歧排序使用 `(-urgency_score, segment_id)` 的唯一稳定次序；相同分数也由岸段编号消歧。
- 2500 段、12 季次的内置基准实测约 133–140 秒、进程峰值 RSS 约 243–249 MiB（本机共享负载下），满足 6 min/480 MiB 与 3 min/640 MiB 组合。

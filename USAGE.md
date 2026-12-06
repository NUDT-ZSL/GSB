# 货架陈列联合排序内核 — 使用与验收说明

面向连锁零售饮料货架的离线分析流水线：固定种子生成带「高曝光低转化」植入坑位的曝光样本，
构造分桶特征，训练点击/转化两路概率模型，做保序校准与稀疏桶回退，合成转化约束联合排序，
输出 AUC / 分桶校准误差 / 分组 NDCG / 翻转清单 / 下滑归因 / 跨轮对照，并提供独立复算校验器。

全程仅依赖 Python 3.9+ 与 NumPy（标准库除外），不访问任何外部服务；同一份样本与配置重跑，
特征矩阵、`metrics.json`、`face_ranking.csv`、`holdout_scores.csv` 字节级一致
（`run_pipeline.py` 内置重跑哈希比对）。

## 1. 环境准备

```bash
bash setup_env.sh          # 检查 python3 与 NumPy，缺失时 pip install -r requirements.txt
python3 -c "import numpy; print(numpy.__version__)"
```

当前工作环境已具备 Python 3.14.4 + NumPy 2.5.5。

## 2. 一键端到端验收（推荐）

```bash
python3 run_pipeline.py            # 默认 seed=20261207；加 --skip-rerun 可跳过重跑比对
```

该脚本依次执行：

1. 生成 r1 基线样本与分桶配置 `data/config/buckets_r1.json`（分位点 0.2/0.4/0.6/0.8，5 桶）；
2. 运行 r1 内核 → `data/snapshots/round_r1/`；
3. `verify_kernel.py` 独立复算 r1（84 项检查）；
4. 重跑 r1 内核并比对三个核心产物哈希（确定性 + 快照整体替换）；
5. 生成 r2 调整排面样本：应用 `config/layout_adjust_r2.json`（拆除 3 个稀释坑位的同类邻接），
   并切换分桶口径 `data/config/buckets_r2.json`（分位点 0.25/0.5/0.75，4 桶）；
6. 运行 r2 内核并 `--prev-round r1` 产出跨轮对照 → `data/snapshots/round_r2/round_diff.*`；
7. `verify_kernel.py` 独立复算 r2（80 项检查）；
8. 打印验收汇总，全部通过时退出码 0 并输出 `最终验收: PASS ✅`。

完整运行日志：`data/pipeline_run.log`。

## 3. 分步命令

```bash
# —— r1 基线 ——
python3 shelf_gen.py --seed 20261207 --round r1 \
    --bucket-config data/config/buckets_r1.json --quantiles 0.2,0.4,0.6,0.8
python3 shelf_kernel.py --seed 20261207 --round r1 \
    --bucket-config data/config/buckets_r1.json
python3 verify_kernel.py --seed 20261207 --round r1

# —— r2 调整排面 + 新分桶口径，读回 r1 快照做名次/口径对照 ——
python3 shelf_gen.py --seed 20261207 --round r2 \
    --bucket-config data/config/buckets_r2.json --quantiles 0.25,0.5,0.75 \
    --adjustment config/layout_adjust_r2.json
python3 shelf_kernel.py --seed 20261207 --round r2 \
    --bucket-config data/config/buckets_r2.json --prev-round r1
python3 verify_kernel.py --seed 20261207 --round r2
```

不带参数运行 `python3 shelf_gen.py` / `python3 shelf_kernel.py` 等价于上述 r1 默认命令
（`--seed 20261207 --round r1 --bucket-config data/config/buckets_r1.json`）。

常用可选参数：

- `shelf_gen.py --n-samples 26000`：样本行数；`--adjustment <json>`：排面调整方案（槽位→商品重分配）。
- `shelf_kernel.py --w-click 0.35 --w-conv 0.65`：覆盖配置中的两路约束权重（内部归一化）；
  `--l2 1e-4`：logistic 岭正则；`--prev-round r1`：跨轮对照。
- `verify_kernel.py --tol 1e-7`：指标一致容差；`--no-feature-check`：跳过特征矩阵重建哈希核对。

## 4. 数据与产物

```
data/
  config/buckets_r1.json, buckets_r2.json     # 分桶配置（边界=训练样本固定分位点 + 校准/权重/指标参数）
  samples/exposures_seed<seed>_round<r>.csv    # 曝光样本（含不对称转化标签）
  samples/pit_plan_seed<seed>_round<r>.json    # 植入坑位：坑位编号、商品编号、机制、邻接、对照底层
  snapshots/index.json                         # 轮次版本索引（config/sample sha、整体替换语义）
  snapshots/round_<r>/
      round_manifest.json        # 轮次清单：输入 sha、全部产物 sha、版本信息
      bucket_config.json         # 当轮使用的分桶配置副本（版本持久化）
      feature_spec.json          # 词表/标准化统计/列顺序
      model_click.json/model_conv.json   # IRLS logistic 系数
      calibration_click.json/calibration_conv.json  # PAVA 块 + 10 桶可靠度表 + 回退事件 + 核对
      calibration_bins.csv       # 两路 × 每概率桶：频次/原始均值/校准均值/偏差/稀疏/回退来源
      holdout_scores.csv         # 留出集逐行两路原始/校准分数（独立复算输入）
      face_ranking.csv           # 56 个商品×陈列位排面：特征桶、两路分数、联合分、各类名次、留出相关度
      flips.csv                  # 单点击名次 → 联合名次全量翻转清单（原名次/联合名次/方向/是否植入坑位）
      pit_check.json             # 植入坑位逐个核对（是否被压低、名次、分数）
      pit_attribution.json       # 植入机制 vs 归因结论一致性
      attribution.json/.csv/.md  # 被压低排面逐项归因（主导原因 + 支撑数值 + 中文叙述）
      metrics.json               # AUC/ECE/Brier、校准核对、全局与分组 NDCG、权重敏感性
      round_diff.json/.csv/.md   # （r2）逐槽 r1→r2 分数/名次/来源分类 + 坑位商品跨轮轨迹
      report.txt                 # 内核中文报告（与控制台输出一致）
  verify/verify_seed<seed>_round_<r>.json  # 独立复算报告（逐项 PASS/FAIL）
```

## 5. 方法与口径

- **输入表示（要求 1）**：商品图文属性（`image_quality/text_appeal/price` 标准化）、
  曝光量与层高按配置分位点边界做 one-hot 分桶（`exp_bucket_*`、`height_bucket_*`）、
  `eye_level` 视线高度标志、商品品类 one-hot、左右邻接品类交叉组合 `left×right` one-hot、
  以及同类邻接标志 `adj_same_left/right/count`。关联键 `face_key=slot_id|product_id`、
  `slot_id`、`product_id` 全程保留在产物中。边界由生成器仅用 `split=train` 样本的分位点算出并写入配置，
  内核与校验器都只读取配置边界，因此同样本+配置的特征矩阵完全确定。
- **不对称标签（要求 2）**：`clicked` 全样本有标签；`converted` 仅在 `clicked=1` 的行有 0/1 观测，
  其余行 CSV 中为空且 `conv_observed=0`，明确标注「未观测转化」，转化模型只在 `conv_observed=1`
  的点击样本上训练，绝不作为负样本。
- **模型（要求 2）**：纯 NumPy 的 L2 正则 logistic，IRLS/Newton 求解（确定性、无随机初始化）。
- **校准与回退（要求 3）**：对两路原始分数分别做并列感知的 PAVA 保序回归；输出固定宽度 10 个概率桶的
  实际频次、校准前后桶均概率与可靠度偏差；`count < min_bin_samples(60)` 或空桶标记 `sparse`，
  回退到最近的充足相邻桶映射并记录 `fallback_source_bin`。校准集加权可靠度偏差校准后不增大
  （r1：点击 0.00142→0.00000，转化 0.00146→0.00007）；另在留出集报告 raw/cal 的 ECE 作为泛化复核。
- **联合排序与翻转（要求 4）**：`joint = w_click·click_cal + w_conv·conv_cal`
  （默认 0.35/0.65，和归一化）；名次按分数降序、`face_key` 升序确定性破并列。
  `flips.csv` 逐项给出 `rank_click`（原名次）、`rank_joint`（联合名次）、`rank_delta` 与
  `movement=pushed_down/moved_up/same`，并标注是否植入坑位。
- **评估（要求 5）**：留出集（生成器按种子 80/20 划分）上独立计算两路 AUC（Mann-Whitney 平均秩）、
  固定 10 桶与分位 10 桶 ECE、Brier；排序相关度取**留出集每曝光转化数**
  `n_converted_holdout / n_impressions_holdout`（转化事件只可能发生在点击后，计数口径无偏），
  按陈列位分组（主分组为语义层高 `layer_id`，另给曝光量分桶、层高分桶两种视角）计算 NDCG@10 与 NDCG(all)，
  并扫描 `w_conv∈{0.3,0.5,0.65,0.8,0.9,1.0}` 的权重敏感性。
- **归因（要求 6）**：对联合名次下压 ≥2 位的排面，用转化模型的特征组消融 logit 贡献
  （邻接组 `adj_combo:* + adj_same_*`；层组 `height_bucket:* + eye_level`）为主证据，
  辅以：商品与左右邻接商品的图文/价格特征差值与同类标志、按同类邻接数与层高分桶的训练 CVR 梯度
  （含控制邻接后的层间差、视线层内稀释梯度）、以及同品跨层对照排面的留出平滑 CVR 差；
  按证据强度规则判定 `adjacency_dilution / layer_height / mixed`，`attribution.md` 给出逐项中文结论与数值。
- **轮次版本（要求 8）**：每轮快照经暂存目录→整目录替换原子提交（不拼接新旧轮次），
  `round_manifest.json` 与 `snapshots/index.json` 记录轮次、配置/样本 sha 与文件哈希；
  r2 内核读回 `round_r1/face_ranking.csv` 与 `bucket_config.json`，按 `slot_id` 连接，
  逐槽比较原始上下文字段、用新配置边界把上一轮数值重新分桶识别口径漂移，
  将变动来源分为 `layout`（排面本身：商品/邻接/层高/曝光变化）、`feature_caliber`（分桶口径变化）、
  `layout_and_feature_caliber`、`model_refit`、`unchanged`，并给出植入坑位商品的跨轮多排面轨迹。
  生成器把「货架世界」（商品属性、基础铺货、曝光量、槽位噪声）绑定到 `--seed`，
  轮次流只决定新一轮观测标签，因此 r1/r2 是同一货架在「调整排面 + 换分桶口径」下的可对照重播。

## 6. 固定种子 20261207 的参考结果（验收基线）

一键流水线最终输出 `最终验收: PASS ✅`：

- 独立复算：r1 `0/84` 失败、r2 `0/80` 失败（AUC/ECE/NDCG/名次/翻转/特征哈希/权重网格全部一致）。
- 植入坑位（`data/samples/pit_plan_seed20261207_roundr1.json` 记录编号）在联合排序中全部被压低，
  平均名次 **3.5 → 26.0**：

| 坑位 | 机制 | 排面 | 点击名次 | 联合名次 | 变动 |
|---|---|---|---:|---:|---:|
| PIT-D1 | 邻接稀释（左右同类茶叶） | `L2-B02|P-TEA-01` | 1 | 27 | +26 |
| PIT-D2 | 邻接稀释（左右同类咖啡） | `L2-B05|P-COFFEE-01` | 2 | 34 | +32 |
| PIT-D3 | 邻接稀释（左右同类苏打） | `L2-B08|P-SODA-01` | 5 | 36 | +31 |
| PIT-L1 | 视线层高不利（底层同品对照） | `L2-B00|P-WATER-01` | 3 | 18 | +15 |
| PIT-L2 | 视线层高不利（底层同品对照） | `L2-B10|P-JUICE-01` | 4 | 16 | +12 |
| PIT-L3 | 视线层高不利（底层同品对照） | `L2-B12|P-DAIRY-01` | 6 | 25 | +19 |

- 留出集：点击 AUC≈0.714，转化（仅点击子集）AUC≈0.735。
- 层分组 NDCG@10 宏观：单点击 0.7435 → 联合 0.9070，四个层高分组在默认权重下全部改善；
  曝光量分桶视角下最低曝光桶 `0` 小幅变差（Δ≈-0.020）；权重扫描到纯转化 `w_conv=1.0` 时
  `lower` 层转为变差、全局 NDCG@10 回落至 0.554——说明转化约束过强会牺牲点击漏斗信号，
  默认 0.35/0.65 位于权衡较优点。
- 坑位归因与植入机制 6/6 一致：3 个稀释坑位判为 `adjacency_dilution`（邻接 logit 贡献与同类 CVR 梯度主导），
  3 个层高坑位判为 `layer_height`（层组 logit 贡献 + 底层同品对照 CVR 差主导）。
- r2 调整后三个稀释坑位同类邻接数归零，其转化校准分回升（如 `L2-B08|P-SODA-01` conv_cal 0.021→0.144、
  联合名次 36→16）；跨轮对照识别出 11 个上下文变化槽位（6 个重排邻位 + 5 个受影响坑位），
  其余槽位的桶号漂移/名次变化归因于分桶口径版本与模型重训。

## 7. 独立复算说明

`verify_kernel.py` 不导入内核指标函数，而是用独立编写的 AUC/ECE/NDCG/秩实现，
从 `holdout_scores.csv`、`face_ranking.csv` 与原始样本 CSV 重新计算并与 `metrics.json` 比对
（容差 `1e-7`，实际差多在 `1e-12` 以内）；同时核对名次与分数排序、翻转台账、
植入坑位压低结论，并用快照内 `feature_spec.json + bucket_config.json` 重建训练特征矩阵、
两次重建哈希一致且等于内核记录的 `feature_matrix_sha256`。校验报告写入
`data/verify/verify_seed<seed>_round_<r>.json`，失败时退出码为 1。

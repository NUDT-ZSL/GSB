# 早期话题热度预测（可复现分析流水线）

基于话题出现后 6 小时的传播事件序列，预测未来 24 小时的归一化热度（`[0,1]`）。
全部数据由带固定随机种子的本地生成器产出，无需外部账号或线上数据；同一
种子下所有 CSV/JSON 产物逐字节可复现。

## 环境准备（WSL Ubuntu）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # numpy / pandas / scikit-learn
```

## 一键运行

```bash
# 生成数据并完成全部分析（数据路径与种子均为参数）
python3 -m heat_prediction.cli all \
  --data-dir artifacts/data --out-dir artifacts/run_seed42 --seed 42

# 也可以分两步执行
python3 -m heat_prediction.cli generate --data-dir artifacts/data --seed 42
python3 -m heat_prediction.cli analyze  --data-dir artifacts/data \
  --out-dir artifacts/run_seed42 --seed 42

# 验收测试（小样本、确定性、逐字节复现校验）
python3 tests/acceptance_test.py
```

## 关键设计与口径

- **去重与时间窗**：以 `event_id` 去重、首条保留；早期窗口为闭区间
  `[t0, t0+6h]`；时间桶用 `floor((t-t0)/w)` 的半开区间，窗口端点归入最后
  一桶，口径见 `heat_prediction/dedup.py`。
- **特征族**：1/2/3/6 小时时间窗计数、半衰期 2 小时的指数衰减热度、粉丝量
  分位数、内容类型占比、转发/引用图层级深度与悬空边比例、1 小时滑动峰值，
  详见 `docs/feature_dictionary.md`。
- **类别对齐**：训练批次定义标准词表，留出批次的别名（如 `plat-alpha`、
  `link`）映射回标准值，无法映射的值统一落 `__UNK__` 并写入
  `encoding_alignment_report.csv`；账号等高基数字段采用平滑目标编码，训练集
  使用 5 折 out-of-fold 估计防泄漏，未见账号回退全局均值。
- **缺失与冷启动**：`followers=-1` 用训练集中位数填充并保留缺失指示；冷启动
  账号不删除，通过 `cold_account_ratio`、`account_unseen_ratio` 显式编码，填充
  规则落 `*_fill_log.csv`。
- **受限交叉特征**：仅取 `interactions.py` 白名单中的两两乘积，命名
  `left__x__right`，最多保留 8 个；用训练集 5 折 CV 的 R² 增益筛选，被淘汰
  组合在 `cross_feature_selection.csv` 标注 `rejected:*` 原因。
- **模型与早停**：`GradientBoostingRegressor`（学习率 0.05、深度 3、叶样本
  8、子采样 0.85），在留出窗口上按 staged RMSE 手动早停（耐心 25 轮），
  最终以选定迭代次数重训；超参数与早停曲线分别落 `hyperparameters.json`、
  `early_stop_curve.csv`。
- **基线与区间**：标准化岭回归作为线性基线；预测区间用 0.1/0.9 分位数 GBT，
  并附残差正态区间对照，报告经验覆盖率与平均宽度。
- **重要性双口径**：留出集置换重要性（10 次重复）与树分裂增益并列输出于
  `feature_importance.csv`。
- **误差归因与稳定性**：最坏的 10 个话题按 `burst_spike` / `feature_missing`
  / `cold_start_accounts` / `encoding_drift` 打标；`batch_stability.csv` 给出
  分平台 RMSE 及训练/留出泛化差距。

## 固定种子下的参考结果（seed=42，240/120 话题）

- GBT 留出 RMSE 0.0475 / MAE 0.0366，岭基线 RMSE 0.0521，树模型增益为正。
- 早停选定 142 棵树；分位数区间经验覆盖率约 0.71（名义 0.80）。
- 置换重要性最高的是交叉特征 `link_rate__x__platform_P0`，与生成器中
  “影响力 × 链接/平台”的交互律一致。

## 代码结构

```
heat_prediction/
  config.py        # 全部固定超参与口径
  data_gen.py      # 已知热度生成律的确定性传播序列
  dedup.py         # 去重与时间窗边界
  features.py      # 话题级特征构建
  encoding.py      # 类别对齐 / one-hot / 目标编码
  interactions.py  # 受限交叉特征与 CV 筛选
  models.py        # GBT 早停、岭基线、分位数模型
  intervals.py     # 预测区间与覆盖率
  importance.py    # 置换重要性与分裂增益
  attribution.py   # 误差归因与批次稳定性
  pipeline.py      # 端到端编排
  cli.py           # 命令行入口
tests/acceptance_test.py
docs/feature_dictionary.md
```

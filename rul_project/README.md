# RUL 剩余寿命预测流水线

面向泵组/压缩机多传感器监测数据的剩余使用寿命（RUL）估计项目：
逐窗口点估计 + 分位数预测区间 + 覆盖率校准 + 维护优先级排序 + 高误差设备归因。
全部数据由内置确定性生成器合成，不依赖外部数据库或网络服务。

## 环境

- Linux (WSL Ubuntu), Python 3
- 依赖：`numpy`、`scikit-learn`、`pandas`（见 `requirements.txt`）

## 运行

```bash
python run_pipeline.py --seed 42 --out outputs   # 完整流程（约 20 秒）
python check_acceptance.py --out outputs         # 验收核对（含重跑一致性）
```

固定配置下两次运行输出逐字节一致（所有随机源均由 `--seed` 派生）。

## 输出目录结构

```
outputs/
├── data/            sensors.csv（长表传感器读数）、events.csv（投运/失效/截尾事件表）
├── splits/          manifest_by_split.csv、manifest_by_unit.csv（各切片设备集合与窗口时刻范围）
├── features/        imputation_medians.csv（训练集中位数填充值）
├── models/          model_comparison.csv（分组验证 vs 随机划分参考）、selected_model.txt
├── predictions/     holdout_predictions.csv、validation_predictions.csv（逐窗口 q10/q50/q90 及校准值）
├── calibration/     quantile_shifts.csv、coverage_report.csv、coverage_by_runtime_bin.csv
├── priority/        priority_list.csv（优先级分值与排序理由）
├── attribution/     unit_error_ranking.csv、top_units_driver_features.csv、<unit>_error_evolution.csv
└── run_metadata.json
```

## 关键设计

- **防泄漏切分**：按设备（而非窗口）划分 train/val/test；窗口特征只使用
  `time_h <= window_end_h` 的读数，天然因果。`model_comparison.csv` 同时给出
  朴素随机窗口划分的参考指标（偏乐观，仅作对照，不参与选型）。
- **特征工程**：各通道在窗口内重采样到统一 12h 网格后聚合，统计量包括
  均值/标准差/最值/末值、滚动斜率与退化速率（斜率/水平）。不同采样频率
  （2h/4h/6h/8h）的通道因此对齐。
- **缺失通道**：窗口内样本不足的通道统计量置 NaN 并置 `<channel>_missing`
  指示位，NaN 用训练集中位数填充（验证/留出统计量不参与预处理）。
- **短历史设备**：观测时长不足一个完整窗口（720h）的设备不产生样本，
  在 `run_metadata.json` 的 `short_history_excluded_units` 中列明。
- **模型选型**：Ridge 与梯度提升（GBR）在按设备分组的验证集上比较
  MAE/RMSE/MedAE/偏差，以分组验证 MAE 选型。
- **分位数预测**：GBR quantile loss 输出 0.1/0.5/0.9 分位数，
  通过累积截断保证单调不交叉。
- **校准**：在验证集上拟合各分位数的加性位移（conformal 风格），
  应用于留出集；`coverage_report.csv` 给出校准前后覆盖率对照，
  `coverage_by_runtime_bin.csv` 给出按运行时长分档的覆盖率与 MAE。
- **优先级**：分值 = 0.5×校准后点估计 + 0.5×校准后区间下界（越低越紧急），
  按设备最新窗口排序，含截尾设备（真实 RUL 未知，仅作预测）。
- **归因**：留出集 MAE 最高的若干设备，输出其特征相对训练分布的
  z-score 主因（含工况）、以及误差随时间轴的演变文件。

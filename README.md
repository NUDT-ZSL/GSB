# 电池循环老化异常分流离线流水线

把逐循环的电压/电流/温度采样序列转换为每块电池的异常概率、可复演送检排序与
处置建议。全流程纯本地运行，所有随机性由固定整数种子 `SEED=20240607` 驱动，
重复执行结果逐位一致。

## 环境准备

```bash
python3 -m pip install -r requirements.txt   # numpy / scikit-learn / pandas / matplotlib / pytest
```

无需联网，持久化仅使用标准库 `sqlite3`，不依赖外部数据库服务。

## 运行方式

```bash
python3 scripts/generate_data.py     # 仅生成试验批次/循环段/代价表到 data/raw/
python3 scripts/run_pipeline.py      # 一键完整流水线
python3 scripts/independent_check.py # 仅用标准库独立复算并逐项比对
python3 scripts/query_cell.py C015   # 按试验编号回查 SQLite 处置画像
python3 -m pytest                    # 15 项测试（确定性/回退/决策/端到端）
```

## 工程结构

- `battery_anomaly/synthetic.py`：固定种子批次（60 块电池、30 循环、4 分段），
  异常早期信号（平台压降、恒流段缩短、末段温升加快、容量衰减）以轻微量级注入，
  含两块确定性缺失窗口电池用于验证回退规则。
- `battery_anomaly/features.py`：等间隔重采样（128 点网格）+ 四项特征分窗统计，
  纯确定性 NumPy 运算；缺失窗口按"列中位数 -> 0.0"固定回退。
- `battery_anomaly/preprocess.py`：RobustScaler 稳健标准化，IQR 近零方差置 0，
  |Pearson 相关|>0.90 时按固定名称顺序剔除冗余特征。
- `battery_anomaly/modeling.py`：人工确认样本全部入训练集，其余分层 60/40 留出；
  固定 `random_state` 的随机森林输出异常概率、留出 ROC AUC 与 10 箱概率直方图。
- `battery_anomaly/calibration.py`：仅在留出集拟合等渗回归，输出校准前后
  ECE/MCE 与逐箱偏差表（校准拐点持久化到 SQLite）。
- `battery_anomaly/decision.py`：期望代价 `送检=(1-p)·C_FP`、
  `留服役=p·C_FN`（C_FP=20、C_FN=100），阈值网格搜索、混淆矩阵、代价加权
  误检率、三口径分流对比与稳定排序（概率差 ≤1e-6 并列，按编号升序）。
- `battery_anomaly/persistence.py`：12 张表的 SQLite 库，按批次+编号回查。
- `battery_anomaly/reporting.py`：ROC、概率直方图、校准曲线、代价网格四张图
  与 `reports/summary.md`。
- `scripts/independent_check.py`：不导入主流程、仅用 `sqlite3`/标准库，
  从混淆矩阵复算期望/实现总代价、代价加权误检率与 ECE/MCE，输出
  `data/results/independent_check.json` 偏差分布。

## 三种处置口径

- `raw_fixed`：未校准概率，固定阈值 0.5；
- `calibrated_fixed`：等渗校准概率，固定阈值 0.5；
- `cost_optimal`：校准概率上按代价表网格搜索的最优阈值（推荐口径）。

逐块差异来源标注为校准偏移、代价权重、排序临界或其组合，见
`data/results/policy_comparison.csv`。校准只重排概率数值尺度、不改变排序，
因此固定 0.5 阈值在校准前后含义不同；正式送检名单应使用校准概率上的代价最优
阈值，而不是沿用 0.5。

## 输出产物

- `data/raw/`：`cells.csv`（含真值标签/人工确认标记）、`segments.csv`、
  `cost_table.csv`、`waveforms.npz`、`meta.json`。
- `data/results/`：特征与回退标记、概率与三口径决策、排序、临界电池、
  校准分箱、代价网格、`run_summary.json`、`battery_anomaly.sqlite`、
  独立复算结果。
- `reports/`：四张 PNG 图与 Markdown 汇总报告。

## 验收对照

- 内嵌真值核对：`run_summary.json` 与 SQLite `evaluation`/`cost_thresholds`
  表给出 AUC、混淆矩阵与代价指标；
- 独立复算：`independent_check.py` 默认 25 项比对，最大偏差为浮点误差量级
  （~1e-14），全部通过即确认一致。

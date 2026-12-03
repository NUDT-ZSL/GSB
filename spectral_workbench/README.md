# 光谱实验室 · 反事实复核工作台（Spectral Counterfactual Workbench）

面向光谱实验室的本地工作台：读取固定种子合成的光谱数值特征（峰位、峰高、半高宽、基线斜率）
与材料类别标签，训练梯度提升树集成分类器给出类别概率；对每个留出样本搜索**最小改动反事实**
（翻转预测类别、改动特征数最少、加权改动幅度最小），再按仓库内仪器量程表与物性约束表
判定反事实能否实际执行；最后输出去重排序的归因清单与可交互 Flask 审阅视图。

无外部数据库、无网络服务依赖；样本、曲线、模型与全部结论均由固定种子脚本在仓库内生成。

## 快速开始

```bash
cd spectral_workbench

# 1) 准备环境（创建 .venv 并安装 numpy / scikit-learn / Flask / pytest）
bash setup_env.sh
# 或直接使用已具备依赖的 Python 3.10+：
python3 -m pip install -r requirements.txt

# 2) 一键：生成样本 → 训练/反事实/评分 → 两次重跑差异报告 → 测试
bash scripts/run_all.sh

# 3) 启动交互工作台
python run.py            # 打开 http://127.0.0.1:5000
```

也可以分步执行：

```bash
python -m spectra_lab.seed_data       # 仅生成 data/spectra_samples.csv 与曲线 JSON
python -m spectra_lab.pipeline       # 训练 + 反事实 + 约束 + 评分 + 归因清单 → outputs/
python -m spectra_lab.rerun_check     # 两次独立重跑，写 outputs/diff_report.md / .json
python -m pytest tests/ -q            # 9 项验收测试
```

## 目录结构

```
spectral_workbench/
├── run.py                         # Flask 本地运行入口（python run.py）
├── requirements.txt / setup_env.sh
├── config/
│   ├── instrument_ranges.json     # 仪器量程表：峰位可调区间、峰高上限、半高宽下限、斜率量程
│   ├── physical_constraints.json  # 物性约束表：峰位顺序不可颠倒、基线斜率符号不可反向
│   └── model_config.json         # 固定种子、切分、分箱、GBDT、搜索步长/权重、评分参数、类别
├── spectra_lab/
│   ├── seed_data.py               # 固定种子合成样本（含 12 条非法行 + 10 个定向探针）与曲线
│   ├── curves.py                  # 高斯峰+基线曲线合成 / 反事实曲线重建
│   ├── validation.py              # 输入逐条校验，业务码异常记录（拒绝路径）
│   ├── features.py                 # 峰位等宽分箱编码 + 峰高强度 VarianceThreshold 方差筛选
│   ├── model.py                   # 固定种子 GBDT 集成（3 成员概率平均）+ 混淆矩阵/指标
│   ├── counterfactual.py          # 分箱空间受限逐步扰动、逐层 k=1..3 最小改动搜索
│   ├── constraints.py             # 仪器量程 + 物性约束逐项判定，拒绝原因含约束名与阈值
│   ├── scoring.py                 # 加权欧氏距离 + 单调可行性评分（两项分量）
│   ├── attribution.py             # 按预测类别汇总、评分降序、相同改动集合去重
│   ├── pipeline.py                # 端到端编排与 CLI（--output-dir 可隔离运行）
│   ├── rerun_check.py             # 两次运行递归字段比对 + 差异报告
│   └── web/
│       ├── app.py                 # Flask JSON API
│       └── templates/index.html, static/app.js, static/styles.css  # 原生 JS 交互视图
├── scripts/                       # generate_data / run_pipeline / rerun_check / run_all
├── tests/                         # pytest 验收测试（含 Flask test_client）
├── data/                          # 生成的 CSV、光谱曲线 JSON、生成清单
└── outputs/                       # 全部产物（见下），rerun_a/rerun_b 为一致性比对两次运行
```

## 产物说明（`outputs/`）

- `anomalies.json` / `anomalies.csv`：被逐条拒绝的非法输入，含 `sample_id`、`field`、
  `business_code`（`DATA_E_MISSING_PEAK_POSITION` / `DATA_E_NEGATIVE_FWHM` /
  `DATA_E_PEAK_HEIGHT_OUT_OF_RANGE`）、原始值与阈值。
- `predictions.json`：留出集每条样本的真实/预测类别与四类概率。
- `model_metrics.json`：准确率、混淆矩阵（含中文标签）、各类别 P/R/F1。
- `feature_engineering.json`：等宽分箱边/箱宽、方差筛选报告、模型特征顺序。
- `counterfactuals.json`：每个留出样本的最小反事实：逐条改动（原值/新值/方向/箱号）、
  翻转前后概率与置信增量、搜索统计、完整约束判定与拒绝原因、评分分量。
- `attribution_list.json`：去重排序后的归因清单（`ATTR-0001…`），含原始类别、目标类别、
  改动特征、加权距离、置信度变化、可行性评分与两项分量、逐项判定、拒绝原因、同配方样本。
- `run_summary.json`：计数、主线“磷酸盐→硅酸盐”案例、业务码/约束码计数。
- `diff_report.md` / `diff_report.json`：两次独立重跑的逐字段差异位置（固定种子下为 0）。

## 关键设计与验收对照

- **固定种子与可复现**：`master_seed=20261204` 贯穿数据生成、分层切分
  （`train_test_split(stratify=…, random_state=…)`；`CASE-*` 定向探针固定进入留出集）、
  3 个 GBDT 成员种子与曲线噪声。`python -m spectra_lab.rerun_check` 用两个独立子进程重跑，
  递归比对 8 个清单 JSON，差异位置写入 `outputs/diff_report.md`；当前结果为 **0 处差异**。
- **最小改动搜索**：在等宽箱序号空间（峰位按 10 cm⁻¹ 分箱、相邻箱步进）与连续特征定长网格
  （步长取自仪器表 `candidate_step`）中，按改动特征数 k=1→3 分层枚举；同层取加权欧氏距离最小，
  并列时按确定性键选择。所有 74 个留出样本均找到翻转解。
- **约束判定**：每个改动特征逐项检查仪器区间；在完整反事实状态上检查峰位最小间距/顺序与
  斜率符号保持。失败项给出 `check_code`、约束中文名、观测值、阈值与中文原因。
- **评分单调性**：`distance_component = 1/(1+D/D_ref)` 随距离严格递减；
  `confidence_component = clip(Δconf/C_ref,0,1)` 随置信增量递增；
  `score = 0.5·distance_component + 0.5·confidence_component`，两项分量均输出。
- **交互视图**：支持按目标类别、原预测类别、可行性状态、关键词过滤与“仅看未审阅”
  （审阅状态存 localStorage）；点选建议展示特征前后对照、逐项/物性判定、拒绝原因、
  Canvas 绘制的原始 vs 反事实光谱叠加（含改动峰位标记）；另有异常记录、混淆矩阵/概率、
  差异报告三个页签。

## 当前固定种子批次的核对结果（seed=20261204）

- 生成 278 行 = 256 常规 + 12 非法 + 10 探针；校验拒绝 12 条（三类业务码各 4 条），266 条有效。
- 分层切分：训练 192、留出 74（64 常规 + 10 探针）；留出准确率 97.30%（72/74）。
- 主线误判案例：`SMP-PHO-039`（真实磷酸盐，判为硅酸盐，硅酸盐概率 0.993），
  最小可行反事实把低波数峰半高宽 `32.566 → 28.566 cm⁻¹`（-4）即可翻回磷酸盐，
  评分 0.829（`ATTR-0001`，清单首位）；探针 `CASE-PHOS-SIL-01`（842→875 cm⁻¹ 峰位调整）
  同样复现“磷酸盐被判硅酸盐”。
- 74/74 反事实翻转成功；去重后 19 条归因（16 可行、3 不可行）。3 条不可行均为
  `INSTR_POSITION_ADJUSTABLE_RANGE`：模型建议把低波数峰位调到 665/675 cm⁻¹，
  低于仪器可调窗口下限 680 cm⁻¹，拒绝原因含阈值 `[680, 980] cm⁻¹`。
- 约束检查器对峰高上限、半高宽下限、峰位顺序、斜率符号等分支由 `tests/test_pipeline.py`
  以合成反事实逐条断言（含业务码与阈值）。

## 测试

```bash
python -m pytest tests/ -q
# 9 passed：配置、生成确定性、校验业务码、五类约束分支、评分单调性、
# 端到端翻转/产物/主线案例、两次运行逐字段一致、去重择优、Flask 路由。
```

## 说明

- Flask 使用内置开发服务器，监听 `127.0.0.1:5000`，仅本机访问；生产部署可换用 gunicorn/waitress。
- 所有数值结论由固定种子与配置决定；修改 `config/*.json` 或生成器参数后请重跑
  `run_all.sh` 刷新 `data/`、`outputs/` 与差异报告。

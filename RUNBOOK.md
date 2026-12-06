# 运行说明（RUNBOOK）

射电频谱候选信号离线裁定流水线。全部计算仅依赖 NumPy，样本由固定种子生成器在本地产生，
不访问网络、不依赖外部观测数据。本文档说明环境准备、命令行参数、产物位置、判据与验收方式。

- 运行环境：Linux（WSL Ubuntu）+ Python 3（已在 Python 3.14.4 + NumPy 2.5.5 验证；NumPy >= 1.24 可用）
- 仓库根目录：本文件所在目录（下文命令均在仓库根目录执行）
- 配置版本：`analysis-config-v1.0.0`（判定阈值/证据引用）、`generator-config-v1.0.0`（样本种子/场景）、
  `scan-grid-v1.0.0`（扫描网格）、`morph-refs-v1.0.0`（参考形态库）、`segment-catalog-v1.0.0`（片段目录）

## 1. 环境准备

```bash
bash setup_env.sh                 # 优先创建 .venv 并安装 requirements.txt；失败则回退到当前解释器安装 NumPy
./run.sh env-check                # 检查 Python/NumPy 版本与路径
```

本仓库当前环境已具备可直接使用的 `.venv`（复用含 NumPy 的解释器），也可直接用系统 `python3`。
不使用 `run.sh` 时，等价命令为：

```bash
.venv/bin/python run.py <command> [args]
# 或
python3 -m radio_adjudicator <command> [args]
```

依赖只有 `requirements.txt` 中的 `numpy`。

## 2. 一键全流程（推荐首次运行）

```bash
./run.sh all
```

该命令依次完成：

1. 按 `config/generate_config.json`（固定种子 `20261207/20261208`）生成两个批次到 `data/batches/`；
2. 对 `batch_night_001` 运行基线→切分→特征→规则判定，写出 `output/batch_night_001/`；
3. 自动选中“弱天体紧邻强干扰”对中的强 CW 干扰片段 `SEG-B40399D54349` 并写入人工确认；
4. 重跑 `batch_night_001`，演示按片段标识沿用已确认结论（复核清单标注“历史确认”）；
5. 分析 `batch_night_002`，演示复现干扰经复现键/容差匹配跨批次继承确认；
6. 在 45 个门限参数点上运行扫描评估，写出 `output/scan/`；
7. 运行端到端验收，生成 `output/acceptance/acceptance_report.md` 与 `acceptance_result.json`。

当前种子下验收结果为 **12/12 检查通过**（退出码 0）：7/7 真值片段匹配、边界命中率 100%、
二分标签准确率 100%，三类重点情形（弱信号紧邻强干扰、短时闪烁、指向偏离）均符合预期。

## 3. 分步命令与参数

### 3.1 生成样本

```bash
./run.sh generate [--config config/generate_config.json] [--out data/batches]
```

- `--config`：生成配置，定义频率轴（160 通道，1200–1500 MHz）、时间轴（批次1 360 帧×1 s、批次2 260 帧）、
  噪声、慢漂移、指向序列、时刻表与每个事件的起止帧/中心频率/带宽形态/强度包络/真值标签。
- `--out`：样本输出根目录，默认取配置中的 `output_root=data/batches`。
- 每个批次写出：`spectrum.npz`（`freq_mhz`、`time_s`、`intensity` 二维数组）、
  `truth.json`（与强度数组分开保存的逐事件真值）、`pointing.json`（逐帧 RA/Dec 与指向偏离记录）、
  `schedule.json`（观测时刻表块）、`batch_meta.json`（种子、配置版本与 sha256）。

### 3.2 单批次分析与裁定

```bash
./run.sh analyze --batch data/batches/batch_night_001 \
    [--config config/analysis_config.json] \
    [--refs references/morphology_refs.json] \
    [--out-root output] \
    [--catalog output/segment_catalog] \
    [--no-catalog]
```

- `--batch`：批次目录，需含 `spectrum.npz`（必需）与 `pointing.json`/`schedule.json`（指向特征需要）。
- `--config`：分析配置，含基线窗口、门限 `k_core_sigma/k_edge_sigma`、回并间隔、特征参数、
  规则阈值与可信度参数；`config_version` 会写入每条证据与产物清单。
- `--refs`：已知天体源（`SRC_A/SRC_B` 坐标与关联参考）与已知干扰源形态参考库。
- `--out-root`：产物根目录，实际输出到 `<out-root>/<batch_id>/`。
- `--catalog`：可追溯片段目录；默认 `output/segment_catalog`。加 `--no-catalog` 可纯引擎运行、不读写历史确认。

控制台会打印按可信度降序的复核清单摘要；完整清单见 `review_list.md` / `review_list.csv`。

### 3.3 门限扫描评估

```bash
./run.sh scan --batch data/batches/batch_night_001 \
    [--grid config/scan_grid.json] \
    [--config config/analysis_config.json] \
    [--refs references/morphology_refs.json]
```

网格为 `k_core_sigma ∈ {3.8,4.2,4.5,5.0,5.6}` × `merge_gap_frames ∈ {3,6,10}` ×
`min_run_frames ∈ {2,3,4}`，共 45 点；每点重跑切分与二分并对照 `truth.json`，输出：

- `output/scan/scan_results.csv`：每参数点片段数、匹配数、边界命中数/率、标签准确率、
  天体↔干扰混淆数、综合分、是否为默认点；
- `output/scan/scan_results.json`：完整结果、默认点、最优点与按 `k_core` 的敏感度区间；
- `output/scan/scan_report.md`：排序表、敏感度说明与默认门限选取依据。

当前结果：默认点 `k_core=4.5, merge_gap=6, min_run=3` 边界命中率/标签准确率/精确率均为 1.0（综合分 1.0）；
45 点中 25 点满分；最严苛点 `k_core=5.6, gap=3, min_run=2` 边界召回降至 0.714，说明门限敏感性。

### 3.4 人工确认与历史沿用

```bash
./run.sh confirm --segment-id SEG-B40399D54349 --label rfi \
    [--note "复核确认：本站CW干扰"] [--by researcher] [--catalog output/segment_catalog]
```

- 片段 ID 由 `批次+配置版本+整数边界(t0,t1,f0,f1)` 的 SHA1 前 12 位生成，同批次同配置重跑保持稳定。
- 确认写入片段目录记录的 `confirmation` 字段并更新 `index.json`。
- 之后重跑同批次时按 `segment_id` 直接沿用；分析后续批次时按 `recurrence_key`
  （粗量化中心频率/带宽+主导参考）精确匹配，失败再按中心频率 ±6 MHz、带宽 ±6 MHz 与同主导参考做最近邻模糊匹配。
- 沿用结论的片段在 `review_list.csv/md` 中标注 `verdict_source=history_confirmed`、`from_history=True`
  与 `inherited_from` 来源片段；本次引擎仍会重新计算特征与证据以供回看。

### 3.5 验收

```bash
./run.sh acceptance [--no-scan]
```

自动在样本缺失时先生成数据，然后：引擎级逐片段真值核对、三类重点情形断言、清单排序检查、
证据版本检查、产物落盘检查、独立临时目录中的历史沿用演示、门限扫描检查；
写出 `output/acceptance/acceptance_report.md` 与 `acceptance_result.json`，
全部通过时退出码 0，否则为 1。

### 3.6 单元测试

```bash
./.venv/bin/python -m unittest discover -s tests -v
```

覆盖生成确定性与场景覆盖、基线边缘截断与无伪造突变、回并间隔记录、峰计数、角距离、
端到端相邻对/指向矛盾/排序/证据版本与片段 ID 稳定性（11 个测试）。

## 4. 产物结构与回看路径

```
config/
  generate_config.json      # 固定种子样本生成配置（事件/指向/时刻表/轴/噪声）
  analysis_config.json      # 基线/门限/回并/特征/规则阈值与配置版本
  scan_grid.json            # 门限扫描参数网格与指标权重
references/morphology_refs.json  # 天体源/干扰源参考形态区间、权重、天空位置
data/batches/<batch_id>/
  spectrum.npz              # freq_mhz / time_s / intensity（强度数组）
  truth.json                # 真值标注（与数组分开保存）
  pointing.json / schedule.json / batch_meta.json
output/
  <batch_id>/
    baseline.npz                       # baseline / deviation / noise_sigma / 轴
    baseline_frame_summary.csv        # 逐帧基线偏差汇总、帧差分、change_z、突变标记
    change_frames.json                # 突变帧索引、聚类、阈值、边缘截断自检
    segments.csv                      # 片段平面清单（边界/频率/判定/矛盾/历史）
    segments.json                     # 全量片段：特征值、包络、相似度分量、判定、证据
    segments/<SEG-ID>.json            # 每片段自包含可追溯记录
    review_list.csv / review_list.md  # 按可信度降序的复核清单与矛盾逐条说明
    run_manifest.json                 # 版本、输入 sha256、计数、产物清单
  segment_catalog/
    index.json                        # 片段检索索引（含确认状态/复现键/来源）
    segments/<SEG-ID>.json            # 全局片段目录（确认结论持久化于此）
  scan/scan_results.csv / scan_results.json / scan_report.md
  acceptance/acceptance_report.md / acceptance_result.json / history_catalog/
```

## 5. 算法与判据摘要

1. **基线与突变**：逐通道沿时间做居中滑动中位数（默认窗口 101 帧，奇数化），首尾按实际样本截断
   （不补零、不复制边缘），输出 `B`、偏差 `E=I-B` 与逐帧偏差统计；对相邻帧最大绝对差分做
   稳健 z 分数（MAD），`z>=6` 且差分绝对值 `>=4` 标记突变帧并聚类。
2. **自适应切分**：逐通道用 `1.4826·MAD(E)` 估计噪声底 `σ_f`；核心门限 `k_core·σ`（默认 4.5）
   用于候选证据，边界门限 `k_edge·σ`（默认 2.8，随网格联动 `k_core-1.7`）用于取宽边界。
   逐通道提取边界运行段，合并间隔 ≤ `merge_gap_frames=6` 的中断并记录每个间隔的通道/起止帧/长度；
   要求运行长度 ≥3 且含核心证据；再用并查集把频率通道差 ≤1 且时间间隔 ≤ 回并间隔的通道段聚成片段，
   核心像素总数 ≥8。相邻但频带间存在空通道的弱天体与强干扰因此保持为两个独立片段。
3. **特征**：时长；强度加权中心频率/中值中心、带宽与通道范围；包络上升/衰减最大边沿斜率与归一化陡度、
   上升/衰减位置占比、峰均比、显著峰数（突出度+最小间距 NMS）与起伏率；天线指向对各已知源的
   角距离与线性一致性分数（容差 2.5°）、指向抖动与时刻表目标。
4. **参考比较**：每个片段对 2 个天体参考（宽频弱瞬变 `AST_WIDE_TRANSIENT→SRC_A`、
   闪烁脉冲星 `AST_PULSAR_SCINT→SRC_B`）和 3 个干扰参考（`RFI_CW_CARRIER`、
   `RFI_PERIODIC_SWITCH`、`RFI_BROADBAND_IMPULSE`）逐项计算区间软匹配分量
   （时长/带宽/包络/峰均比/周期/指向）与加权总分、形状分。
5. **规则裁定**（顺序命中）：
   - `DEC-RFI-DEVICE-SIGNATURE`：CW 签名（窄带 ≤18 MHz、峰均比 ≤1.8、周期 ≤1 且短上升占比 ≤0.15
     或陡度 ≥0.25）或宽带脉冲签名（≤25 s、≥30 MHz、陡度 ≥0.5、周期 ≤2）→ 射频干扰，高可信；
   - `DEC-ASTRO-MORPH-POINTING-GATED`：形状最佳天体参考形状分 ≥0.60、对其天空源指向通过 2.5° 门限，
     且命中宽弱天体签名或形状分不弱于干扰分 0.08 以内 → 天体信号；
   - `DEC-POINTING-CONFLICT-RFI-RESOLVED` / `DEC-POINTING-VETO-CONTRADICTION`：形态强似天体
     （形状分 ≥0.72）但指向失败时，若干扰形态分反超且周期开关签名成立则消解为干扰；否则判干扰并把
     可信度封顶 0.60，标记**未消解矛盾**；
   - `DEC-SCORE-MARGIN-FALLBACK`：按类别得分差映射可信度。
   可信度分 `high(≥0.85)/medium(≥0.70)/review(<0.70)`；每条判定附若干证据，逐条给出
   特征分量、规则 ID、阈值/参考区间、观测值、相似度、支持方向、权重与 `config_version`。
6. **复核清单**：按可信度降序；矛盾类别包括 `astro_morphology_pointing_mismatch`
   （形态似天体但指向不一致）与 `astro_rfi_morphology_ambiguous`（两类形态分接近），
   并标注是否消解；未消解片段（当前为 `EVT-POINT-DEV-01` 对应片段，可信度 0.60）建议优先高分辨率复核。

## 6. 本次批次的验收结论（固定种子）

| 真值情形 | 真值事件 | 匹配片段 | 边界误差(起/止,帧) | IoU | 裁定 | 可信度 | 关键标记 |
|---|---|---|---|---:|---|---:|---|
| 弱天体紧邻强干扰（弱宽天体） | `EVT-ADJ-ASTRO-01` | `SEG-971B2F1FFF69` | 4/5 | 0.78 | 天体信号 | 0.959 | 频带 53–59 通道，与强干扰分离 |
| 弱天体紧邻强干扰（强 CW） | `EVT-ADJ-RFI-01` | `SEG-B40399D54349` | 1/1 | 0.95 | 射频干扰 | 0.960（人工确认后 0.99 历史沿用） | CW 签名 |
| 短时闪烁 | `EVT-SCINT-01` | `SEG-DB13191198BC` | 2/2 | 0.85 | 天体信号 | 0.942 | 3+ 起伏峰、指向 SRC_B 一致 |
| 指向偏离 | `EVT-POINT-DEV-01` | `SEG-56C4746C1225` | 3/3 | 0.85 | 射频干扰（保守） | 0.600 | 形态-指向矛盾**未消解**，角距 SRC_B 7.50° |
| 常规宽弱天体 | `EVT-ASTRO-STD-01` | `SEG-6A5D402AB96C` | 3/3 | 0.79 | 天体信号 | 0.957 | 指向 SRC_A 一致 |
| 周期开关干扰 | `EVT-RFI-PER-01` | `SEG-C90D1CBBD10B` | 0/0 | 1.00 | 射频干扰 | 0.906 | 指向矛盾被周期签名消解 |
| 宽带脉冲干扰 | `EVT-RFI-BB-01` | `SEG-D5B4CF79D36E` | 2/5 | 0.59 | 射频干扰 | 0.951 | 宽带极陡脉冲签名 |

`batch_night_002` 中同一台站 CW 干扰（1286 MHz）在确认后被 `SEG-C465EAD5EE5E` 跨批次继承为历史确认结论。

## 7. 复现实验与自定义

- 完全复现：删除 `data/` 与 `output/` 后执行 `./run.sh all`（种子固定；时间戳字段除外，数值产物逐字节可复现）。
- 调整裁定门限：编辑 `config/analysis_config.json` 后重跑 `analyze`；如需比较门限，扩展
  `config/scan_grid.json` 的网格并运行 `scan`，扫描不会写入片段目录、不影响已确认结论。
- 新增参考形态：在 `references/morphology_refs.json` 的 `references`/`sources` 中追加区间与权重，
  并递增 `ref_version`；证据会自动引用新的 `config_version`（分析配置版本可同步递增）。
- 接入真实批次：把频谱仪导出的频率轴、采样时刻轴与二维强度数组按 `spectrum.npz` 的三个键保存到
  一个批次目录，并提供 `pointing.json`/`schedule.json`（可选）即可运行 `analyze`；真值 `truth.json`
  仅在 `scan`/`acceptance` 核对时需要。

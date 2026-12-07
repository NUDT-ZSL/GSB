# 人口流动变点分析组件（离线）

本组件完全离线运行，唯一第三方依赖是 NumPy，持久化使用标准库 `sqlite3`，
样本由固定种子在本地生成，不访问网络或真实人口数据。

## 模块结构

| 模块 | 职责 |
| --- | --- |
| `flow_cpd/monthutil.py` | `YYYYMM` 月份整数运算与连续月网格 |
| `flow_cpd/config.py` | 检测配置与 `high`/`balanced`/`low` 三档敏感度预设 |
| `flow_cpd/generator.py` | 固定种子样本生成器，内嵌真值、节假日尖峰、口径切换、缺失与重复 |
| `flow_cpd/ingestion.py` | 对齐、去重留痕、缺失插补标记、口径版本归属 |
| `flow_cpd/decomposition.py` | 滑窗中位数稳健基线、月度季节分量、残差、MAD 尺度与稳健 Z |
| `flow_cpd/detection.py` | 均值+方差高斯代价的精确动态规划变点检测，含离群保护与相邻段合并 |
| `flow_cpd/classification.py` | 渐变漂移 / 突发 / 位移 / 方差变化 / 不可判定分类与异常分数 |
| `flow_cpd/bursts.py` | 单点突发与节假日尖峰的独立检测通道 |
| `flow_cpd/caliber.py` | 变点区间与口径变更时刻对照（区间内部 / 边界附近） |
| `flow_cpd/sensitivity.py` | 多敏感度重复检测、一致性比较与推荐 |
| `flow_cpd/persistence.py` | SQLite 建表、写入、回读与口径表变更后的重核标记 |
| `flow_cpd/pipeline.py` | 端到端编排与 CSV/JSON 落盘 |
| `flow_cpd/cli.py` | `generate` / `detect` / `readback` / `batches` 命令行入口 |

## 业务要求到实现的映射

1. **解析对齐**：`ingestion.normalize` 构建连续月网格；重复月份按
   `load_order` 最大（平局取较大值）去重并记录被替换项；缺失月份线性
   插补并以 `imputed=1` 标记；逐月归属口径版本。
2. **稳健分解**：中心滑窗中位数给出对节假日尖峰稳健的基线，月度中位数
   给出零均值季节分量；残差用 MAD（×1.4826）得到可复算的稳健尺度与 Z。
3. **均值方差联合变点**：`detection.pelt` 用高斯负对数似然代价（同时含
   均值与方差），方差变化但均值平稳的区间同样可检出；`_fold_short_segments`
   保证单个离群点不会切出短区间，`_merge_similar` 合并统计同质相邻段。
4. **漂移 vs 突发**：分类同时考察基线 Theil-Sen 斜率、方向一致性、净位移
   （渐变漂移）与残差突显性（突发）。证据落在模糊带时输出 `undecided`，
   不强行归类；每段记录幅度、持续期依据与 0–3 的异常分数。
5. **口径对照**：`caliber.annotate` 区分事件落在区间 `interior` 还是
   `boundary`（容差 `caliber_boundary_months`），`review_list` 输出需复核
   区间与对照证据，避免把口径变更误报为流动异常。
6. **敏感度比较**：三档预设重复检测，比较区间数量、边界一致性与类别集合，
   给出推荐档与不稳定性说明，识别对配置最敏感的站点。
7. **固定种子生成器**：`SampleGenerator(seed)` 经单个
   `np.random.default_rng(seed)` 产生所有随机项，结构性安排全部确定性，
   同种子两次生成的观测逐行相同；真值段与突发可与检测结果并列输出。
8. **SQLite 留痕与回读**：区间、类别、分数、判定依据、口径对照写入
   `segments` / `bursts` 等表；`read_back` 对比当前口径表摘要，对判定后
   口径发生变化的站点区间标记 `needs_recheck`。

## 输出表（SQLite）

- `batches`：批次、种子、配置快照与时间。
- `caliber_versions`：口径版本及稳定摘要（SHA-256 截断）。
- `segments`：逐区间变点、类别、异常分数、判定依据、口径对照 JSON。
- `bursts`：单点突发与节假日尖峰证据。
- `ingestion_log`：去重与缺失留痕。
- `sensitivity_runs`：三档敏感度的区间数、边界与类别。

## 运行方式（WSL Ubuntu）

```bash
python3 -m pip install -r requirements.txt   # 仅 NumPy
./run.sh                                      # 生成 -> 检测 -> 持久化 -> 回读
```

单独命令：

```bash
python3 -m flow_cpd.cli generate --seed 20240607
python3 -m flow_cpd.cli detect --seed 20240607 --sensitivity balanced
python3 -m flow_cpd.cli batches --db artifacts/flow_cpd.sqlite
python3 -m flow_cpd.cli readback --batch-id seed20240607-balanced \
    --current-caliber artifacts/caliber_versions.csv
```

## 验证

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子逐行一致性、人工单点突变、缓坡漂移、口径切换、方差变化、
离群保护、缺失插补、去重留痕、敏感度比较与回读重核标记。

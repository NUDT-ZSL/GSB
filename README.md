# 离线多视角牙冠形态补全组件

本仓库实现一套完全本机离线运行的多视角牙模分析流程，用于从合成多视角照片与标定参数中提取牙冠边界、邻接面折线、曲率、纹理与咬合接触候选，完成跨视角匹配、覆盖缺口推断、条件形态预测和设计建议分档。所有结果写入仓库内 `output/`，并同步写入 SQLite 供设计软件或设计师回查。

实现只依赖 `NumPy`、`Pillow` 和 Python 标准库 `sqlite3`，不调用外部服务，不读取真实病例。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 1. 生成确定性合成样本（默认输出 output/samples/demo）
python3 generate_samples.py

# 2. 运行分析（默认读取 output/samples/demo）
python3 run_pipeline.py

# 3. 重复运行并验证 SQLite 回读逐字段一致
python3 run_pipeline.py --verify-rerun

# 4. 完整验收：确定性、覆盖、预测偏差、三分档、E_VIEW、重跑一致性
python3 verify_acceptance.py
```

默认分析结果位于 `output/analysis/demo/`，数据库位于 `output/dental_analysis.sqlite3`。

## 合成样本入口

```bash
python3 generate_samples.py \
  --seed 20261208 \
  --out output/samples \
  --batch-id demo \
  --image-width 700 \
  --image-height 420 \
  --clean
```

同一条命令会生成 8 个视角。相同 `seed`、`--out`、`--batch-id` 和图像参数重复生成时，所有文件逐字节一致；测试通过 `verify_acceptance.py` 自动核对。不同种子会改变牙体尺寸、纹理相位、视角位姿、漏拍位置和参考形态。

每个批次目录包含：

```text
output/samples/demo/
├── manifest.json                 # 批次清单、视角列表、牙弓布局、输入校验摘要
├── calibration/view_XX.json      # 每个视角的位姿、单应矩阵、逆矩阵、拍摄多边形
├── images/view_XX.png            # 多视角牙模图像
├── masks/missing_view_XX.png     # 已知漏拍掩码，255 表示未拍摄
├── truth/reference.json          # 参考牙冠边界、邻接折线、咬合接触、设计区真值
├── truth/coverage_reference.png  # 参考覆盖图
├── truth/canonical_cast.png      # 牙弓表面参考图
└── checksums.sha256              # 内容文件 SHA-256
```

合成模型采用确定性的 2.5D 牙弓表面：牙齿位于统一牙弓网格（默认 `1600 x 560`），每个视角由标定单应矩阵映射到独立图像。该设计保留了邻接面遮挡、视锥覆盖、多视角纹理变化和可核对真值，同时不依赖三维扫描仪或真实病例。

## 分析入口

```bash
python3 run_pipeline.py \
  --batch-dir output/samples/demo \
  --output-dir output/analysis \
  --db output/dental_analysis.sqlite3 \
  --residual-threshold 0.18 \
  --verify-rerun
```

`--verify-rerun` 会连续运行两次，并要求第二次的 SQLite 回读状态为 `same_input_field_identical`。若视角校验失败，CLI 返回退出码 `2`；若二次重跑字段不一致，返回退出码 `3`。

### 分析输出

每个批次输出到 `output/analysis/<batch_id>/`：

| 文件 | 内容 |
|---|---|
| `view_features.csv` / `features.json` | 逐视角特征表：视角编号、像坐标、牙弓坐标、曲率、纹理统计、置信度 |
| `matching.json` / `cross_view_matches.csv` | 跨视角对应点、序列对齐/局部几何匹配方法、残差、高残差与一对多冲突标记 |
| `coverage.json` / `coverage_union.png` | 逐视角及并集覆盖的像素级行区间清单与覆盖图 |
| `design_regions.json` | 待补全区段、牙位、空间范围、邻接边界走向、依据视角与匹配残差 |
| `predictions.json` / `morphology_map.png` | 预测邻接边界折线、咬合接触点、逐区置信度、源视角和权重 |
| `recommendations.json` / `recommendations.csv` | 三类互斥建议、覆盖率缺口、预测残差、源视角依据和理由 |
| `report.json` / `report.md` | 完整复核报告 |
| `readback_snapshot.json` | 从 SQLite 实际查询重建的关键字段快照 |
| `rerun_comparison.json` | 与上一次同批次输出的逐字段比较结果 |

## 处理流程

1. **视角校验**：检查图像/标定是否存在、标定尺寸是否匹配实际 PNG、单应矩阵是否有限且可逆、牙弓网格是否一致、图像是否近乎全黑。失败项记录为业务码 `E_VIEW`，报告中逐一列出视角编号。
2. **逐视角特征**：亮度/蓝灰磨损色分割牙冠，连通域定位牙位；提取闭合外轮廓、左右邻接面折线和咬合接触候选；沿折线采样并在牙弓坐标系计算离散曲率，同时计算局部纹理均值、标准差与梯度。
3. **跨视角匹配**：以曲率序列和局部纹理统计构成描述子，用动态时间规整做序列对齐，再做局部几何候选匹配。每对结果保留残差、`high_residual` 和 `conflict` 标记，不因超阈值或一对多而删除。
4. **覆盖与缺口**：将牙弓网格单元正向投影到各视角，以图像有效像素判定覆盖；未拍到区域通过黑色像素自然进入缺口。对缺失牙位两侧的邻接折线与匹配点做 PCA 走向估计，得到范围边界和依据视角。
5. **条件预测**：从已匹配的同类牙体（同 FDI 牙型）中选源样本，按匹配权重、局部曲率先验和提取置信度加权；预测左右边界折线与左右咬合接触点。有效源视角少于两个时强制置信度落入低档。
6. **互斥分档**：依据覆盖率缺口、预测残差、置信度和源视角数量划分：
   - `auto_complete`：可自动补全
   - `manual_inpaint`：需人工补画
   - `remold_required`：必须重新取模

默认分档阈值随建议一起写入 JSON 和 SQLite：

```text
auto_complete:  gap <= 0.20, confidence >= 0.72, residual <= 0.15, source_views >= 2
remold_required: gap >= 0.55 or confidence < 0.45 or residual > 0.35 or source_views < 2
manual_inpaint: 其余情况
```

每个区域只进入一个类别，`category_lists` 可直接作为设计软件的分组清单。

## SQLite 回读

数据库按 `batch_id` 整体替换，不会在重跑时追加。主要表：

| 表 | 用途 |
|---|---|
| `batches` | 批次输入指纹、状态、有效视角数、错误码 |
| `views` | 逐视角图像/标定哈希、尺寸、位姿、特征数、覆盖像素数、`E_VIEW` |
| `view_features` | 逐点像坐标、牙弓坐标、曲率、纹理、置信度 |
| `coverage_runs` | 逐视角与并集的像素级行区间 |
| `match_pairs` / `match_pair_overlap_runs` | 逐对匹配残差、高残差数、冲突数、重叠像素区间 |
| `cross_view_matches` | 每个对应点对及残差/冲突状态 |
| `design_regions` / `design_region_uncovered_runs` | 待补全区段与未覆盖像素区间 |
| `predictions` / `prediction_sources` | 预测置信度、边界、接触点、源视角与权重 |
| `design_recommendations` / `recommendation_evidence` | 三类建议及每个源视角的权重和匹配残差 |

无需 SQLite 命令行工具，也可直接用 Python 查询：

```bash
python3 query_evidence.py --db output/dental_analysis.sqlite3 --site-id site_25
```

```python
import sqlite3

connection = sqlite3.connect("output/dental_analysis.sqlite3")
for row in connection.execute(
    """
    SELECT site_id, tooth_id, category, confidence,
           coverage_gap_ratio, prediction_residual
    FROM design_recommendations
    WHERE batch_id = ?
    ORDER BY site_id
    """,
    ("demo",),
):
    print(row)
```

```sql
SELECT site_id, source_view_id, source_weight, mean_match_residual
FROM recommendation_evidence
WHERE batch_id = 'demo'
ORDER BY site_id, source_view_id;
```

## 重跑与输入变化

- 同一批次、同一输入重新运行时，流程重新计算但结果按字段保持确定性；`readback_snapshot.json` 与上一次比较，状态应为 `same_input_field_identical`。
- 任一输入文件字节变化会改变 `input_fingerprint`。流程不会复用旧匹配结论，而是重新读取图像/标定并计算。比较报告状态为 `input_changed_recomputed_differences_recorded`，并在各字段段记录新旧 SHA-256。
- 批次数据库写入使用 `BEGIN IMMEDIATE`，先删除同 `batch_id` 的全部旧行，再插入本次结果；其他批次不受影响。

## 验收

```bash
python3 verify_acceptance.py --seed 20261208 --work-root output/acceptance
```

脚本会检查：

- 同种子生成两份样本，逐文件字节一致；
- 据内嵌漏拍掩码独立重建覆盖并与输出覆盖图比较，IoU 门槛 `0.98`；
- 输出覆盖图与参考覆盖图 IoU 门槛 `0.98`；
- 每条预测邻接折线与参考折线的对称平均偏差不超过 `12 px`；
- 预测咬合接触与参考接触点平均偏差不超过 `25 px`；
- 三个建议区域与内嵌 `expected_category` 全部一致，且三类互斥；
- 连续两次运行 SQLite 回读快照完全一致；
- 修改 `V03` 标定单应矩阵后，重算结果与旧批次输入指纹不同，且覆盖、匹配、区段或建议字段至少一项产生差异；
- 将 `V03` 标定宽度改为与实际图像不符，必须出现 `E_VIEW` 且报告包含 `V03`。

验收结果写入 `output/acceptance/seed_<seed>/acceptance_report.json`。

## 代码结构

```text
generate_samples.py        # 样本生成入口
run_pipeline.py            # 分析运行入口
query_evidence.py          # SQLite 区域证据查询入口
verify_acceptance.py       # 端到端验收入口
dental_morph/
├── synthetic.py           # 2.5D 合成、标定、漏拍掩码、真值
├── features.py            # 校验、分割、轮廓、折线、曲率、接触候选
├── matching.py            # DTW、局部几何匹配、冲突/残差标记
├── coverage.py            # 视锥覆盖、缺牙区推断、边界走向
├── prediction.py          # 同类源样本预测、置信度、互斥分档
├── storage.py             # SQLite 整体替换与回读快照
├── pipeline.py            # 端到端编排与报告
├── layout.py              # 牙弓/FDI 布局
└── common.py              # 确定性 JSON、几何、哈希、像素区间
```

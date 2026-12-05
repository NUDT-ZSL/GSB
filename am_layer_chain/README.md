# 增材制造层间结构与支撑诊断链

一个完全离线、可在本机反复运行的 Python 程序。它把固定种子样本生成、体素法线与稀疏层补齐、截断 SDF/相机球面追踪重建、支撑属性传递与层高图集、解析基元偏差统计、层间空隙/水平偏移/无支撑悬伸判定、交互诊断视图和版本快照比对串成可追溯处理链。

## 环境准备

已验证环境：WSL Ubuntu / Linux、Python 3.14、NumPy 2.5、Matplotlib 3.11、TkAgg 可用，`DISPLAY=:0`。

```bash
cd am_layer_chain
python3 -m pip install -r requirements.txt
python3 run.py doctor
```

`doctor` 会打印 Python、NumPy、Matplotlib、当前 Matplotlib 后端、`DISPLAY`，并尝试创建 Tk 窗口。若本机没有图形终端，可使用 `view --save diagnostic.png` 导出静态诊断图。

项目内附带可选中文字体 `am_chain/assets/fonts/wqy-zenhei.ttc`（文泉驿正黑，来自 Ubuntu `fonts-wqy-zenhei` 包）；视图会优先加载它，避免中文清单显示为方框。

## 一键验收

```bash
python3 run.py verify
```

该命令会在 `runs/verify/` 下完成：

- 固定种子 `1008`、层高 `0.5` 的样本生成与解析真值检查；
- 稀疏层 `L1/L2` 检测和补齐法线夹角检查；
- SDF 射线追踪、三角网格、法线和射线步数/截断统计；
- 三类人工标记判定：`SUP-GAP/layer_gap`、`SUP-SHIFT/horizontal_offset`、`OVH-A/unsupported_overhang`；
- 超差层清单、支撑顶点图集映射；
- 受影响层区间增量重算与全量重建逐数组一致性；
- 层高 `0.5 -> 0.4` 的全量重建、增量一致性和快照区间比对；
- Matplotlib 诊断 PNG 渲染。

最新一次本机运行结果为 12/12 项检查通过，完整报告写入：

```text
runs/verify/verification_report.json
```

## 命令行用法

### 1. 生成固定种子样本

```bash
python3 run.py sample \
  --seed 1008 \
  --layer-height 0.5 \
  --sparse-keep-prob 0.08 \
  --out data/sample_seed1008_h0.500
```

输出目录包含：

- `sample_manifest.json`：种子、层高、相机序列、8 个解析基元参数、稀疏层区间、人工悬空段标记；
- `contours.json`：逐层切片二维轮廓及二维外法向；
- `sample_arrays.npz`：表面点云、解析参考法线、点所属层/基元、解析 SDF 真值探针。

样本包含 4 个支撑段（`SUP-A`、`SUP-B`、`SUP-GAP`、`SUP-SHIFT`）、1 个悬臂悬伸 `OVH-A` 和 1 个薄壁 `WALL-01`。稀疏抽稀带对应 `L1-L2`；人工标记包含层间空隙、0.80 mm 水平偏移和自由悬伸无支撑。

### 2. 重建、核验并写快照

```bash
python3 run.py reconstruct \
  --sample data/sample_seed1008_h0.500 \
  --layer-height 0.5 \
  --tolerance 0.12 \
  --normal-angle-tol 50 \
  --overhang-threshold 0.60 \
  --lookback-layers 3 \
  --voxel-size 0.08 \
  --ray-spacing 0.105 \
  --mode full \
  --out runs/demo \
  --snapshot-root snapshots \
  --snapshot-version demo-v1
```

常用参数传入路径：

- 层高参数：`--layer-height`，同时改变层号网格、逐层轮廓重定向和层间间距判据；
- 几何超差容差：`--tolerance`，单位与模型坐标一致（样本按 mm 尺度建模）；
- 法线夹角阈值：`--normal-angle-tol`，单位度；
- 水平偏移/悬空阈值：`--overhang-threshold`；
- 无支撑悬伸向下检查层数：`--lookback-layers`；
- 体素/射线精度：`--voxel-size`、`--ray-spacing`；
- 固定种子：`--seed`（样本清单默认 `1008`）。

增量重算受影响层区间：

```bash
python3 run.py reconstruct \
  --sample data/sample_seed1008_h0.500 \
  --layer-height 0.5 \
  --mode incremental \
  --base-snapshot snapshots/demo-v1 \
  --affected-layers 1,2 \
  --out runs/demo_incremental \
  --snapshot-root snapshots \
  --snapshot-version demo-inc
```

`--affected-layers` 支持 `1,2` 或 `3:5` 两种写法。快照内保存按层体素法线缓存；配置签名一致时，未指定层复用缓存，指定层重新计算，下游 SDF/射线/网格使用同一确定性流程装配。自检会比较增量与全量的顶点、法线、视线权重、颜色和图集数组。

### 3. 打开诊断视图或导出图片

交互窗口（默认 TkAgg）：

```bash
python3 run.py view --run runs/demo
```

无显示环境或需要归档图片：

```bash
python3 run.py view \
  --run runs/demo \
  --save runs/demo_diagnostic.png \
  --layer 2 \
  --segment SUP-SHIFT
```

视图包含：

- 以层号色阶着色的等值面射线网格；
- 红色超差顶点、青色稀疏层顶点、品红法线翻转区域、橙色结构动作标记；
- 右侧分页诊断清单；点击清单项会在 3D 画布中高亮对应层、分量、翻转中心或结构段；
- “层号”和“支撑段”文本框，可按 `L1`、`SUP-GAP` 等切换高亮；
- 上一项/下一项、上一页/下一页、清除高亮按钮，以及清单滚轮翻页。

### 4. 快照列表与逐顶点比对

```bash
python3 run.py snapshot list --root snapshots

python3 run.py snapshot compare \
  --old snapshots/demo-v1 \
  --new snapshots/demo-inc \
  --out runs/demo_snapshot_compare.json
```

比对按 `vertex_ray_uid` 匹配同一相机射线顶点，报告：

- 位置最大/RMS 差异；
- 法线最大夹角和数组是否逐位一致；
- `sight_weight`、可见视角数、顶点颜色和层高图集差异；
- 新增/删除顶点数；
- 按层号聚合的变化层区间、旧/新顶点数和层映射变化顶点数。

### 5. 环境诊断与测试

```bash
python3 run.py doctor
python3 -m unittest discover -s tests -v
```

## 输出文件

每次 `reconstruct --out <run_dir>` 写入：

| 文件 | 内容 |
| --- | --- |
| `result.npz` | 顶点、三角面索引、顶点法线、层号、结构/支撑段/连通分量、有符号距离、视线权重、颜色和层高图集 |
| `ray_trace.csv` | 每条相机视线的视角、像素坐标、追踪步数、是否命中、是否达到最大步数被截断、交点和法线 |
| `components.csv` | 射线网格连通分量、主导解析基元/支撑段、顶点/面数、包围盒和层范围 |
| `anomaly_layers.csv` | 按层号升序的超差层-分量清单：层号、分量、结构/段、超差顶点数、占该层比例 |
| `structure_actions.csv` | 层间空隙、水平偏移悬空、无支撑悬伸清单：段编号、起止层、实测值、阈值、证据和建议 |
| `layer_atlas.csv` | 层号 × 支撑段编号的融合颜色、覆盖率和支撑顶点数 |
| `vertex_atlas_mapping.csv` | 每个支撑顶点到图集行/列、来源层号、段、分量、视线权重和颜色的唯一映射 |
| `layer_report.json` | 稀疏层、法线角度、射线统计、逐层偏差、超差层、动作和人工标记匹配 |
| `diagnostic_items.json` | 视图清单与网格区域的对应项 |
| `layer_cache/layer_<layer>.npz` | 分层体素法线/置信度/补齐标记缓存，供增量重算使用 |

快照目录额外包含 `snapshot.npz`、`snapshot_meta.json`、`vertex_atlas_mapping.csv` 和复制的 `layer_cache/`。

## 处理链与需求对应

1. `sample.py` + `voxel.py`：固定种子样本、体素降采样、邻域 PCA 法线、切片二维法向与占据测试符号一致化、稀疏层标记和邻层方向补齐。
2. `geometry.py` + `field.py`：解析基元 SDF、轮廓、截断距离加权融合（密度 × 法线置信度）、3D SDF 梯度法线、八视角球面追踪、射线深度网格三角化和射线统计。
3. `attributes.py`：射线网格连通分量投票映射到解析基元/支撑段，多视角遮挡/可见性测试，视线权重融合轮廓颜色，生成层号 × 支撑段图集和逐支撑顶点映射。
4. `metrics.py`：逐顶点到最近解析基元的有符号距离，按层 RMS/最大偏差，容差超差层与层-分量统计。
5. `metrics.py`：相邻层垂向间距/水平偏移、多部件转角偏移、悬伸自由区下方支撑体素检查，输出加支撑或调整层高建议。
6. `sample.py`：固定整数种子生成至少一根支撑柱、一处悬伸和一处薄壁，包含稀疏抽稀区间、解析法线/SDF 真值和人工悬空标记。
7. `view.py`：Matplotlib 交互 3D 诊断画布、分类色标、分页可点击清单、层号/支撑段切换和区域高亮；`--save` 可离线导出 PNG。
8. `snapshots.py` + `pipeline.py`：版本快照、加载比对、分层缓存和受影响区间增量装配；`selfcheck.py` 自动验证增量与全量一致性。

## 离线与可复现说明

样本在运行时由固定整数种子生成，不下载数据集或模型。所有随机数均来自 `numpy.random.default_rng(seed)` 或由该种子派生的确定性规则；相同命令和代码版本会生成相同样本与确定性重建结果。诊断交互依赖本机 Matplotlib 图形后端；静态导出和 `verify` 不依赖交互窗口。

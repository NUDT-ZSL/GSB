# 深海观测站双波段影像金字塔融合工具

把同一处海底设施的**可见光灰度影像**（水体散射、纹理偏软偏灰）与
**声学反射伪彩图**（分辨率低、颜色仅表示回波强度、边界带彩色过渡带）
融合为可判读的综合底图，并定量给出边缘偏移、偏差清单、声学异常保留率、
逐像素权重贡献与版本化快照。

样本全部由程序内固定种子生成器产生，**不依赖外部数据集、真实航次影像或网络**；
核心计算只依赖 NumPy 与 Pillow，测试使用 pytest。

## 环境与安装

```bash
python3 --version            # 开发环境 Python 3.14，代码兼容 3.10+
python3 -m pip install -r requirements.txt   # numpy、Pillow；测试另需 pytest
```

当前环境已预装 `numpy 2.5.5`、`Pillow 13.0.0`、`pytest 9.2.0`。

## 快速运行

在项目根目录（含 `run.py` 的目录）执行：

```bash
python3 run.py                 # 固定种子全流程：生成 -> 金字塔 -> 权重 -> 平滑
                               # -> 融合重构 -> 边缘/异常核验 -> 可视化 -> 快照 -> 验收
echo $?                        # 全部验收通过返回 0，否则返回 1
```

常用命令：

```bash
python3 run.py run --seed 20261205 --levels 4 --size 256 --out snapshots
python3 run.py list-snapshots                         # 列出全部版本快照
python3 run.py check-snapshot snapshots/run_xxxx_pv-yyyy   # 快照参数版本闸门
python3 run.py reconstruct-snapshot snapshots/run_xxxx_pv-yyyy
                                 # 通过闸门后用快照内融合金字塔逐级重构底图并核对
python3 -m pytest tests/ -q                          # 15 项单元/端到端/版本测试
```

全局参数（`--seed/--levels/--size/--out`）须放在子命令之前，例如：
`python3 run.py --seed 1 check-snapshot <snapshot_dir>` 会因参数版本变化
以退出码 `3` 拒绝旧快照层级参与重构。

## 目录结构

```
run.py                     # CLI 入口（run / list-snapshots / check-snapshot / reconstruct-snapshot）
fusionlab/
  config.py                # FusionConfig 全部参数 + param_version 规范化哈希
  generator.py             # 固定种子场景生成器：双波段影像/强度场/边缘掩码/异常真值/已知边缘段
  pyramid.py               # Burt-Adelson 拉普拉斯金字塔（edge 填充，逐级无误差重构）
  filters.py               # 可分离卷积、高斯/盒式窗口统计、Sobel、双线性采样、形态膨胀、伪彩 LUT
  weights.py               # 声学强度窗口统计 + 可见光梯度窗口统计联合逐像素权重与贡献占比
  anisotropic.py           # 结构张量特征分解 + 沿切向拉伸/法向压制的方向高斯平滑
  fuse.py                  # RGB 底图/标量响应/权重门控声学通道的逐级金字塔融合、朴素平均基线
  edges.py                 # 段剖面亚像素峰偏移、平滑前后对照、偏差清单、掩码独立核对
  anomalies.py             # 逐异常区域保留率与权重压制削减清单（结构感知干净背景环）
  visualize.py             # 权重热力图、叠加图层、六联对照总览（Pillow 导出）
  snapshots.py             # 版本化快照存储、manifest 校验和、旧版本闸门、轮次比较
  report.py                # CSV/JSON/中文 Markdown 报告与 14 项验收门禁
  pipeline.py              # 单次融合全流程编排（数值结果与图层来自同一次计算）
tests/                     # 金字塔精确重构、生成器可重复、权重一致性、端到端验收、快照版本
snapshots/                 # 每轮一个 run_<UTC时间>_<参数版本> 目录（运行后生成）
```

## 业务要求与实现对照

1. **金字塔与无误差重构**：`generator.generate_scene` 产出 256×256 三波段
   输入与 `expected_pyramid_sizes`（256/128/64/32/16）；`pyramid.build_pyramid`
   对可见光、声学伪彩 RGB、声学强度场分别建 4 级拉普拉斯金字塔，统一
   `edge` 边界复制填充与 `[1,4,6,4,1]/16` 核约定。细节层定义为
   `D_l = A_l - Expand(A_{l+1})`，故任意一级恒有 `A_l = D_l + Expand(A_{l+1})`，
   全图重构最大误差约 `2.2e-16`（见 `pyramid_meta.json`）。
2. **逐级联合权重与贡献占比**：`weights.compute_level_weight` 在每级近似层上
   计算声学局部 RMS 偏离（窗口均值/标准差+相对背景抬升）与可见光梯度幅值
   窗口均值，分位归一化与幂次 shaping 后按证据比值 + 置信度门控归一为
   `w_a`，`w_v=1-w_a`。输出各级 `weight_acoustic_*_l*.npy/.png` 与
   `reports/contribution_stats.csv`；占比 `share = w.sum()/N` 与权重图逐像素
   求和严格一致（误差 < 1e-12）。
3. **各向异性平滑与边缘偏移对照**：`anisotropic.structure_tensor` 由权重图
   梯度的高斯积分张量做 2×2 特征分解，取小特征值方向为沿结构的主方向
   （切向），构造默认 `σ_parallel=3.0`（沿主方向拉伸）、
   `σ_perp=0.70`（垂直方向压制）的方向高斯核（核半径 4，逐偏移向量化），
   相干度不足处退化为各向同性。
   `edges.measure_segment_offsets` 在生成器给出的 35 个已知边缘段、1300+
   采样点上沿法向取响应剖面并亚像素找峰，对朴素平均/原始权重/平滑权重
   三种结果在同一位置测量，产出 `edge_offsets_all_points.csv` 与
   `edge_offset_by_segment.csv`（含平滑改善量）。
4. **底图重构与偏差清单**：`fuse.fuse_rgb_pyramid` 用**平滑后**权重逐级融合
   可见光灰度（复制 3 通道）与声学伪彩 RGB 并重构 `outputs/fused_base.png`；
   `edges.build_deviation_groups` 输出含坐标 `(x,y)`、偏移向量 `(dx,dy)`、
   方向单位向量、幅度（像素）、部件/段归属的偏差清单
   `edge_deviation_list.csv/.json`，按 8 个设施部件归组；
   `mask_cross_check` 另用独立 Sobel 脊线与人工 `edge_mask` 做距离核对。
5. **异常保留率**：`anomalies.evaluate_anomalies` 以 4 个固定椭圆真值区域
   （AN-01 主舱内、AN-02 主舱-管线接头、AN-03 海床散落物、AN-04 左腿基座外）
   为基准，在同一套平滑权重重构出的声学响应通道上，用结构感知干净环
   （外扩 6 px、排除标注边缘带与其它异常区）计算局部对比度保留率
   `retention_rate = C(F_ac,R)/C(I,R)`，逐区域写入
   `anomaly_retention.csv/.json`，并给出朴素等权平均保留率对照与
   `suppressed_regions` 权重压制削减清单。
6. **固定种子独立基准**：单一 `np.random.default_rng(20261205)` 按固定顺序
   生成全部随机量；`scene_meta.json` 附带每级预期尺寸、35 条已知边缘段
   折线坐标与异常真值。重复生成逐像素一致（验收项 `generator_reproducible`，
   另有 `tests/test_generator.py`）。
7. **同源可视化图层**：`visualize.draw_overlay` 把第 0 级逐像素权重热力图、
   标注边缘、偏差位置/方向/幅度标记叠加到同一次融合的 `fused_base` 上，
   导出 `overlay_combined.png`（2× 可读版 + 底部图例）、
   `overlay_weight.png`、`overlay_deviations.png`、`weight_map_l0.png` 与
   `overview_comparison.png` 六联对照；PNG 与 `fused_base.npy` 数组一致性
   由验收项 `visualization_same_run` 校验。
8. **版本化快照与旧版本拒绝**：每轮写入 `snapshots/run_<UTC>_<param8>/`，
   含 `manifest.json`（schema 版本、`param_version`、全部参数、产物 SHA-256
   校验和）、`params.json`、`pyramid_source/`（三波段各级近似/细节）、
   `pyramid_fused/`（融合各级细节与顶层近似）、`weights/`、`reports/`、
   `outputs/`、`inputs/`。`SnapshotStore.gate_for_reconstruction` 在
   schema/参数版本不一致时抛 `StaleSnapshotError`，拒绝过期层级参与重构
   （CLI 退出码 3，`tests/test_snapshot_version.py` 覆盖）；`index.json`
   登记全部轮次，新一轮自动与上一轮比较并写 `previous_comparison.json`
   （底图逐像素差异、边缘/异常指标变化），旧快照永久保留。

## 验收结果（默认参数，固定种子）

`python3 run.py` 结束时 `reports/acceptance_report.json` 给出 14 项检查，
默认配置下全部通过、进程退出码 0。关键实测值（确定性可复现）：

- 金字塔全图重构最大误差 `2.2e-16`；各级尺寸与生成器预期完全一致。
- 贡献占比与权重求和最大误差 `~1e-16`；权重归一化误差 < 1e-12。
- 平滑后融合底图边缘：可信内部采样平均绝对偏移约 `1.0 px`、P95 约
  `1.8 px`、容差（2 px）内比例约 `0.99`、剖面不可定位比例约 `0.046`；
  35 个边缘段中 33+ 段通过段级容差；掩码独立核对超差脊线 `0` 个、
  标注边缘覆盖率约 `0.997`；偏差锚点到标注掩码最大距离 `1.0 px`。
- 异常区域保留率（严格多尺度门控对比口径，验收下限 0.65）：
  AN-01 ≈ `0.90`、AN-02 ≈ `0.70`、AN-03 ≈ `0.83`、AN-04 ≈ `0.80`；
  朴素 0.5 平均对照仅约 `0.46–0.48`，证明逐层权重 + 平滑显著改善异常保留。
- 同参数连续两轮快照底图逐像素差异为 `0`，`previous_comparison.json`
  记录 `same_param_version=true`。

阈值集中在 `fusionlab/config.py`（`edge_tol_px`、`edge_mean_tol_px`、
`edge_p95_tol_px`、`anomaly_min_retention`、`mask_far_edge_max` 等），
可按工程判读标准调整；调整会改变 `param_version`，旧快照将被版本闸门
识别为过期并拒绝参与重构。

## 方法要点与设计取舍

- **为什么权重能抑制彩色晕圈**：声学伪彩的彩色过渡带来自 64×64 低分辨率
  强度场的 LUT + 双线性放大，而权重的可见光项来自全分辨率梯度窗口统计；
  设施真实边缘处可见光梯度证据强，权重自动偏向可见光分量，配合沿边缘
  切向的各向异性平滑，使权重分界沿结构连续、不沿法向扩散。
- **边缘偏移测量的稳健性**：拐角/接头处法向剖面可能与相邻边脊平行或锁定
  到邻近结构峰；代码对搜索边界锁峰记录标记 `resolved=False`、对段端点
  标记 `at_segment_endpoint`，稳健统计只使用可定位的段内点，全部原始记录
  仍保留在 CSV 与叠加图（橙色标记）中，不隐藏歧义。
- **异常保留率口径**：在声学强度同量纲的权重门控响应通道上计算结构干净
  环对比度比，避免可见光/声学两波段灰度尺度差异污染；该口径偏保守
  （多尺度权重会衰减小异常的粗尺度能量），因此验收下限设为 0.65，
  并同时输出朴素平均基线与削减清单供工程师复核。
- **可重复性**：所有随机数来自固定种子；快照 manifest 记录参数版本与产物
  校验和；可视化与数值报告由同一 `RunResult` 内存对象写出。

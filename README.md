# 包装刀模接缝裁剪、折叠映射与对位核验内核

本项目用固定种子在本机生成包装刀模样本，并完成几何解析、显著度、双向 DP 接缝搜索、
折面折叠重采样、跨缝相位/关键图案诊断、事件增量重算比对和 Tk 复核视图。
不访问外部网络，不依赖真实包装数据。

## 环境

要求 Python 3.10+，并安装 NumPy、Pillow 和系统 Tkinter：

```bash
bash scripts/setup_env.sh
# 或在已有 Python 环境中：
python3 -m pip install -r requirements.txt
python3 - <<'PY'
import numpy, PIL, tkinter
print(numpy.__version__, PIL.__version__, tkinter.TkVersion)
PY
```

若系统 Python 缺少 Tkinter，Debian/Ubuntu 可执行：

```bash
sudo apt-get update && sudo apt-get install -y python3-tk
```

当前验证环境为 Python 3.14、NumPy 2.5、Pillow 13、Tk 8.6；`pytest` 用于验收测试。

## 快速运行

```bash
python main.py generate     # 只生成三类固定种子样本
python main.py analyze     # 生成样本、运行完整内核并写出全部产物
python main.py gui         # 启动 tkinter 三栏复核视图
python main.py check        # 运行 pytest 验收套件
bash scripts/run_acceptance.sh
```

固定种子和容差在 `config/default.json`，也可用 `python main.py --seed 20261206 analyze`
或 `--config path/to.json` 覆盖。同参数重复运行的样本图案与几何真值一致。

## 固定种子样本

生成器覆盖三类退化布局：

- `cross_fold`：保护区和关键文字跨竖折线，归属 `P_LEFT`、`P_RIGHT`。
- `edge_touch`：保护区一边与横折线重合；下折面登记标记沿缝注入 `14 px` 相位偏移。
- `corner_press`：保护区包围两条折线交点，归属 `P_LEFT`、`P_TOP`、`P_MAIN`；
  主折面关键标识存在确定性的 `15.6 px` 级相对偏移。

每个样本的 `sample.json` 内嵌：折线折点、折面多边形/目标尺寸/折角、保护区多边形、
保护区质心真值、逐折面解析映射基准、相位真值、关键锚点和一组尺寸/折角形变事件。

## 内核流程

1. **几何解析**（`packaging_studio/geometry.py`）：栅格化折面/保护区，提取边界像素集合，
   建立分区、保护区权重图、折面距离场，核对折线端点是否在画布内及是否落在相邻折面边界。
2. **显著度**（`packaging_studio/saliency.py`）：Sobel 梯度能量乘以
   `1 + 边界增益 * exp(-到折面边界距离/σ)`，再叠加保护区优先级。公式保证同梯度下
   保护区像素显著度严格高于非保护区像素；输出热力图和内外分布统计。
3. **DP 接缝**（`packaging_studio/seams.py`）：每个折面分别做纵向和横向 DP，
   路径节点必须位于折面掩码且不得进入保护区；代价含梯度、边界邻域、显著度和平滑转移。
   输出路径坐标、逐节点代价/转移代价/累计代价；不连通时给出方向、不可达轴坐标和瓶颈保护区单元。
4. **折叠映射**（`packaging_studio/mapping.py`）：以折线方向建立 `u` 沿缝轴、
   `v` 指向折面内部的坐标框架，按折边方向角做补偿，双线性重采样到目标尺寸；
   同时 warp 保护区掩码并计算实测中心与折线解析中心的误差向量。
5. **对位诊断**（`packaging_studio/diagnostics.py`）：检测折线与保护区相交、
   沿缝剖面的局部相位偏移和连贯对齐残差、关键颜色标识保留度与相对保护区中心位移；
   输出 `protection_crossing`、`phase_excess`、`displacement_excess` 三类问题和
   `move_seam`、`translate_pattern`、`shrink_protection` 三类建议。
6. **增量核验**（`packaging_studio/incremental.py`）：尺寸/折角事件只使受影响折面的
   DP 与映射失效，复用几何/显著度和无关折面结果；再与更新后全量结果逐像素、逐路径、
   逐诊断结构比较。差异按 `dp_seam_search`、`fold_mapping_resample`、
   `analytic_center_mapping`、`phase_and_diagnostic_refresh` 归因。
7. **桌面视图**（`packaging_studio/gui.py`）：左栏展开图叠加路径和问题定位，
   中栏逐折面图案稿/标注，右栏问题树、详情和建议；三类问题分别使用红、橙、紫颜色，
   点击问题会切换样本/折面、绘制十字定位并显示坐标与度量。

## 产物

`python main.py analyze` 写入 `outputs/`：

- `verification_report.json`、`summary.md`：总体验收和逐样本状态。
- `cases/<case_id>/sample.json`：含真值和事件的完整样本。
- `cases/<case_id>/geometry.json`、`geometry_arrays.npz`：折面编号、边界像素、归属和数组。
- `cases/<case_id>/saliency/`：显著度热力图、灰度图、数组和统计。
- `cases/<case_id>/seams.json`：双向 DP 路径与累计代价明细。
- `cases/<case_id>/mapping.json`、`face_drafts/`：逐折面目标稿、标注稿和中心位移。
- `cases/<case_id>/diagnostics.json`、`phase/`：问题、相位曲线和图像。
- `cases/<case_id>/unfolded_overlay.png`、`mapping_sheet.png`：复核图。
- `cases/<case_id>/incremental_verification.json`：事件局部重算 vs 全量比对。
- `cases/<case_id>/report.md`：人读诊断报告。

## 验收命令

```bash
python -m pytest -q tests/test_kernel.py
```

测试会重新运行固定种子全链路，并断言：三类布局与质心真值、折线端点边界、
DP 零保护区穿越及失败定位、映射中心容差、`14 px` 注入相位被检出、角部位移超差、
六个形变事件的增量结果与全量结果逐像素完全一致，以及 Tk 视图可构建和选择问题。

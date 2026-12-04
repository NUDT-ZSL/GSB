# 斗拱木构数字化修缮预览：法线 / 切线 / 接缝诊断流水线

面向古建木构斗拱修缮场景的一套**确定性、可复现、可验收**的 Python 工程：
从构件测绘三角网格、逐顶点 UV、接缝边标记、材质法线贴图与巡检相机位姿出发，
完成面积加权平滑法线、逐三角形切线基（Gram-Schmidt）、接缝翻转/法线突变检测、
解析参考法线核对与交叉标注、法线贴图驱动的光照预览与异常标注、
逐构件版本快照与重测/换图比对，并自动生成中文构建报告与验收自查。

本题样本（网格、UV、接缝、法线贴图、相机、解析参考法线）全部由内置确定性生成器
按固定种子在本地产生，**不依赖外部数据集或网络服务**；运行期唯一第三方依赖是 NumPy
（PNG 读写使用 Python 标准库 `zlib/struct` 自行实现）。

## 1. 环境准备（Linux / WSL Ubuntu）

```bash
cd dougong_restoration
python3 -m virtualenv venv            # 或 python3 -m venv venv（需 python3-venv）
venv/bin/python -m pip install --upgrade pip
venv/bin/pip install -r requirements.txt   # numpy>=2.0
```

当前交付环境已在 `venv/` 中安装 Python 3.14.4 + NumPy 2.5.5 并完成全量运行。
若系统 Python 已带 NumPy，也可直接 `python3 run_pipeline.py all`。

## 2. 一键运行

```bash
venv/bin/python run_pipeline.py all      # 生成三版本样本 -> 全量分析 -> 10 相机渲染 -> 快照比对 -> 报告 -> 14 项验收
venv/bin/python acceptance_check.py      # 单独运行验收（退出码 0 = 全部通过）
venv/bin/python tests/test_core.py       # 核心算法自测（绕序/镜像/退化/法线/PNG）
venv/bin/python run_pipeline.py pipeline # 只跑流水线并生成报告
```

全量运行约 90 秒（含 10 个相机软件光栅渲染）。关键产物：

- `output/reports/构建报告.md` —— 可落地构建报告（结论、表格、图像、处置建议、验收）
- `output/acceptance_summary.json` —— 14 项验收检查结果
- `output/tables/` —— 全部 CSV/JSON/NPZ 清单
- `output/images/` —— 10 个相机的 `render_*`（异常标注预览）、`shaded_*`（纯光照）、
  `angle_*`（夹角热力图）及逐像素 `angle_*.npy` / `trimap_*.npy`
- `output/snapshots/v1/`、`output/snapshots/v2_retest/` —— 逐构件确定性快照与 manifest
- `data/sample_v1/`、`data/sample_v2_retest/`、`data/sample_v2_texture/` —— 三版本样本

## 3. 代码结构

```
src/dougong/
  config.py      路径、固定种子、全部阈值
  pngio.py       标准库 PNG 读写（8-bit，支持滤波反演）
  model.py       Component / Camera / Scene 数据模型与样本磁盘 IO
  generator.py   确定性样本生成器（7 构件 / 312 接缝对 / 10 相机 / 解析参考法线 / 缺陷植入）
  normalmap.py   解析雕花高度场、切线空间法线贴图生成、双线性采样与基变换
  meshutil.py    面法线、面积、边-三角形邻接
  normals.py     面积加权邻域平滑法线 + 参考误差
  tangent.py     UV/位置差分切线 + Gram-Schmidt 基 + 退化标记/安全兜底
  seams.py       接缝翻转检测、法线突变统计、按接缝/区域分组
  verify.py      解析参考法线核对 + 超限顶点-接缝交叉标注 + 根因判定
  raster.py      NumPy 软件光栅器（针孔相机、透视校正插值、深度缓冲）
  overlay.py     异常着色、接缝状态线、误差顶点圆点、夹角热力图
  snapshot.py    确定性 NPZ 快照、内容哈希、版本 diff
  report.py      中文构建报告
  pipeline.py    端到端编排
run_pipeline.py  CLI 入口（all / pipeline / check）
acceptance_check.py  验收脚本
tests/test_core.py   算法自测
```

## 4. 业务要求与输出对应

| 要求 | 实现 | 主要产物 |
| --- | --- | --- |
| 1 面积加权平滑法线 | 叉积（2×面积×面法线）按顶点累加，单位化，统计邻域面积/三角形数 | `tables/vertex_normals.csv`、`tables/normal_field.npz` |
| 2 逐三角形切线基 | UV-位置差分求 T_raw/B_raw，对三角形平滑法线 Gram-Schmidt；退化/近奇异出标记且无 NaN | `tables/tangent_bases.csv`、`tables/tangent_markers.csv`、`tangent_bases.npz` |
| 3 接缝翻转清单 | 两侧 `det(T,B,N)<0` 或 `angle(B_一侧,N_对侧)>150°`，记录边/构件对/依据 | `tables/seam_flip_list.csv`、`seam_flip_records.csv` |
| 4 法线突变清单与分组 | 接缝两侧平滑法线夹角 >12°，含角度/边标识/相邻三角形；按接缝与雕花区域分组 | `tables/seam_normal_jump_list.csv`、`seam_jump_group_by_seam.csv`、`seam_jump_group_by_region.csv` |
| 5 确定性样本生成器 | 固定种子解析曲面：檐柱/坐斗/拱臂/下枋/上枋/雕花板/雕花挂落 + 接缝标记 + 法线贴图 + 相机 + 逐顶点解析参考法线 | `data/sample_v1/`（含 `ground_truth.json` 缺陷索引，仅验收引用） |
| 6 法线贴图驱动预览与异常标注 | 逐像素采样贴图→逐三角形基变换→光照；异常仅由 `夹角(变换法线, 平滑法线)>22°` 判定，叠加红区与接缝状态线 | `output/images/render_v1_*.png`、`angle_*.png/.npy` |
| 7 参考核对与交叉标注 | 逐顶点比角（容差 5°），输出超限顶点与雕花区域；与接缝突变/翻转空间交叉并给出根因 | `tables/reference_error_vertices.csv`、`vertex_normal_check.csv`、`cross_annotation.csv`、`seam_diagnosis_summary.csv` |
| 8 版本快照与比对 | 逐构件平滑法线+切线基确定性快照；v1→v2 重测 diff；换贴图场景指纹比对 | `output/snapshots/`、`tables/snapshot_diff.json`、`snapshot_update_list.csv`、`texture_replace_compare.json` |

## 5. 样本设计与诊断结论（验收基线）

生成器在基线样本中植入四类可复现问题，对应真实决策分支（流水线诊断不读取
`ground_truth.json`，仅验收脚本与报告引用其精确索引）：

- **T1 切线/UV 翻转**：`carved_panel` 下接缝 `SEAM-01` 整条边带 UV.u 镜像 →
  96 条接缝记录雕花板侧 `basis_det=-1`，而两侧几何法线夹角仅约 4°；
  `cam_seam_L1` 中异常像素 73% 落在该带、异常像素 83% 属于 T1 三角形 → 判定为
  **UV/切线构建问题（处理侧修复，无需补测）**。
- **G1 测绘粗差**：`SEAM-02` 上接缝 u≈0.28 段 84 个顶点位置粗差（含尖峰）→
  12 条突变记录（最大约 85°），G1 顶点参考误差最大 94.4°，44 个邻近顶点交叉标注为
  `geometry_survey_error_suspect` → 判定为**测绘几何错误（回现场补测）**。
  v2 重测样本移除粗差后，G1 区域最大误差降至 7.1°，快照 diff 中**仅 `carved_panel` 更新**
  （法线最大变化 90.9°），其余 6 个构件快照 NPZ 的 SHA256 与内容哈希完全不变。
- **X1 贴图缺陷**：`carved_frieze` 的 v1 法线贴图 G(V) 通道翻转且强度过冲 →
  挂落区角度异常像素 77,870；更换正确贴图（`data/sample_v2_texture`）后降至 11,190
  （-85.6%），全部构件几何快照指纹一致 → 判定为**更换贴图**。
- **J1/J2 真实装配夹角**：`SEAM-CD` 柱-斗 48 条记录夹角 17.6°–23.1°，但柱/斗法线
  参考误差中位数≈0.01°；`SEAM-03` 挂落-上枋几何夹角约 1.8° → 真实接缝，无需处理。

最终 `acceptance_check.py` 的 14 项检查全部通过（确定性、IO 往返、参考误差、
切线无数值异常、翻转/突变清单、交叉标注、渲染异常空间一致性、换图收敛、
快照仅更新受影响构件且字节一致、图像有效、10 相机齐备）。

## 6. 阈值调参

所有阈值集中在 `src/dougong/config.py`（参考容差 5°、突变 12°、翻转反向 150°、
光照异常 22°、UV 奇异正弦 1e-4、交叉邻近 0.08 m、快照变化 0.1°），
可按现场数据密度与材质特性调整后重跑。

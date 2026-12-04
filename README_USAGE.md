# 浮游生物显微序列三维重建内核（本机离线）

仅依赖 NumPy 与 Pillow，无 OpenCV / 无网络，全部算法在本机运行。

## 目录结构

- `configs/pipeline_config.json`：相机内参、帧间隔、载物台位移、参考标志物及各阶段门限。
- `plankton/generator.py`：固定种子显微图像序列生成器（含三维位置/体长真值、参考标志物、弱纹理与高重叠场景）。
- `plankton/features.py`：Harris 角点、强度+梯度归一化描述子、最近邻比值匹配（含交叉校验）。
- `plankton/pose.py`：归一化 8 点本质矩阵、RANSAC、本质矩阵分解、cheirality 与已知运动方向先验。
- `plankton/triangulate.py`：多视图 DLT + 高斯-牛顿精化、视差角/负深度/重投影拒收、轨迹构建。
- `plankton/reference_triangulation.py`：独立参考实现（射线最近点法，与 DLT/SVD 不同的方程路径）。
- `plankton/scale.py`：载物台位移与背景参考标志物双源绝对尺度、残差与冲突标记。
- `plankton/segmentation.py` / `plankton/overlap_split.py`：三维密度聚类、碎簇合并、重叠对分离与依据记录。
- `plankton/degradation.py`：匹配/位姿/三角化失败区域的降级标记与隔离。
- `plankton/attribution.py`：被测与独立三角化逐点比对，按匹配偏差/位姿偏差/数值问题归因。
- `plankton/validation.py`：用生成器真值核对个体位置、体长与计数。
- `plankton/cli.py`：命令行入口。
- `tests/test_end_to_end.py`：端到端冒烟测试。

## 使用

```bash
pip install -r requirements.txt

# 生成单个场景（nominal / weak_texture / overlap）
python3 -m plankton.cli generate --scenario nominal --out-dir runs/seq_nominal --frames 5

# 运行完整流水线并输出报告与真值核对
python3 -m plankton.cli run \
  --sequence-dir runs/seq_nominal \
  --report runs/report_nominal.json \
  --validation runs/validation_nominal.json

# 一键生成并处理全部三个场景
python3 -m plankton.cli all --work-dir runs --frames 5

# 端到端测试
python3 tests/test_end_to_end.py
```

## 降级语义

- 匹配数低于 `min_matches`：帧对标记 `matching_insufficient`，不参与位姿与重建。
- RANSAC 内点低于 `min_inliers` 或分解多解歧义：标记 `pose_unreliable`。
- 视差角过小、负深度、重投影超差、同名点不足或深度不合理：点被拒收并隔离，
  绝不计入个体数量与体长统计。
- 全部位姿不可用时尺度优雅降级为单位尺度并标记 `scale_unavailable`。

## 物理单位

重建先在无量纲单位下进行，再由载物台已知位移（主）与参考标志物边长（校核）
估计绝对尺度；点云坐标、个体位置与体长统一换算为毫米。两源相对差异超过
`scale.tolerance` 时输出 `scale_conflict`。

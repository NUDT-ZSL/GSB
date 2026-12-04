# 复合材料层合板 LOD 检测培训渲染内核

一个仅依赖 NumPy 的本地、可重复运行的复合材料多层网格渲染与细节层级（LOD）选择内核。它按相机视角逐帧选择铺层细节，在层级切换时生成严格线性插值的混合网格，对损伤区域强制 L0 并叠加与覆盖边界一致的高亮轮廓，同时输出图像序列、可核对选择记录、诊断视图和多轮阈值快照。

## 快速运行

```bash
# WSL Ubuntu：创建虚拟环境并安装唯一运行时依赖 NumPy
bash setup_env.sh

# 生成固定种子样本；相机序列位于 config/camera_sequence.json
./.venv/bin/python generate_sample.py

# 运行 3 个阈值轮次：1.0 px、2.5 px、5.0 px
./.venv/bin/python main.py run

# 端到端验收
./.venv/bin/python run_acceptance.py

# 或一条命令完成样本、流水线和验收
bash run_demo.sh
```

若当前 `python` 已安装 NumPy，也可以直接运行：

```bash
python main.py run
python run_acceptance.py
python -m unittest discover -s tests -v
```

本机已验证 Python 3.14.4 + NumPy 2.5.5；项目虚拟环境位于 `.venv/`，已被 `.gitignore` 忽略。

## 诊断视图

运行完成后打开：

- `output/diagnostic.html`：轮次、帧、基础渲染、最终叠加图、高亮叠加、逐铺层误差/阈值/损伤状态和同帧跨轮对比。
- `output/acceptance_report.md`：独立验收结果。
- `output/latest_campaign.json`：最新一次 campaign 的轮次目录和记录指针。

## 输入与配置

- `config/kernel_config.json`：固定种子、5 层铺层网格参数、LOD 级数与误差边界、渲染、混合、损伤高亮参数和损伤标记。
- `config/camera_sequence.json`：16 个近距、中距、远景相机帧，包含位置、目标点、FOV 和分辨率。
- `config/threshold_rounds.json`：多轮屏幕误差阈值与混合权重。
- `data/composite_laminate_sample.npz`：固定种子生成的每层顶点、法线、三角形、损伤标记，以及每级 LOD 的解析参考网格和误差。
- `data/sample_reference_summary.json`：样本、标记和各级 LOD 数量/误差摘要。

样本种子为 `20261205`。每层是 33×33 的规则参数网格，共 1089 个顶点、2048 个三角形；5 层沿 Z 向分层排列，并包含 4 个带层号、中心和半径的损伤标记。

## 核心算法

1. **固定种子多层样本**：使用 `numpy.random.default_rng(seed)` 生成确定性的层间起伏、次级波动和微扰动；逐顶点法线由三角形面积加权计算。
2. **多级 LOD**：采用与原网格对齐的结构化顶点聚类/行列折叠，步长为 `1, 2, 4, 8, 16`，形成 L0–L4。每级记录顶点数、三角形数、比例、RMS/最大误差、误差上界和配置边界；构建时强制 `error_upper_bound <= configured_error_bound`。
3. **解析误差基准**：所有 LOD 顶点都是原网格顶点子集且 XY 坐标严格对齐。LOD 与原网格的 Z 场在对齐三角剖分上均为分段线性，因此通过全部原网格顶点的网格单元插值可得到精确最大误差。NPZ 中另存 `ref_layer_XX_level_YY_*` 参考数据供验收独立比对。
4. **屏幕误差换算**：

   ```text
   focal_px = image_height / (2 * tan(fov_y_deg / 2))
   depth    = (layer_center - camera_position) · camera_forward
   scale    = focal_px / depth                 # px / world unit
   screen_error_px = geometric_error_upper_bound * scale
   ```

   相机使用 Z-up look-at 基向量，深度是相机前向轴深度，不是简单欧氏距离。每帧每层输出全部 LOD 的屏幕误差、所用阈值、视深和投影缩放。
5. **层级选择**：L0 为最高细节、编号越大越粗；在满足 `screen_error <= threshold` 的层级中选择编号最大的可接受层级（最粗可用层）。损伤标记所属层直接覆盖为 L0，并记录原始选择、强制原因和覆盖统计。
6. **几何渐变混合**：相邻帧有效层级变化时，在较细层级拓扑上建立到较粗层级对应顶点的确定性映射；混合位置严格按

   ```text
   morph_vertex = (1 - weight) * from_endpoint + weight * to_endpoint
   ```

   生成。每个切换事件保存权重、对应关系、连线误差和 `morphs/frame_XXX_layer_YY.npz`；验收断言最大连线误差为 0。
7. **损伤覆盖与高亮**：按标记 XY 中心和半径选择三角形质心在圆内的网格区域，提取仅被一个覆盖三角形使用的边作为实际覆盖边界。高亮由半透明覆盖填充、橙色辉光、按屏幕宽度缩放且带最小像素宽度的黄色轮廓和中心环组成；叠加层独立输出为 RGBA PNG，远距时仍绘制屏幕空间轮廓。
8. **统计与报告**：每帧输出所选误差分布分位数、切换事件、损伤强制层数、被阈值拒绝的粗层级候选和最终超阈值情形；每个轮次生成 JSON、CSV 和 Markdown 报告。
9. **多轮快照持久化**：每次 campaign 使用唯一时间戳目录；每个轮次先写入隐藏暂存目录，生成 SHA-256 清单并读回校验，再原子重命名为正式轮次目录。轮次目录包含 `manifest.json` 与 `integrity_verified.json`，重复运行不会覆盖或残留半写入轮次。
10. **跨轮对比**：按 `(frame_index, layer_id)` 对齐 R1/R2/R3，输出 `comparison_report.json/.csv/.md` 和诊断视图中的同帧对比。

## 输出目录

```text
output/
  diagnostic.html                 # 交互式诊断视图
  latest_campaign.json             # 最新 campaign 指针
  acceptance_report.json/.md      # 验收结果
  campaigns/<campaign_id>/
    comparison_report.json/.csv/.md
    R1_strict_1px/
      selection_records.json      # 每帧每层完整选择记录
      frame_statistics.json       # 误差分布与切换统计
      selection_report.md/.csv
      lod_hierarchy_report.json
      manifest.json
      integrity_verified.json
      renders/frame_XXX.png       # 无高亮基础渲染
      highlights/frame_XXX.png    # RGBA 高亮叠加
      composites/frame_XXX.png    # 最终叠加图像序列
      morphs/frame_XXX_layer_YY.npz
    R2_balanced_2p5px/ ...
    R3_smooth_5px/ ...
```

当前内置序列在三轮中分别产生 2、8、8 次有效层级切换；同一帧不同阈值共有 15 个帧-铺层选择差异。具体数值以最新 `output/acceptance_report.json` 和报告为准。

## 验收覆盖

`run_acceptance.py` 会独立完成：

- NPZ 参考 LOD 与运行时 LOD 的顶点、三角形、误差一致性；
- 每级误差上界不超过配置边界；
- 16 帧 × 5 层的投影缩放和屏幕误差公式重算；
- 阈值选择规则与损伤 L0 强制规则重算；
- 4 个损伤标记在最近/最远视角下的覆盖数量、边界、图像高亮像素；
- 18 个实际混合事件及合成混合的严格连线约束；
- 三轮快照 SHA-256 读回校验、对比文件和诊断 HTML；
- 快照目录互不覆盖且无暂存残留。

当前验收结果为 `83/83 PASS`。

## 命令行

```bash
python main.py run [--config config/kernel_config.json]
python main.py sample
python main.py verify
```

运行时只依赖 NumPy；PNG 编码、JSON/CSV/Markdown 报告和 HTML 诊断视图均使用 Python 标准库生成。

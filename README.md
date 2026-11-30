# RoadTex 多视角路面表面恢复与模拟器贴图导出

RoadTex 将固定种子生成的多视角道路照片投影到统一的“路面 + 设施表面”参数化图集，分离漫反射纹理与水膜镜面反光，按标线真值恢复锐利边缘，在污渍区域执行邻域块匹配纹理合成，最后按相机参数重投影为逐视角清晰底图并生成核验报告。

全流程只依赖 Python、NumPy 与 Pillow，不访问网络、不使用外部模型或服务。所有输入、纹理、清晰图、状态缓存和报告均写入本地目录。

## 环境

```bash
python3 --version
python3 -m pip install -r requirements.txt
```

已验证环境：Linux/WSL Ubuntu、Python 3.14、NumPy 2.5、Pillow 13。

## 快速验收

一键生成小尺寸样本，执行全量基线、单视角变更增量、变更后全量和一致性核验：

```bash
python3 roadtex.py acceptance --output artifacts/roadtex_acceptance
```

全尺寸默认样本：

```bash
python3 roadtex.py acceptance \
  --output artifacts/roadtex_acceptance_full \
  --seed 20261130 \
  --width 480 --height 360 \
  --atlas-width 320 --atlas-height 320
```

`main.py`、`roadtex.py` 与 `python3 -m roadtex` 是等价入口。

## 分步命令

```bash
# 1. 固定种子生成多视角样本
python3 roadtex.py generate \
  --output artifacts/demo_dataset \
  --seed 20261130 --views 6 \
  --width 480 --height 360 \
  --atlas-width 320 --atlas-height 320

# 2. 全量投影、分解、保边、补全、重投影与报告
python3 roadtex.py run \
  --dataset artifacts/demo_dataset \
  --output artifacts/demo_output

# 3. 仅替换一个视角的照片后局部重算
python3 roadtex.py incremental \
  --dataset artifacts/demo_dataset \
  --baseline artifacts/demo_output \
  --output artifacts/demo_incremental_image \
  --view view_000 \
  --image artifacts/new_view_000.png

# 4. 仅修改一个视角的相机参数后局部重算
python3 roadtex.py incremental \
  --dataset artifacts/demo_dataset \
  --baseline artifacts/demo_output \
  --output artifacts/demo_incremental_camera \
  --view view_000 \
  --camera artifacts/new_view_000_camera.json

# 5. 对比增量与同变更条件下的全量结果
python3 roadtex.py verify \
  --incremental artifacts/demo_incremental_image \
  --full artifacts/demo_full_after_change

# 6. 查看报告摘要
python3 roadtex.py inspect --output artifacts/demo_output
```

相机参数变更可只提供需要覆盖的字段，未提供字段继承原相机 JSON。`intrinsics` 必须是 `3x3`，`extrinsics` 必须是 `4x4` 世界坐标到相机坐标变换。

## 输入契约

生成器输出目录包含：

```text
dataset/
  manifest.json
  cameras.json
  surface/
    surface_texture_reference.png
    facility_texture_reference.png
    marking_labels_reference.png
    stain_labels_reference.png
    stained_surface.png
    specular_base_reference.png
    stain_alpha_reference.png
    surface_texture_reference.npy
  views/
    view_000.png
    view_000_camera.json
    view_000_marking_mask.png
    view_000_stain_mask.png
  references/
    view_000_clean.png
  truth/
    view_000_reflection.png
    view_000_ground_valid.png
    marking_labels.npy
    stain_labels.npy
    stain_alpha.npy
```

`manifest.json` 的关键字段：

- `surface_layout.atlas_width/atlas_height`：统一参数化图集尺寸。
- `surface_layout.world_bounds`：图集对应的世界平面范围；当前样本为 `z=0` 的路面与设施表面公共平面。
- `surface_layout.road_world_y_max`：路面与设施表面的图表分界。
- `surface_layout.charts`：`road_surface` 和 `facility_surface` 的图集/世界范围。
- `views[]`：每视角照片、相机、标线掩码、污渍掩码和干净参考图路径。
- `markings[]`：标线对象编号与名称。

标线掩码为 `uint8` 标签图：`0` 为路面背景，`1..7` 分别为左右/中心车道线、停止线和三类导向箭头。污渍掩码为 `uint8` 区域图：`0` 为无污渍，正整数为污渍连通区域编号。两者在输入阶段必须互不重叠。

## 输出契约

```text
OUT/
  projection/
    view_000_surface_sample.png
    view_000_valid_mask.png
    view_000_reprojection_residual.npy
    coverage_count.npy
    coverage_count.png
    reprojection_residual_mean.npy
    reprojection_residual_max.npy
    reprojection_residual_mean.png
    marking_labels.png
    stain_mask.png
    projection_summary.json
  surface/
    diffuse_raw.png
    specular_mask.png
    specular_strength.png
    view_000_specular_mask.png
    marking_edge_band.png
    edge_restored.png
    restored_surface.png
    restored_surface.npy
    stain_completion.json
  simulator/
    surface_atlas.png
    surface_atlas.npy
    road_surface.png
    facility_surface.png
  views/
    view_000_clear.png
    view_000_ssim.png
  reports/
    verification_report.json
    verification_report.md
  state/
    surface_state.npz
    run_state.json
  run_manifest.json
  texture_manifest.json
  incremental_report.json          # 仅增量运行
  incremental_consistency.json     # 仅 verify 命令
```

`coverage_count.npy` 与 `reprojection_residual_mean.npy` 均为图集尺寸的二维数组。`view_*_reprojection_residual.npy` 保存该视角对各图集像素的逐采样残差；无效区域残差为 `0`，有效区域在 `view_*_valid_mask.png` 中标出。

`stain_completion.json` 逐污渍区域记录：

- 区域编号、像素数和 bbox；
- 补全后邻域残留 `residual`；
- 原污渍观测差异 `observed_difference`；
- 所有块匹配供体的目标坐标、来源坐标、匹配代价和填充像素数；
- 供体来源包围盒 `source_bbox`。

## 算法说明

### 1. 统一参数化投影

图集每个像素中心映射到世界平面点，再使用相机外参和内参投影到原照片。有效覆盖通过地面射线求交确认。每个图集像素输出：

- 被多少个视角覆盖；
- 各视角的采样颜色；
- 连续投影坐标到最近整数像素之间的亚像素重采样残差。

多视角标线/污渍掩码先按相机参数反投回图集。细标线使用“掩码像素溅射 + 连通闭合”融合，避免最近邻反向采样漏掉 1 像素宽的车道线。

### 2. 漫反射与水膜镜面分离

先在每个图集像素上计算多视角中值光度基准，通过视角间亮度差与局部一致性检测水膜高光。检测阈值随相机视线掠射角调整。随后只用未判为高光的视角观测聚合漫反射纹理；若无干净视角，使用低分位亮度回退。

输出共享漫反射图、逐视角镜面掩码、合并镜面掩码和镜面强度。标线标签区域会从镜面掩码中排除，避免把白色漆面误判为水膜。

### 3. 标线边缘保持

标线真值标签用于限定恢复：

- 标线内部用高亮漆面颜色重建，并保留局部高频磨损纹理；
- 标线边界邻域按标签分类分别估计背景/漆面局部颜色；
- 背景侧只做轻微约束，避免抹平真实沥青纹理；
- 重投影后逐对象、逐连通片段计算真值边界与恢复边界的有向欧氏距离，输出均值、p95 和最大值。

### 4. 污渍块匹配补全

每个污渍连通区域从外围未受污渍影响的漫反射纹理中搜索候选块。匹配代价包含：

- 已知像素颜色 SSD；
- 候选块与目标真值标线标签的差异；
- 局部结构张量主方向差异；
- 距离惩罚。

候选块不得包含任何污渍像素，标线标签必须与污渍下方真值连续。补全从区域边界向内部推进，记录每个块的目标/来源位置和代价。

### 5. 重投影与 SSIM

恢复后的图集按每个相机参数反向射线采样，生成各视角清晰底图。使用局部窗口 SSIM 与对应干净参考图比较，同时统计：

- 全路面+设施表面的 SSIM；
- 仅设施表面区域的 SSIM；
- 低于阈值的视角编号。

### 6. 增量重算

单视角照片或相机变更时：

1. 只重新计算该视角到图集的观测；
2. 更新该视角覆盖区域的覆盖率与重采样残差；
3. 重算受影响图集区域的漫反射/镜面分解；
4. 同步更新全局标线漆面颜色和受影响污渍连通域；
5. 只重投影实际发生纹理变化的视角，其余视角沿用基线文件；
6. 报告沿用未受影响视角的核验记录，并重建全局统计。

`verify` 同时比较恢复表面数组、逐视角清晰底图和核验报告核心字段。当前测试结果为 `mismatch_pixels=0`、`max_abs_difference=0.0`。

## 默认阈值

阈值集中在 `roadtex/constants.py`，可通过 `--thresholds '{"key": value}'` 覆盖。

| 指标 | 默认阈值 |
| --- | ---: |
| 每图集像素最少视角覆盖 | ≥ 2 |
| 平均重投影残差 | ≤ 0.52 px |
| 最大重投影残差 | ≤ 0.76 px |
| 标线平均边缘偏差 | ≤ 1.10 px |
| 标线最大边缘偏差 | ≤ 7.50 px |
| 污渍残留 | ≤ 0.115 |
| 反光抑制比例 | ≥ 0.62 |
| 全表面 SSIM | ≥ 0.780 |
| 设施表面 SSIM | ≥ 0.780 |

## 核验报告

`reports/verification_report.json` 包含：

- 投影逐视角覆盖率、平均/p95/最大残差，以及图集级覆盖率统计；
- 漫反射/镜面掩码面积与比例；
- `ssim.values`、`ssim.below_threshold_view_ids`；
- `ssim.facility_values`、`ssim.facility_below_threshold_view_ids`；
- 逐视角污渍残留、原观测差异、反光抑制比例、标线均值/最大值/对象片段明细和 SSIM；
- `failures[]`：未达标类型、视角编号、图集坐标样本、数值、阈值和受影响文件名。

报告与各核验项使用同一批内存数值构建，避免“报告结论”和“明细数值”分叉。

## 结构化错误与原子输出

非法输入以退出码 `2` 拒绝；CLI stderr 输出：

```json
{
  "ok": false,
  "error": {
    "code": "E_MASK_SIZE",
    "message": "marking mask size does not match photo",
    "files": [".../view_000_marking_mask.png", ".../view_000.png"],
    "details": {"mask_size": [239, 179], "image_size": [240, 180]}
  }
}
```

| 错误码 | 含义 |
| --- | --- |
| `E_SCHEMA` | 清单或字段结构非法 |
| `E_CAMERA_INTRINSICS_SHAPE` | 内参不是 `3x3` |
| `E_CAMERA_EXTRINSICS_SHAPE` | 外参不是 `4x4` |
| `E_CAMERA_VALUE` | 相机含非有限值、退化矩阵或非法底行 |
| `E_IMAGE_MISSING` | 输入照片/参考/相机文件缺失 |
| `E_IMAGE_SIZE` | 图像尺寸非法或与相机尺寸不一致 |
| `E_MASK_SIZE` | 掩码尺寸与图像不一致 |
| `E_MASK_VALUE` | 掩码值非法 |
| `E_MASK_CONFLICT` | 污渍掩码与标线掩码重叠 |
| `E_SURFACE_HOLE` | 参数化表面存在零覆盖空洞 |
| `E_NUMERIC` | 处理过程出现非有限或越界数值 |
| `E_INCREMENTAL_BASE` | 增量基线缺失、视图不匹配或非目标视角发生变化 |

全量与增量都先在暂存目录完成全部计算和写入，成功后整体替换目标目录。任何错误都不会留下部分写出的贴图文件。

## Python API

```python
from roadtex import (
    generate_dataset,
    run_full_pipeline,
    incremental_recompute,
    verify_incremental,
)

generate_dataset("data/demo", seed=20261130)
baseline = run_full_pipeline("data/demo", "out/full")
incremental = incremental_recompute(
    "data/demo",
    "out/full",
    "out/incremental",
    view_id="view_000",
    image_path="new_view_000.png",
)
consistency = verify_incremental("out/incremental", "out/full_changed")
```

`run_full_pipeline` 还支持 `thresholds`、`parameters`、`image_overrides` 和 `camera_overrides`；`incremental_recompute` 支持 `camera_payload`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖：

- 同 seed 数据集文件哈希一致；
- 全量投影、分解、补全、重投影和报告全部达标；
- 污渍补全供体坐标与残留记录；
- 单视角照片变更的增量/全量零差异；
- 单视角相机变更的增量/全量零差异；
- 相机维度、掩码尺寸、掩码重叠、表面空洞四类结构化错误；
- 错误时不产生部分贴图。

# 船体多层透明涂层合成与复核内核

本仓库实现一套仅依赖 Python + NumPy 的本机透明合成内核。它读取固定整数种子生成的船体检测样本，完成逐像素深度剥离、透明度加权合成、腐蚀凹坑可见性、解析球壳色偏核对、单层修改后的局部重合成、局部/全量逐像素比对和离屏诊断图输出。所有几何、层序、遮挡和色偏结论都落在可反查的片段表与结果文件中。

## 环境

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

运行环境只需要 NumPy；PNG 写入、CSV/JSON 读写均使用标准库实现。

## 固定种子样本

样本已经随仓库放在 `data/` 下，也可以用同一入口重新生成：

```bash
python3 generate_samples.py --preset all
```

固定默认种子为 `20261206`，生成三个场景：

| 目录 | 用途 |
| --- | --- |
| `data/scene_two_layers/` | 两层透明涂层样本，凹坑仍可见 |
| `data/scene_four_layers/` | 四层透明涂层样本，含局部厚层异常和部分遮挡 |
| `data/scene_occluded_pit/` | 四层完全遮挡凹坑样本 |

每个场景目录包含：

- `scene.npz`：各涂层分界面顶点/三角形、基底网格、凹坑深度场
- `metadata.json`：相机位姿、层编号、分界面来源、逐层不透明度/折射率/名义厚度、凹坑参数
- `measurements.csv`：船体测厚点及所属舱室编号
- `cabins.json`：舱室位置
- `weld_image.npy`：焊缝影像
- `background_cabin.npy`：背景舱室图像
- `sphere_shell_reference.csv`：解析透明球壳厚度-颜色参考
- `generation_manifest.json`：种子、层数、文件 SHA-256，便于复核样本未被改动

## 一次执行

四层主场景：

```bash
python3 run_inspection.py \
  --data data/scene_four_layers \
  --output output/scene_four_layers
```

两层验收场景：

```bash
python3 run_inspection.py \
  --data data/scene_two_layers \
  --output output/scene_two_layers \
  --modify-layer 1
```

完全遮挡场景：

```bash
python3 run_inspection.py \
  --data data/scene_occluded_pit \
  --output output/scene_occluded_pit
```

默认修改第 1 层厚度 `+0.004 m`；也可以只改折射率：

```bash
python3 run_inspection.py \
  --data data/scene_four_layers \
  --output output/ior_case \
  --modify-layer 2 \
  --thickness-delta 0 \
  --ior 1.63
```

可调参数：

- `--max-overlays`：半透明叠加层数上限，默认 `2`
- `--modify-layer`：单层修改的层编号，默认 `1`
- `--thickness-delta`：分界面沿相机方向平移量，默认 `0.004 m`
- `--ior`：修改后的折射率，默认沿用原值
- `--transmittance-threshold`：凹坑在终端基底前仍可见的累计透射率阈值，默认 `0.05`
- `--color-tolerance`：色偏超差 RGB L2 阈值，默认 `0.020`

场景校验失败时进程返回非零，并输出结构化错误到 stderr 与 `output/.../error.json`：

```json
{"code": "E_ATTR", "message": "opacity out of bounds", "layer_id": 1, "interface_id": "IF-L1", "source": "scene.npz:layer_1_vertices", "attribute": "opacity", "value": 1.25}
```

`E_GEOM` 用于退化三角面、非法三角形索引、分界面缺失或凹坑场尺寸不符；`E_ATTR` 用于不透明度/折射率/厚度越界、测厚点与舱室编号冲突等。校验是 fail-closed 的：缺失层属性不会用默认值补位。

## 输出目录

```text
output/<scene>/
  manifest.json
  summary.json
  acceptance.json
  fragments/
    fragments.csv              # 每片段：像素、深度序、层号、深度、不透明度、分界面、三角形号、排序键
    pixel_index.csv            # 全图像素索引及每像素片段数/层清单/深度范围
    stats.json                 # 各层片段计数、深度极值、重复排序键像素数
  composite/
    composite.png / .npy
    nominal_reference_composite.png
    layer_contributions.npz    # 每层实际/名义贡献、厚度、前缀透射率
    over_limit_pixels.csv      # 半透明叠加超限像素及实际层数/层清单
    over_limit_summary.json
  pits/
    visibility.json            # 每凹坑-每层的覆盖/可见标记、最深可见层
    fully_occluded_regions.json
    visibility_masks.npz
  color_audit/
    layer_shifts.json          # 逐层厚度因素、不透明度加权因素的方向/量值
    over_tolerance_pixels.csv  # 超差像素、所属层、所属凹坑、两类偏差分量
    color_deltas.npz
  local_recompose/
    local_composite.png / .npy
    local_fragments.csv
    affected_pixels.csv        # 逐个受影响像素、重剥离层与依赖层
    affected_layers.json
  comparison/
    comparison.json            # 一致性、未受影响像素完全相同校验、首个分歧
    first_fragment_difference.json
    full_after_modification_fragments.csv
    full_after_modification.png / .npy
  diagnostics/
    diagnostic_view.png
    diagnostic_metadata.json
    diagnostic_rank_map.npy
    overlay_limit_mask.npy
    occluded_pit_mask.npy
```

## 数值语义

- 相机从负 z 朝向 `+z`；基底位于 `z=0`，凹坑深度向 `+z` 增加。分界面为三角网格。
- 每个像素的所有透明分界面和终端基底都做射线/三角形求交。片段按 `(深度, 层号, 分界面, 三角形号, 类型)` 排序，深度始终是第一排序键，不使用三角形提交顺序。
- 片段表的 `source` 与 `triangle_index` 可直接反查到 `scene.npz` 中对应分界面数组与三角形编号。
- 合成为前向累计透射率加权：`C += T * alpha * tint`，之后 `T *= (1-alpha)`。终端基底不透明度为 1。
- 凹坑可见性只读取同一片段表：某一层前缀后的累计透射率高于阈值时，凹坑在该层下可见；全叠层累计透射率不超过阈值时，凹坑列为完全遮挡。最深可见层是仍保留可见凹坑像素的最大层编号。
- 色偏分解区分：
  - 厚度因素：`T * alpha * (C_ref(t_measured) - C_ref(t_nominal))`
  - 不透明度加权因素：`T * (alpha_scene - alpha_shell_ref(t_measured)) * C_ref(t_measured)`
  - 渲染色与参考查表的残差单独输出。`alpha_shell_ref` 由解析球壳透射率表独立计算。
- 单层厚度修改只平移该层分界面；局部重合成只重新求交 `repeeled_layers`，其他层片段和终端基底片段逐条复用原片段表。相邻层的厚度依赖单独列在 `dependency_layers` 中，其颜色可由缓存深度重算，但不重新参与剥离。
- 诊断视图把相同片段表的排序号、半透明超限掩码、遮挡凹坑掩码叠加到合成图上，不另做射线查询。

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 解析球壳色参考的单调性、通道差异、CSV 往返一致性
- 两层/四层片段深度排序、分界面和三角形反查
- 两层前缀与四层全叠层下的凹坑可见性及完全遮挡
- `E_GEOM` / `E_ATTR` 的层、分界面、三角形与测厚点/舱室诊断上下文
- 单层厚度和单层折射率修改后的局部/全量逐像素完全一致
- 未受影响像素与修改前合成逐像素完全相同

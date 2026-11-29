# Archviz Preview

确定性建筑预览渲染器：直接光照光栅化 + 辐照度缓存（irradiance cache）+ 三维辐照度探针（probe grid），并提供参考路径追踪图偏差分析、编辑影响域失效、局部重算与全量重算一致性核验。

运行期只依赖 NumPy，不访问网络。图像、缓存、探针、失效清单和一致性报告全部落盘到本地。

## 环境准备

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

也可以直接使用已经安装 NumPy 的 Python 3 环境：

```bash
python -m archviz --help
```

## 快速验收

生成固定种子的室内场景与参考路径追踪图：

```bash
python -m archviz generate --out data/demo --seed 20261130 --resolution 72x96
```

渲染全部视角、写入缓存和探针，并生成偏差热力图与分区域指标：

```bash
python -m archviz render \
  --scene data/demo/scene.json \
  --out artifacts/demo_render
```

只渲染一个视角：

```bash
python -m archviz render \
  --scene data/demo/scene.json \
  --view living_room \
  --out artifacts/living_room
```

单独重算偏差分析：

```bash
python -m archviz analyze \
  --scene data/demo/scene.json \
  --render-dir artifacts/demo_render
```

执行一次材质编辑，同时运行局部重算、全量重算和一致性核验：

```bash
python -m archviz incremental \
  --scene data/demo/scene.json \
  --edit edits/wall_diffuse.json \
  --out artifacts/demo_edit
```

`incremental` 的别名是 `edit`。

## 输出

`render` 产物：

```text
artifacts/demo_render/
  manifest.json                 # 视角 id 到输出目录映射、合成次序
  render_report.json            # 每视角缓存命中率、探针回退像素数、探针统计
  cache.json                    # 缓存条目、空间哈希规模、阈值
  probes.json                   # 规则探针格点、合法性和辐照度
  reference/<view>.npy          # 参考图副本
  views/<view>/
    final.png / final.npy       # 最终近似预览（8-bit PNG + float32 数组）
    final_linear.npy            # 合成后的线性亮度
    direct.png / direct.npy     # 直接光照
    indirect.png / indirect.npy # 间接光
    source.npy                  # 0=背景，1=缓存命中，2=探针回退
  analysis/
    analysis.json               # 总体、家具边缘、墙角、开阔区指标
    <view>/heatmap.png          # 红=偏亮，蓝=偏暗，白=接近
    <view>/signed_luma_error.npy
    <view>/absolute_luma_error.npy
    <view>/region_masks.npz
    <view>/region_metrics.json
```

`incremental` 产物：

```text
artifacts/demo_edit/
  views/                        # 局部更新后的预览
  baseline/                     # 编辑前的全量结果
  full/                         # 编辑后的全量重算结果
  edit_applied.json
  invalidation.json
  consistency.json
  render_report.json
```

## 场景格式

场景目录包含 `scene.json` 和二进制数组。数组支持 `.npy`，也支持带形状的原始浮点文件：

```json
{
  "vertices": {
    "path": "arrays/floor.vertices.f32",
    "shape": [24, 3],
    "dtype": "float32"
  }
}
```

关键字段：

```json
{
  "scene_id": "archviz_seed_20261130",
  "seed": 20261130,
  "resolution": [72, 96],
  "probe_spacing": 0.72,
  "background": [0.008, 0.011, 0.018],
  "environment_radiance": [0.035, 0.045, 0.067],
  "materials": {
    "mat_wall": {
      "diffuse": [0.72, 0.64, 0.52],
      "metallic": 0.0,
      "roughness": 0.86,
      "ior": 1.5
    }
  },
  "meshes": [
    {
      "id": "floor",
      "kind": "floor",
      "material": "mat_floor",
      "vertices": {"path": "arrays/floor.vertices.npy"},
      "indices": {"path": "arrays/floor.indices.npy"},
      "normals": {"path": "arrays/floor.normals.npy"}
    }
  ],
  "lights": [
    {
      "id": "ceiling_softbox",
      "type": "area",
      "position": [0.0, 2.94, 0.0],
      "size": [2.3, 1.7],
      "normal": [0.0, -1.0, 0.0],
      "intensity": 3.6,
      "color_temperature": 5100
    }
  ],
  "cameras": [
    {
      "id": "living_room",
      "position": [0.2, 1.58, -2.45],
      "target": [-0.4, 1.2, 1.6],
      "up": [0.0, 1.0, 0.0],
      "fov_degrees": 61.0,
      "reference": "reference/living_room.npy"
    }
  ],
  "settings": {
    "cache_radius": 0.28,
    "cache_normal_degrees": 22.0,
    "cache_stride": 2,
    "cache_directions": 16,
    "probe_directions": 12,
    "reference_directions": 36,
    "light_samples_preview": 4,
    "light_samples_reference": 9,
    "indirect_max_distance": 5.5
  }
}
```

网格 `kind` 用于误差区域划分：`furniture`、`wall`、`floor`、`ceiling`、`structure`、`glass`。

## 实现要点

直接光：

- 相机主射线批量做 Moller-Trumbore 三角形求交，保留深度、位置、插值法线、网格和材质。
- 面光源按固定分层采样；进行面光源朝向、距离平方衰减、余弦项和遮挡判断。
- 材质按漫反射率、金属度、粗糙度生成基础漫反射及高光响应。

辐照度缓存：

- 每个视角按固定像素步长在可见表面布置着色点。
- 以固定数量分层余弦半球方向加逐点确定性抖动方向采样；一次间接反弹后写入辐照度。
- 条目包含位置、法线、RGB 辐照度、所属网格与材质。
- 空间哈希按位置格键分桶；查询只接受距离和法线夹角都在阈值内的条目，并统计命中/未命中。

辐照度探针：

- 在场景包围空间按固定格距布置探针，方向集固定且与随机状态无关。
- 逐探针做间接射线遮挡判定，写入 RGB 辐照度。
- 表面点使用包围它的 8 个探针做三线性插值，权重显式归一化到 1。
- 用闭合网格射线奇偶测试识别墙内探针；插值遇到非法探针时搜索最近合法邻域，使用距离反比权重并再次归一化。

合成次序固定为：

```text
final_linear = direct_linear
             + (local_diffuse / pi)
               * (cache_irradiance if hit else eight_probe_interpolation)
```

缓存未命中时 100% 回退到探针，不会留空。

## 偏差区域

区域分类只读取场景几何、G-buffer 和像素/世界距离，不读取参考图标签：

- `furniture_edge`：家具像素或距家具几何 2 像素内，且存在深度、法线或网格突变。
- `wall_corner`：剩余结构中距 2 像素内存在墙/地/顶法线或表面突变。
- `open_area`：其余区域。

亮度误差使用 Rec.709 亮度，输出 MAE、超差像素比例（阈值 `1/255`）和最大绝对误差；热力图为带符号亮度差。

## 编辑格式

材质编辑：

```json
{
  "type": "material_diffuse",
  "material_id": "mat_wall",
  "diffuse": [0.88, 0.79, 0.62]
}
```

灯光编辑：

```json
{
  "type": "light",
  "light_id": "ceiling_softbox",
  "position": [0.45, 2.92, 0.2],
  "intensity": 4.1
}
```

增量流程会：

1. 根据编辑目标、几何包围盒、间接光最大传播距离和视角 G-buffer 推导候选缓存条目、候选探针与候选视角。
2. 只重算候选条目/探针，并保留其余条目的原对象与原数值。
3. 重新渲染受影响视角；未受影响视角直接复用基线结果。
4. 再执行一次编辑后的全量重算，逐像素对比局部结果。
5. `invalidated_entry_ids` 与重算前后实际变化集合一致；`missing_views`/`extra_views` 必须为空。

## 错误码与原子性

非法输入以退出码 `2` 拒绝，stderr 输出 `{ok:false,error:{code,field,message,value}}`。

| 错误码 | 字段示例 |
| --- | --- |
| `E_MATERIAL_DIFFUSE_RANGE` | `$.materials.mat_wall.diffuse` |
| `E_LIGHT_INTENSITY_NEGATIVE` | `$.lights[0].intensity` |
| `E_PROBE_SPACING_INVALID` | `$.probe_spacing` |
| `E_CAMERA_SEQUENCE_EMPTY` | `$.cameras` |
| `E_EDIT_MATERIAL_NOT_FOUND` | `$.edit.material_id` |

所有输出目录先写入同级的临时目录，全部成功后才原子替换目标目录。校验失败不会创建半成品目录，也不会改动已有输出或残留失效标记。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖：逐视角落盘与统计、缓存距离/法线阈值、探针权重归一与非法探针降级、几何区域互斥完备、热力图/区域指标、材质编辑局部与全量逐像素一致、失效集合一致、非法场景错误码和失败时输出目录原子性。

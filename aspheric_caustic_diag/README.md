# 非球面反射镜焦散诊断程序

这是一个仅依赖 Python 3 和 NumPy 的本地、确定性、可重复运行程序，用于把非球面镜面反射预览中的真实像差亮点与反射方向采样不足造成的蒙特卡洛噪声分开，并在单灯位置/强度变化后做局部重算和全量逐像素核对。

程序不访问网络、不依赖真实测量数据。固定整数种子决定镜面网格、顶点法线、构造像差、面光源参数、相机视角、蒙特卡洛样本和构造噪声区。

## 快速运行

环境要求：Linux / WSL Ubuntu，Python 3.10+，NumPy 1.24+。

```bash
python3 -m pip install numpy
cd aspheric_caustic_diag
python3 -m aspheric_caustic verify --output ./output/acceptance --seed 20261206
```

`verify` 会自动执行生成、诊断、单灯移动、局部重算和全量核对，写出 `verification.json`。通过时退出码为 0，最后一行为 `passed` 状态和六项验收检查。

常用分步命令：

```bash
# 1) 生成确定性场景、网格/法线、面光源、相机、解析参考和构造缺陷
python3 -m aspheric_caustic generate \
  --output ./output/demo --seed 20261206 --width 64 --height 64 \
  --mesh-grid-n 49 --defects 3

# 2) 对一个视角做初始采样、方差判定、重要性重采样、归因、图像和快照
python3 -m aspheric_caustic diagnose \
  --scene ./output/demo/scene.npz --view 0 --output ./output/demo

# 3) 把 5 号灯移动 5 cm、强度增加 0.08，局部重算并与全量结果核对
python3 -m aspheric_caustic move-light \
  --scene ./output/demo/scene.npz --output ./output/demo \
  --light-index 5 --delta 0.05 0.0 0.0 --intensity-delta 0.08
```

也可以不显式给 `--snapshot`，程序会读取输出目录中的最新快照。若需严格指定上一轮基准，传入：

```bash
--snapshot ./output/demo/snapshots/view_00/<scene_hash前16位>/snapshot.npz
```

## 光学与采样模型

1. **确定性镜面**
   - 镜面高度场为凹非球面 `z = -0.16(x²+y²) + 0.015(x⁴+y⁴)`，在 `[-1, 1]²` 上生成规则三角网格。
   - 每个网格单元沿对角线拆成两个三角形；逐顶点法线由高度场斜率得到。
   - 构造缺陷直接叠加到局部顶点法线，形成已知的真实像差区域。

2. **逐像素镜面求交和法线插值**
   - 相机视锥按像素发出光线，与高度场做阻尼 Newton 迭代求交。
   - 命中点所在的网格单元用与非结构化三角网格一致的“上/下三角形”重心坐标插值顶点法线。
   - 输出逐像素法线差分幅度，并由它决定反射方向高斯分布的宽度。

3. **面光源投影**
   - 每盏面光源有中心、朝向、两条矩形轴、边长和强度。
   - 对每个像素，将面光源矩形投影到该像素镜面反射方向附近的局部切平面，得到角坐标中心 `(cx, cy)` 与半宽 `(hx, hy)`。
   - 小角度投影可以使用投影矩形的外接包围盒；这对合成验收场景足够稳定，并让解析参考和蒙特卡洛命中采用完全相同的几何定义。

4. **解析反射辐照度参考**
   - 每个像素的初始反射方向由相机光线和插值法线计算。
   - 反射方向不确定性建模为局部二维高斯，宽度来自该像素的法线差分幅度。
   - 单灯命中概率是高斯落在投影矩形内的概率，可解析写为两个一维正态 CDF 之差：

     `P_l = I_l * [Φ((cx+hx)/σ)-Φ((cx-hx)/σ)] * [Φ((cy+hy)/σ)-Φ((cy-hy)/σ)]`

   - 所有灯贡献求和即逐像素解析参考。`normal_cdf` 使用最大误差约 `1.5e-7` 的 Abramowitz-Stegun 近似，因此不需要 SciPy。

5. **初始蒙特卡洛**
   - 每个像素使用独立的 `SeedSequence([scene_seed, view_index, phase, pixel_id])`，样本序列与光源参数无关，保证全量与局部重算可以复现。
   - 初始样本从局部二维高斯反射方向分布抽取，并逐个投影到各灯投影矩形，命中后累加强度。
   - 对每个像素计算初始均值、样本方差、标准误和实际初始样本计数。构造噪声区只给 24 个初始样本，普通区域给 128 个。
   - 方差超过阈值或标准误超过阈值的像素标记为 `high_variance` / `sampling_insufficient`。

6. **重要性引导重采样**
   - 对采样不足像素，以初始命中样本的方向聚集中心构造一个窄高斯提议分布，再与原始高斯组成混合提议：

     `q = α f_base + (1-α) f_hit-cluster`

   - 每个新样本按 `f_base/q` 加权。旧样本权重为 1，新样本按重要性权重合并，得到新的均值、加权残差方差和标准误。
   - 因为混合分布保留 `α f_base` 分量，权重上限为 `1/α`，避免极端权重导致的数值不稳定。
   - 重采样后与解析参考逐像素比较，`error = |estimate - reference|`，按固定容差输出 `converged_mask` 和完整未收敛像素列表。

7. **像差/噪声归因**
   - 生成器保存“有缺陷解析参考减去无缺陷解析参考”的正亮度差分 `aberration_brightness`。它只突出局部法线缺陷造成的真实亮度异常。
   - 归因规则：
     - 解析参考亮度差分达到阈值的连通区域：`true_aberration`；
     - 初始方差/标准误超阈值、无像差亮度差分信号的区域：`sampling_noise`；
     - 重采样后仍超差的区域再与像差亮度差分求交，决定为像差或残留采样噪声。
   - 每个区域输出像素外接框、峰值像素、镜面峰值坐标、峰值参考辐照度、误差、方差、样本数范围、收敛比例和中文归因说明。

8. **单灯调整后的局部重算**
   - 先加载上一轮基准快照，并校验几何哈希、视角、分辨率、数组摘要。
   - 局部失效不只检查初始样本：还会用相同像素种子重建该像素的重要性重采样方向，检查旧灯和新灯在这些采样方向上的命中/权重变化。
   - 只有 `max |new_sample_contribution - old_sample_contribution| > 0` 的像素进入 `affected_mask`。
   - 仅对受影响像素重新运行完整初始采样 + 重要性重采样；其余像素从旧快照直接合并。
   - 最后对同一新场景做全量重算，比较每个可见像素的辐照度和采样计数，报告一致性、首个差异像素坐标和最大误差。正常验收结果为逐像素完全一致。

## 输出结构

以 `--output ./output/demo` 为例：

```text
output/demo/
  scene.npz                       # 网格、法线、光源、相机、逐视角解析参考、缺陷/噪声真值
  scene.json                      # 可读元数据、哈希、缺陷参数、统计摘要
  scene_moved.npz                 # 单灯调整后的完整新场景（move-light 产出）
  artifacts/
    view_00_axial_initial_reflection_directions.npz
                                  # 初始逐像素反射方向集合、计数、σ
  diagnostics/
    view_00_axial_irradiance.png
    view_00_axial_reference_irradiance.png
    view_00_axial_sample_count_heatmap.png
    view_00_axial_variance_heatmap.png
    view_00_axial_diagnostic_overlay.png
    view_00_axial_incremental_diagnostic_overlay.png
  reports/
    view_00_axial_report.json
    view_00_axial_incremental_report.json
  snapshots/
    index.json
    view_00/<scene_hash前16位>/snapshot.npz
    view_00/<scene_hash前16位>/snapshot.json
  verification.json
```

诊断图不依赖 Matplotlib/Pillow，PNG 由标准库 `zlib` + `struct` 写出。

- 辐照度图与解析参考使用同一色标。
- 采样计数热力图使用 `log(1+N)`。
- 方差热力图显示初始样本标准差。
- 诊断叠加图：青色轮廓为采样不足，品红轮廓/叉号为高方差像素及峰值，绿色为真实像差区域，红框为采样噪声区域，白叉为该区域峰值。

`reports/*.json` 使用统一结构，核心字段包括：

- `normal_field`：逐像素法线差分统计；
- `sampling`：高方差/采样不足/重采样像素数、样本计数集合、重要性权重摘要；
- `convergence`：容差、收敛比例、平均/RMS/最大误差、未收敛像素清单；
- `attribution`：分类规则、所有区域、真实像差区域、噪声区域、区域摘要；
- `unified_pixel_data.pixels`：逐像素辐照度、初始辐照度、解析参考、误差、方差、标准误、采样计数、采样不足/高方差/重采样标记、法线差分；
- `incremental_update`：受影响像素集合、外接框、失效规则、局部与全量逐像素对比。

快照 NPZ 保存辐照度、方差、标准误、样本数、采样不足/高方差/重采样掩码、误差、收敛掩码、有效样本数、法线差分和真值掩码；`snapshot.json` 保存场景/几何/光源哈希、视角、光源参数、采样参数和数组 SHA-256。

## 明确业务错误码

错误以 JSON 输出到标准输出/标准错误，进程退出码为 2：

- `E_INPUT_MISSING`：场景、快照或 JSON 文件缺失；
- `E_SCHEMA_INCOMPATIBLE`：schema 版本、数组键或形状不兼容；
- `E_SCENE_HASH_MISMATCH`：场景/快照几何哈希不匹配；
- `E_VIEW_NOT_FOUND`：请求视角不存在，或快照视角不匹配；
- `E_LIGHT_NOT_FOUND`：灯索引/灯 ID 不存在；
- `E_SNAPSHOT_CORRUPT`：快照不可读、缺数组或 SHA-256 摘要不一致；
- `E_INVALID_ARGUMENT`：单灯移动命令缺少必要参数或无法唯一确定变化灯。

## 回归测试

```bash
cd aspheric_caustic_diag
python3 -m unittest discover -s tests -v
```

测试覆盖：固定种子可重复性、解析参考收敛、构造像差与低采样噪声区归因、单灯局部重算与全量逐像素一致、缺失/不兼容快照错误码。

## 验收结果示例

默认 `verify` 场景（64×64、49×49 网格、20 盏面光源）通常得到：

- 可见像素约 2300；
- 重采样后解析参考平均绝对误差约 `0.002`，收敛比例超过 `99%`；
- 3 个构造像差区被标为 `true_aberration`，低采样构造区被标为 `sampling_noise`；
- 单灯移动后受影响像素约 20% 左右，局部重算与全量重算像素不一致数为 `0`，首个差异像素为空。

本程序是合成验收/算法验证工具，不是面形测量仪。其面光源使用小角度投影矩形模型，适合验证采样、方差、重要性和增量失效逻辑；接入真实扫描数据时需要替换场景生成器并保持现有数据契约。

# 茶叶加工 CSM 阴影演示工程

一个仅依赖 **Python 3.10+ 与 NumPy** 的确定性级联阴影（Cascade Shadow Maps, CSM）教学演示工程。它从固定种子生成揉捻机、烘焙箱、茶叶团和“揉捻机 ↔ 烘焙箱”往返相机轨迹，完成深度分割、分辨率预算分配、光源空间深度图光栅化、PCF 软化、过渡带混合、接缝诊断、局部重投一致性校验和快照回滚。

## 环境准备

当前环境已验证 Python 3.14 与 NumPy 2.5.5。可直接使用当前解释器：

```bash
python3 -m pip install -r requirements.txt
```

也可以运行环境脚本；若系统缺少 `python3-venv`/`ensurepip`，脚本会自动回退到当前 Python：

```bash
bash scripts/setup_env.sh
```

所有命令均在仓库根目录执行。若未安装包，可设置 `PYTHONPATH=.`：

```bash
export PYTHONPATH=.
python3 -m cascade_shadow_demo --help
```

也可以使用根目录入口：

```bash
python3 main.py --help
```

## 快速运行

生成确定性场景输入：

```bash
python3 -m cascade_shadow_demo generate-scene \
  --seed 20261203 \
  --out outputs/scene_input
```

运行默认四级联配置：

```bash
python3 -m cascade_shadow_demo run \
  --config configs/default.json \
  --scene-input outputs/scene_input
```

默认配置使用 640×480 渲染、4 个活动级联、共享阴影纹素预算 4,194,304、64 点世界空间 PCF。默认参数下三对相邻级联的 95 分位亮度阶跃均不超过 `0.06`，条纹 RMS 不超过 `0.03`，命令以退出码 0 结束。

快速低分辨率冒烟配置：

```bash
python3 -m cascade_shadow_demo run --config configs/fast.json --output outputs/fast
```

## 参数调整与局部重投

`configs/incremental.json` 使用每级独立预算，便于单独修改某一级：

```bash
# 第一轮
python3 -m cascade_shadow_demo run \
  --config configs/incremental.json \
  --output outputs/iteration_1

# 修改 C1 像素预算和过渡宽度；update 自动从基线目录加载深度图缓存
python3 -m cascade_shadow_demo update \
  --config configs/incremental.json \
  --base outputs/iteration_1 \
  --output outputs/iteration_2 \
  --set 'cascades.level_budget_pixels[1]=262144' \
  --set 'cascades.transition_width=0.55'
```

也可以对普通 `run` 使用 `--reuse-cache-from outputs/iteration_1`。缓存键包含种子、生成器版本、全部网格指纹、帧参数、级联深度范围、光源矩阵/正交边界、分辨率和光栅器版本；过渡宽度与 PCF 采样参数不进入深度图键，因此只改变混合或滤波时不会重投深度图。

内置一致性验收会比较“局部重投 + 重建整帧”与“从分割开始全量重算”：

```bash
python3 -m cascade_shadow_demo verify-incremental \
  --seed 20261203 \
  --workdir outputs/verification
```

当前确定性结果为：修改 C1 预算后仅 `[1]` 重投，`[0,2,3]` 复用；仅修改过渡宽度时无深度图重投；`final_shadow`、权重和 RGB 的最大逐像素差为 `0`。

## 快照与回滚

`run` 默认按配置中的 `snapshot_store` 保存版本。配置指纹变化才产生新版本；完全相同的配置重复保存只返回已有版本。

```bash
python3 -m cascade_shadow_demo snapshot list --store snapshots
python3 -m cascade_shadow_demo snapshot rollback \
  --store snapshots \
  --version v0001 \
  --out outputs/rollback_v0001

python3 -m cascade_shadow_demo verify-snapshots \
  --seed 20261203 \
  --workdir outputs/snapshot_check
```

回滚目录包含该版本的 `split_table.csv`、`allocation_table.csv`、`seam_metrics.json`、`diagnostic.txt`、阴影图和整帧结果。

## 自动化测试

```bash
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

测试覆盖：

- 固定种子场景与相机轨迹的逐数组确定性；
- 近景密集茶叶样本（168 片）与远景稀疏烘焙茶叶样本（72 片）；
- 分割平面单调、各级近远深度与 CSV 一致、过渡带不越界；
- 分辨率不低于配置下限、预算不超限、近密样本所在级联分辨率不低于远疏样本；
- 文本栅格坐标与接缝指标一一对应；
- 局部重投与全量重算逐像素一致；
- 快照去重、版本递增和回滚产物完整。

一键演示：

```bash
bash scripts/run_demo.sh
```

## 输出目录

每次运行主要产出：

| 路径 | 内容 |
| --- | --- |
| `config.resolved.json` | 解析并补齐默认值后的完整配置 |
| `scene_input/` | 确定性场景 NPZ 网格、清单、设备包围盒、茶叶分布和 32 帧相机参数 |
| `split_table.csv` | 每级近/远深度、跨度、样本数、中位深度和活动状态 |
| `transition_bands.csv` | 相邻级联重叠区间、请求/有效过渡宽度和混合边界 |
| `trajectory_split.csv` | 全部 32 个轨迹帧的分割平面与深度区间 |
| `allocation_table.csv` | 每级分辨率、预算用量、屏幕覆盖、深度梯度、纹素世界尺寸、像素误差估计和密度因子 |
| `shadow_maps/cascade_i_depth.png` / `.npy` | 第 i 级光源空间深度阴影图（可视化 + 原始 float32） |
| `shadow_maps/cascade_i_pcf.png` / `.npy` | 第 i 级在相机画面中的 PCF 光照因子 |
| `camera_base.png` | 无阴影的基础光照渲染 |
| `frame_shadow.png` | CSM 混合并叠加阴影后的整帧结果 |
| `shadow_factor.png` | 最终阴影因子灰度图 |
| `diagnostic_overlay.png` | 级联覆盖、过渡带和超阈值像素的彩色叠加 |
| `diagnostic.txt` | 表格、指标和 88×28 文本诊断栅格 |
| `diagnostic_grid.txt` | 覆盖栅格与接缝栅格 |
| `seam_metrics.json` / `.csv` | 每对级联的阶跃、均值、P95、条纹 RMS、热点像素和容差状态 |
| `seam_violations.json` | 超过容差的级联对清单与实测值 |
| `cache_manifest.json` | 缓存键、级联、分辨率和深度图路径 |
| `pipeline_report.json` | 汇总报告、文件索引、缓存事件和快照版本 |

## 算法口径

1. **确定性场景**：`cascade_shadow_demo/scene.py` 使用 `np.random.default_rng(seed)` 生成揉捻机底座、筒体、压盖、框架、手轮、按钮，烘焙箱面板、三层托盘、稀疏茶叶、烟囱、开门，以及地面和背景墙；相机轨迹在两个近景机位之间用 smoothstep 往返并加入轻微推拉弧线。
2. **深度分割**：先软件光栅化相机缓冲，再组合屏幕深度样本与茶叶中心深度样本。密度自适应边界在加权深度分位与对数 CSM 间距之间混合，并吸附到直方图低密度谷；随后执行最小间距和单调性约束。过渡带围绕内部边界按深度构造。
3. **预算分配**：统计每级实际屏幕覆盖像素、同级相邻像素深度差分 RMS 和茶叶样本密度。误差系数为
   `C_i = coverage_i × light_span_i / screen_pixel_world_i × depth_factor_i × detail_factor_i`，
   候选分辨率的估计误差为 `E_i(R)=C_i/R`。共享预算按“每增加一个阴影纹素的边际误差下降”贪心分配，同时强制 `R_i >= min_resolution` 和可选单级预算上限；未用余额写入 `remaining/recycled_budget_pixels`。
4. **光源阴影图**：每级取相机视锥深度切片的 8 个角点，变换到主方向光基底，拟合正方形正交范围；NumPy 光栅化器使用重心坐标、透视正确深度插值、近平面裁剪和 Z-buffer 生成深度图。
5. **PCF 与混合**：PCF 使用黄金角圆盘确定性采样，世界空间核半径按每级纹素尺寸换算并限制上限；相机像素重建世界坐标后逐级比较光源深度。过渡带内使用权重 `w_near=1-t`、`w_far=t` 的线性深度比例混合。
6. **接缝量化**：在每个重叠带计算相邻级联 PCF 因子的逐像素差，报告 P95 亮度阶跃、均值/最大值、高频失配条纹 RMS 和热点数；文本栅格仅从这些数组聚合，`X` 只出现在对应局部统计超过阈值的网格单元。

## 目录结构

```text
cascade_shadow_demo/
  config.py        # JSON 配置、点路径覆盖
  io_utils.py      # JSON/CSV/PNG/NPZ 与哈希
  math3d.py        # 相机/光源基底、投影、视锥角点
  scene.py         # 固定种子设备/茶叶/轨迹构造与场景存取
  cascade.py       # 深度分布、分割平面、过渡带、权重
  allocation.py    # 屏幕统计与误差最小预算分配
  light.py         # 级联光源正交拟合
  raster.py        # NumPy 三角形光栅化与近裁剪
  shadow.py        # PCF、整帧着色、接缝指标
  diagnostics.py   # 文本栅格与诊断叠加
  cache.py         # 内容寻址级联缓存
  snapshot.py      # 版本快照、去重、回滚
  verification.py  # 增量一致性与快照验收
  pipeline.py      # 端到端编排
  cli.py           # 命令行入口
configs/           # default、fast、incremental 配置
tests/             # unittest 验收测试
scripts/           # 环境与一键演示脚本
```

本工程不依赖真实资产或网络模型；固定种子场景是唯一输入来源。所有图像均由代码生成，PNG 写入器只使用标准库 `zlib/struct`。

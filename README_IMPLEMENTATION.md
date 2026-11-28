# 航天机动演示序列确定性多帧融合内核

仅依赖 **NumPy + Python 标准库**的可重复运行融合内核。全部样本由固定
种子生成器内生成为确定性整数像素 RGB 图像与解析真值，不使用任何外部
影像或真实相机数据，也不访问外部服务。

## 运行

```bash
python3 run_demo.py     # 端到端演示，覆盖业务要求 1-8
python3 selfcheck.py    # 95 项验收断言，退出码 0/1 表示通过/失败
```

两次运行逐字节确定（同种子、同参数、同计算顺序，float64 累加）。

## 模块结构

| 模块 | 职责 |
| --- | --- |
| `spacefusion/config.py` | 生成/融合/核验全部参数、区域与曝光标签、阈值 |
| `spacefusion/geometry.py` | 位姿变换、多边形栅格化、高斯/运动模糊核、Sobel、积分图局部均值、位姿配准重采样 |
| `spacefusion/generator.py` | 固定种子生成星空/航天器/光晕潜在场景，逐帧曝光→离焦→运动模糊→噪声→整数化，落盘解析真值 |
| `spacefusion/regions.py` | 前景/背景/光晕/边缘分区加载与统计、区域划分依据 |
| `spacefusion/metrics.py` | Tenengrad 逐像素清晰度、亮度直方图、逐像素与逐区域欠/过曝判定、光晕标记图 |
| `spacefusion/weights.py` | 清晰度^幂 × 曝光适宜性分区衰减、窗口逐像素归一化、融合贡献摘要 |
| `spacefusion/weight_audit.py` | 独立编码的权重推导（不 import weights），配准后重新归一化并逐像素核对 |
| `spacefusion/fusion.py` | 位姿配准、曝光补偿、归一化加权融合、有效像素与回退处理 |
| `spacefusion/verification.py` | 与清晰参考帧/光晕真值/轮廓掩码比对的对比度、边缘锐度、光晕面积核验 |
| `spacefusion/store.py` | 帧级缓存、参数/数据集指纹、检查点、PPM 输出 |
| `spacefusion/pipeline.py` | 全量、参数变更增量重算、中断续算编排与一致性比对 |
| `spacefusion/trend.py` | 逐帧趋势摘要与最差帧定位 |

## 业务要求对应

1. **清晰度与分区**：`metrics.tenengrad_sharpness` 输出逐像素清晰度图；
   `regions.region_masks` 输出前景/背景/光晕/边缘掩码；划分依据为解析
   多边形栅格化（边缘 > 前景 > 光晕 > 背景），写入每帧 `meta.json` 与
   `stage1_report.json` 的 `region_basis`。
2. **曝光判定与衰减**：`metrics.brightness_histograms` 给光晕亮度直方图，
   `pixel_exposure_flags`/`region_exposure_states` 逐像素逐区域判欠/过曝；
   `weights.exposure_suitability_map` 按区域衰减清晰度权重，输出
   `halo_markers.npy` 与 `weights_raw.npy`。
3. **加权融合**：`fusion.fuse_window` 先按已知位姿把窗口内各帧配准到输出
   坐标系，曝光补偿后逐像素归一化加权；每帧落盘融合结果与贡献摘要
   （各输入帧权重占比、有效参与像素数）。
4. **画质核验**：`verification.verify_frame` 计算背景/前景局部对比度、
   边缘锐度比、光晕 MAE 与过/欠曝面积、融合-参考 MAE，超阈值给出触发
   原因；汇总为不达标帧清单。
5. **参数变更增量重算**：`pipeline.affected_frames` 计算受影响帧及其融合
   窗口；未受影响帧缓存直接复用，受影响帧失效后重算；与独立全量重算
   目录逐帧逐像素比对，输出首个分歧帧与分歧像素数（演示为 0）。
6. **独立权重核对**：`weight_audit` 用独立实现的亮度/Sobel/盒均值/曝光
   惩罚公式推导期望权重，配准归一化后逐像素核对；超容差像素给出区域、
   两种权重来源与数值，写入 `reports/weight_audit_*.json`。
7. **中断续算**：每完成一帧阶段一/融合即写检查点；`stop_after_stage1`
   模拟中断，续算从检查点记录的下一帧开始，与不中断全量逐像素一致，
   并输出续算起点帧与已完成帧统计。
8. **趋势摘要**：`trend.build_trend` 汇总背景清晰度、边缘锐度比、光晕
   MAE/面积随帧序变化，给出各维度最差帧索引与不达标片段。

## 持久化布局

```
runs/<场景>/
  frames/frame_XXXX/         确定性输入帧、解析真值、模糊核、直方图、位姿元数据
  derived/cache_<指纹>/frame_XXXX/
    stage1_arrays.npz        清晰度图/分区/曝光标记/光晕标记/适宜性/原始权重
    stage1_report.json       分区依据、区域清晰度、直方图、区域曝光状态
    fusion_arrays.npz        融合帧与归一化权重
    fusion_report.json       贡献摘要、核验结果、权重核对摘要
  fused/cache_<指纹>/         融合帧 .npy + .ppm + 贡献摘要
  reports/                    画质核验报告、独立权重核对明细
  checkpoints/                中断检查点
```

## 一致性保证

- 增量重算与全量重算使用同一融合函数与 float64 累加，仅数据来源（缓存
  复用 vs 新算）不同，因此配准窗口内结果逐像素相等。
- 中断续算只跳过已落盘帧，未完成帧走与全量完全相同的计算路径。
- 独立权重推导与主管线数学定义一致但代码独立，容差 `weight_tol=1e-6`；
  演示与自检中超容差像素均为 0。

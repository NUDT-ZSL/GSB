# 地热隔行修复程序 · 验收核验报告

**总体结论：通过 ✅** （通过 23 项 / 失败 0 项）

## 验收对照
- 场序真值：wall_static=odd_first；flush_fast=odd_first；scale_scratch=even_first
- 局部 vs 全量：consistent=True，首个分歧帧=None，归因=None

## 检查项明细
| 编号 | 检查项 | 结果 | 明细 |
| --- | --- | --- | --- |
| C01 | Python 3.10 运行环境与 NumPy | ✅ | python=3.10.22 numpy=2.2.6 |
| C04-wall_static | [wall_static] 逐帧场序判定符合真值 | ✅ | 真值=odd_first，不一致帧=[]，能量列齐备=True |
| C05-wall_static | [wall_static] 重建帧形状/取值范围/与真值参照逐像素一致 | ✅ | recon.shape=(24, 96, 128) dtype=uint8 range=[35,180] ref_exact=True |
| C08-wall_static | [wall_static] 自适应方式选择与运动量阈值规则一致 | ✅ | 阈值=2.5；不一致=[] |
| C09-wall_static | [wall_static] 质量指标/超阈值标记/行区坐标有效 | ✅ | 超阈值帧=[]；行区坐标均在 [0,96) 内=True |
| C04-flush_fast | [flush_fast] 逐帧场序判定符合真值 | ✅ | 真值=odd_first，不一致帧=[]，能量列齐备=True |
| C05-flush_fast | [flush_fast] 重建帧形状/取值范围/与真值参照逐像素一致 | ✅ | recon.shape=(24, 96, 128) dtype=uint8 range=[34,255] ref_exact=True |
| C08-flush_fast | [flush_fast] 自适应方式选择与运动量阈值规则一致 | ✅ | 阈值=2.5；不一致=[] |
| C09-flush_fast | [flush_fast] 质量指标/超阈值标记/行区坐标有效 | ✅ | 超阈值帧=[]；行区坐标均在 [0,96) 内=True |
| C04-scale_scratch | [scale_scratch] 逐帧场序判定符合真值 | ✅ | 真值=even_first，不一致帧=[]，能量列齐备=True |
| C05-scale_scratch | [scale_scratch] 重建帧形状/取值范围/与真值参照逐像素一致 | ✅ | recon.shape=(24, 96, 128) dtype=uint8 range=[33,206] ref_exact=True |
| C05b-scale_scratch-scale_scratch#inj | [scale_scratch] 注入段按错误标记组装的基线不同于真值参照 | ✅ | 与参照不同帧 16/16 |
| C08-scale_scratch | [scale_scratch] 自适应方式选择与运动量阈值规则一致 | ✅ | 阈值=2.5；不一致=[] |
| C09-scale_scratch | [scale_scratch] 质量指标/超阈值标记/行区坐标有效 | ✅ | 超阈值帧=[6, 8, 10, 12, 14, 16, 18, 20, 22]；行区坐标均在 [0,96) 内=True |
| C08b | 静止井壁样本=场合并，快速冲刷样本=运动补偿空域插值 | ✅ | wall_static方式=['field_merge']；flush_fast方式=['mc_spatial'] |
| C09b | 输出超阈值帧清单并标注锯齿行区 | ✅ | 清单=outputs/reports/over_threshold_frames.csv，条目数=9，全档案超阈值帧计数=9 |
| C09c | 诊断行区坐标与重建帧实际像素/横纹轨迹对应 | ✅ | 核对注入段 frame6-21 共 16 个轨迹点，证据见 scratch_tracking.json |
| C10 | 快照保留上一轮结论；修订仅污染受影响区间，未受影响帧逐元素相同 | ✅ | 不一致项=[]；增量日志=MARKER-REV-001 |
| C11 | 修订后局部重算与全量重算逐帧一致 | ✅ | total=72 divergent=0 first=None cause=None |
| C12 | 分歧归因规则自检覆盖场序变化与阈值边界两类 | ✅ | field_order_change:field_order_change/expect=field_order_change; threshold_boundary:threshold_boundary/expect=threshold_boundary; consistent:none/expect=none |
| C13 | 合并诊断视图导出且行区坐标与重建帧像素对应 | ✅ | CSV行数=72/72，HTML=True，总览图=True |
| C14 | 场序标记修订已落盘（原始错误标记保留可追溯） | ✅ | round1 inj=odd_first -> round2 inj=even_first |
| C03 | 同一输入两次运行残差能量等数组逐元素一致 | ✅ | 全部数组 max_abs_diff=0 |

## 产物索引
- 重建帧：`outputs/round2_local/<clip>/reconstructed.npy`（与真值参照逐像素一致）
- 去交错帧：`outputs/round2_local/<clip>/deinterlaced.npy`
- 场序能量与结论：`outputs/round2_local/<clip>/field_order_table.csv`
- 方式选择表：`outputs/round2_local/<clip>/method_selection_table.csv`
- 质量核验表：`outputs/round2_local/<clip>/quality_table.csv`
- 合并诊断视图：`outputs/reports/diagnostic_view.html` / `diagnostic_view.csv`
- 对照报告：`outputs/compare/comparison_report.md`
- 快照：`outputs/snapshots/round1/` 与 `outputs/snapshots/round2_local/`

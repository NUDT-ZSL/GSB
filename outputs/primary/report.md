# 样本 primary 处理报告

**总体判定：✅ 全部通过**

## 1. 主峰诊断（DFT 幅值谱）

- 主峰坐标(fftshift y,x)：`[285, 234]`；对称峰坐标：`[227, 278]`
- 检出周期：`14.0657` px；方向角：`37.1849°`
- 主峰折算幅值：`26.04` gray；谱幅值：`3413739`
- 角度约定：512px 图像，α 为条纹线相对 x 轴顺时针夹角 [0,180)

## 2. 陷波掩码

- 带宽：3.0 bins；谐波阶数：[1, 2]
- 掩码零频对称误差：0.00e+00；陷波 bin 数：116

## 3. 去条纹残留

- order=1：前 26.0157 → 后 0.0517 gray（阈值 1.3008，抑制 54.03 dB）→ `suppressed`
- order=2：前 9.0311 → 后 0.0352 gray（阈值 1.0，抑制 48.18 dB）→ `suppressed`

## 4. 修补与接缝

- 块匹配：471 块，写入 5527 px，耗时 3.1s
- 掩码外逐点不变：`True`（最大差 0，改动像素 0）
- 跨缝跳变：均值 5.723 / p95 13.35 / 最大 19 gray；参考自然接缝均值 5.521，比值 1.037
- Sobel 梯度差均值：15.781

## 5. 与无条纹参考比对

- 去条纹 MSE（排除疵点膨胀区）：`0.296`，RMSE `0.5441`，MAE `0.2887`，PSNR `53.42 dB`
- 像素容差 8.0 gray：超差像素 0 个；最大误差 3
- ✅ 修复区统计 `mean`：修补 128.1556 vs 参考 128.5654（|diff| <= 2.0，差 0.4098）
- ✅ 修复区统计 `std`：修补 6.8215 vs 参考 6.8328（rel_diff <= 15%，差 0.0113）
- ✅ 修复区统计 `median`：修补 128.0 vs 参考 129.0（|diff| <= 2.0，差 1.0）
- ✅ 修复区统计 `skewness`：修补 -0.0419 vs 参考 -0.0031（|diff| <= 0.6，差 0.0388）
- ✅ 修复区统计 `gradient_mean`：修补 5.4949 vs 参考 5.5099（rel_diff <= 25%，差 0.015）
- ✅ 修复区统计 `gradient_std`：修补 4.0069 vs 参考 4.0404（rel_diff <= 25%，差 0.0335）
- ✅ 修复区统计 `laplacian_energy`：修补 395.2225 vs 参考 398.8017（rel_diff <= 25%，差 3.5792）

## 6. 检查项

- ✅ **residual_suppression**：各谐波频点残留均低于阈值
- ✅ **outside_mask_preserved**：掩码外改动像素数=0
- ✅ **seam_continuity**：修补侧跨缝平均跳变 5.723 <= 9.0 gray; 跨缝跳变 p95=13.35 <= 24.0 gray; 修补/参考自然接缝跳变均值比 1.037 <= 1.7（参考均值 5.521）
- ✅ **destripe_mse_vs_reference**：MSE=0.296 <= 2.0
- ✅ **destripe_pixel_tolerance**：误差>8.0gray 的像素数=0
- ✅ **repair_texture_stats**：修复区 7 项纹理统计量逐项与参考同区域比较

## 7. 产物文件

- `destripe_error_map.png`
- `destripe_report.json`
- `destriped.png`
- `diagnostic_dashboard.png`
- `diagnostic_overlay.png`
- `inpaint_report.json`
- `mask_report.json`
- `mask_spectrum_compare.png`
- `metrics_report.json`
- `notch_mask.png`
- `peak_ranking.csv`
- `pipeline_report.json`
- `repair_difference.png`
- `repaired.png`
- `report.md`
- `spectrum.png`
- `spectrum_data.json`

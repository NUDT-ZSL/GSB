# 浮游生物分类模型压缩部署对比报告

- 生成时间：2026-12-07T20:34:03.807+00:00
- 流水线：`plankton-compression-v1-s20261208-c10-i48`
- 验证集清单：`/home/liang/feedback/uid42a8691e-default-1130/artifacts/dataset/val/manifest.json`
- 验证集 SHA256：`894cfae36d5694055c5ebd9438d5599f5a8d643d355eba33f6b99c9957fa1ffd`
- 数据集标识：`d977a43bfbbc6ac56f6122611444fc17b5acdf268562c50426beb9a155a70407`
- 验证样本数：400
- 图像尺寸：48 × 48（灰度）
- 类别：diatom_chain, dinoflagellate, copepod, radiolarian, foraminifera, ciliate, colonial_algae, nauplius, cyanobacteria, spore

## 三阶段指标

| 阶段 | 模型标识 | 准确率 | 相对基准精度变化 | 平均单张延迟 (ms) | 延迟加速比 | 模型体积 | 相对基准体积压缩比 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | `baseline-0b2aa05968` | 100.00% | 基准 | 0.947 | 1.000× | 2.591 MB (2716437 bytes) | 0.00% |
| quantized | `int8-d41981dddf` | 100.00% | +0.00 pp | 0.889 | 1.065× | 669.2 KB (685257 bytes) | 74.77% |
| distilled | `distill-int8-bd22689aca` | 100.00% | +0.00 pp | 0.845 | 1.120× | 669.8 KB (685833 bytes) | 74.75% |

- 量化模型相对基准精度损失：0.00 pp
- 蒸馏模型相对量化模型精度恢复量：+0.00 pp
- 蒸馏模型相对基准精度损失：0.00 pp

## 模型文件

- baseline：`/home/liang/feedback/uid42a8691e-default-1130/artifacts/models/baseline.pt`，2716437 bytes，模型标识 `baseline-0b2aa05968`
- quantized：`/home/liang/feedback/uid42a8691e-default-1130/artifacts/models/quantized_int8.pt`，685257 bytes，模型标识 `int8-d41981dddf`
- distilled：`/home/liang/feedback/uid42a8691e-default-1130/artifacts/models/distilled_int8.pt`，685833 bytes，模型标识 `distill-int8-bd22689aca`

## 批量压测

| 阶段 | 模型标识 | 批大小 | 批数 | 吞吐量 (images/s) | 批次延迟 P50 (ms) | 批次延迟 P95 (ms) | 批次延迟 P99 (ms) | 单图延迟 P50 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | `baseline-0b2aa05968` | 1 | 8 | 159.84 | 5.87 | 8.21 | 8.70 | 5.87 |
| baseline | `baseline-0b2aa05968` | 4 | 8 | 383.31 | 10.15 | 12.09 | 12.25 | 2.54 |
| baseline | `baseline-0b2aa05968` | 8 | 8 | 418.22 | 14.67 | 40.38 | 49.00 | 1.83 |
| baseline | `baseline-0b2aa05968` | 16 | 8 | 707.30 | 21.27 | 29.40 | 32.39 | 1.33 |
| quantized | `int8-d41981dddf` | 1 | 8 | 204.68 | 4.89 | 5.63 | 5.83 | 4.89 |
| quantized | `int8-d41981dddf` | 4 | 8 | 312.93 | 9.95 | 25.36 | 31.70 | 2.49 |
| quantized | `int8-d41981dddf` | 8 | 8 | 552.31 | 13.54 | 19.11 | 20.51 | 1.69 |
| quantized | `int8-d41981dddf` | 16 | 8 | 718.50 | 20.67 | 28.80 | 31.22 | 1.29 |
| distilled | `distill-int8-bd22689aca` | 1 | 8 | 180.82 | 5.32 | 6.38 | 6.58 | 5.32 |
| distilled | `distill-int8-bd22689aca` | 4 | 8 | 365.24 | 10.42 | 12.94 | 13.21 | 2.60 |
| distilled | `distill-int8-bd22689aca` | 8 | 8 | 571.56 | 14.18 | 15.73 | 16.06 | 1.77 |
| distilled | `distill-int8-bd22689aca` | 16 | 8 | 542.92 | 24.49 | 56.09 | 68.15 | 1.53 |

## 部署建议

- 推荐配置：**distilled**
- 推荐模型标识：`distill-int8-bd22689aca`
- 理由：蒸馏 int8 模型在保持量化体积的同时，验证集准确率不低于量化模型；适合采样船边缘部署。

> 所有阶段均使用同一份固定种子生成的验证集清单与逐张推理路径；延迟为单张预处理后前向推理的平均耗时，模型体积为持久化权重文件的实际字节数。

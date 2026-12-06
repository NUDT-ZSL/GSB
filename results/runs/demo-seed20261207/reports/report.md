# 陶器 NMF 分析报告 `demo-seed20261207`

## 数据质量
- 器物数：96
- 插补单元数：38
- 疑似异常读数数：34
- 缺失按同层同器类的中位数插补；异常读数保留原值并逐项记录。

## 秩与 NMF
| 秩 | 迭代轮次 | 最终相对误差 | 状态 | 保护事件 |
|---:|---:|---:|---|---:|
| 2 | 161 | 0.25754604 | converged | 0 |
| 3 | 500 | 0.20897125 | max_iter_reached | 0 |
| 4 | 500 | 0.17854926 | max_iter_reached | 0 |
| 5 | 500 | 0.13336663 | max_iter_reached | 0 |
| 6 | 500 | 0.10886551 | max_iter_reached | 0 |

选定秩：5（normalized_log_error_rank_knee）。

## 分组
选定簇数：4
判断依据：choose the largest mean silhouette over the requested k range; ties are resolved in favour of the smaller k

基分量主要载荷：
- CMP01: shape_caliber=0.509586, strata_cooc_L2=0.189058, shape_length=0.145478；多特征均匀混合，归一化 HHI=0.1447
- CMP02: shape_height=0.421157, strata_cooc_L3=0.11639, shape_base_diameter=0.0916308；少数特征主导，归一化 HHI=0.2512
- CMP03: shape_width=0.420328, strata_cooc_L3=0.123948, shape_caliber=0.0990506；少数特征主导，归一化 HHI=0.2352
- CMP04: shape_caliber=0.279542, strata_cooc_L4=0.173195, strata_cooc_L1=0.163164；多特征均匀混合，归一化 HHI=0.1245
- CMP05: shape_length=0.208539, strata_cooc_L3=0.0666659, strata_cooc_L4=0.0603802；少数特征主导，归一化 HHI=0.2344

## 一致性
- 分组-人工类型 ARI：0.554826
- 分组-层位 ARI：0.108774
- 分组-生成器真实类型 ARI：0.865464

## 人工复核
- 复核清单数量：8
- 规则：include an artifact when its cluster majority manual type differs from the recorded manual type AND its coefficient confidence is below the configured threshold
- 器物：V008, V022, V026, V057, V061, V086, V087, V094

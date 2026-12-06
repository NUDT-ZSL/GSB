# 陶器 NMF 分析报告 `demo-seed20261207-rank4`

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

选定秩：4（explicit_selection）。

## 分组
选定簇数：4
判断依据：selected_k was supplied by the operator

基分量主要载荷：
- CMP01: shape_caliber=0.637635, strata_cooc_L2=0.202045, strata_cooc_L1=0.190385；多特征均匀混合，归一化 HHI=0.1871
- CMP02: shape_height=0.357195, strata_cooc_L3=0.148331, shape_length=0.125687；多特征均匀混合，归一化 HHI=0.1471
- CMP03: shape_width=0.261317, shape_length=0.229862, strata_cooc_L3=0.121991；多特征均匀混合，归一化 HHI=0.1348
- CMP04: shape_caliber=0.245002, strata_cooc_L4=0.18831, strata_cooc_L1=0.156227；多特征均匀混合，归一化 HHI=0.1215

## 一致性
- 分组-人工类型 ARI：0.594942
- 分组-层位 ARI：0.103545
- 分组-生成器真实类型 ARI：0.942476

## 人工复核
- 复核清单数量：8
- 规则：include an artifact when its cluster majority manual type differs from the recorded manual type AND its coefficient confidence is below the configured threshold
- 器物：V017, V022, V026, V057, V061, V065, V086, V094

# 动作任务检索策略评估报告

- 状态: `ok`
- 随机种子: `20261204`；分层 bootstrap 次数: `1000`；置信水平: `0.95`
- 查询: 总计 `165`，可分层 `162`，问题查询 `3`，分层 `9`
- 策略: `baseline`, `equivalent_a`, `equivalent_b`, `hybrid`, `semantic`, `trial_base`, `trial_plus`

## 指标口径

- NDCG@k: 重复物品保留首次出现，再截断到 k；指数增益 `2^rel-1`；IDCG 使用该查询全部已标注等级；缺省等级按 0；IDCG 为 0 时指标记为 0。
- MAP@k: 重复物品保留首次出现，再截断到 k；相关阈值 `1.0`；AP 分母为 `min(k, 该查询不同相关物品数)`；缺省等级按 0。
- 整体指标为所有可分层查询的加权平均；分层 bootstrap 每层按原层查询数有放回抽样，整体重采样样本按原层规模合并。

## 分层与问题查询

| 分层 | 动作任务类型 | 难度 | 查询数 |
|---|---:|---:|---:|
| `assembly::easy` | assembly | easy | 18 |
| `assembly::hard` | assembly | hard | 18 |
| `assembly::medium` | assembly | medium | 18 |
| `handover::easy` | handover | easy | 18 |
| `handover::hard` | handover | hard | 18 |
| `handover::medium` | handover | medium | 18 |
| `pick_place::easy` | pick_place | easy | 18 |
| `pick_place::hard` | pick_place | hard | 18 |
| `pick_place::medium` | pick_place | medium | 18 |

无法归层的问题查询共 `3` 个。

| 查询 | 原因 |
|---|---|
| `q_problem_missing_annotations` | missing_annotations |
| `q_problem_missing_difficulty` | missing_difficulty |
| `q_problem_missing_task_type` | missing_task_type |

## 策略整体指标与置信区间

| 策略 | NDCG@k | MAP@k |
|---|---:|---:|
| `baseline` | 0.543337 [0.513181, 0.575150] | 0.394137 [0.365219, 0.423788] |
| `equivalent_a` | 0.887099 [0.867669, 0.904463] | 0.791807 [0.765114, 0.818711] |
| `equivalent_b` | 0.887099 [0.867669, 0.904463] | 0.791807 [0.765114, 0.818711] |
| `hybrid` | 0.992877 [0.990147, 0.995065] | 0.971348 [0.962743, 0.978750] |
| `semantic` | 0.887099 [0.867669, 0.904463] | 0.791807 [0.765114, 0.818711] |
| `trial_base` | 0.854324 [0.825528, 0.882787] | 0.764877 [0.733637, 0.795924] |
| `trial_plus` | 0.891361 [0.871662, 0.908388] | 0.801914 [0.775107, 0.828733] |

## 分层指标

| 分层 | 策略 | NDCG@k | MAP@k |
|---|---|---:|---:|
| `assembly::easy` | `baseline` | 0.678914 [0.616284, 0.738306] | 0.502564 [0.428965, 0.593257] |
| `assembly::easy` | `equivalent_a` | 0.904468 [0.858728, 0.940898] | 0.818758 [0.740032, 0.890167] |
| `assembly::easy` | `equivalent_b` | 0.904468 [0.858728, 0.940898] | 0.818758 [0.740032, 0.890167] |
| `assembly::easy` | `hybrid` | 0.995282 [0.990464, 0.999290] | 0.982341 [0.962037, 0.999008] |
| `assembly::easy` | `semantic` | 0.904468 [0.858728, 0.940898] | 0.818758 [0.740032, 0.890167] |
| `assembly::easy` | `trial_base` | 0.904468 [0.858728, 0.940898] | 0.818758 [0.740032, 0.890167] |
| `assembly::easy` | `trial_plus` | 0.904468 [0.858728, 0.940898] | 0.818758 [0.740032, 0.890167] |
| `assembly::hard` | `baseline` | 0.518803 [0.422654, 0.612946] | 0.347623 [0.271392, 0.424713] |
| `assembly::hard` | `equivalent_a` | 0.877775 [0.826787, 0.918628] | 0.866712 [0.792558, 0.936427] |
| `assembly::hard` | `equivalent_b` | 0.877775 [0.826787, 0.918628] | 0.866712 [0.792558, 0.936427] |
| `assembly::hard` | `hybrid` | 0.989191 [0.979539, 0.996874] | 0.976124 [0.951847, 0.994312] |
| `assembly::hard` | `semantic` | 0.877775 [0.826787, 0.918628] | 0.866712 [0.792558, 0.936427] |
| `assembly::hard` | `trial_base` | 0.877775 [0.826787, 0.918628] | 0.866712 [0.792558, 0.936427] |
| `assembly::hard` | `trial_plus` | 0.877775 [0.826787, 0.918628] | 0.866712 [0.792558, 0.936427] |
| `assembly::medium` | `baseline` | 0.487430 [0.373413, 0.602436] | 0.374545 [0.282746, 0.472767] |
| `assembly::medium` | `equivalent_a` | 0.903520 [0.867163, 0.936244] | 0.781088 [0.717129, 0.846814] |
| `assembly::medium` | `equivalent_b` | 0.903520 [0.867163, 0.936244] | 0.781088 [0.717129, 0.846814] |
| `assembly::medium` | `hybrid` | 0.993397 [0.988625, 0.997584] | 0.966490 [0.935218, 0.991402] |
| `assembly::medium` | `semantic` | 0.903520 [0.867163, 0.936244] | 0.781088 [0.717129, 0.846814] |
| `assembly::medium` | `trial_base` | 0.903520 [0.867163, 0.936244] | 0.781088 [0.717129, 0.846814] |
| `assembly::medium` | `trial_plus` | 0.903520 [0.867163, 0.936244] | 0.781088 [0.717129, 0.846814] |
| `handover::easy` | `baseline` | 0.535415 [0.460976, 0.607593] | 0.372388 [0.301338, 0.450807] |
| `handover::easy` | `equivalent_a` | 0.899976 [0.860516, 0.935701] | 0.732587 [0.662203, 0.805021] |
| `handover::easy` | `equivalent_b` | 0.899976 [0.860516, 0.935701] | 0.732587 [0.662203, 0.805021] |
| `handover::easy` | `hybrid` | 0.991994 [0.985209, 0.997478] | 0.960110 [0.931374, 0.982545] |
| `handover::easy` | `semantic` | 0.899976 [0.860516, 0.935701] | 0.732587 [0.662203, 0.805021] |
| `handover::easy` | `trial_base` | 0.899976 [0.860516, 0.935701] | 0.732587 [0.662203, 0.805021] |
| `handover::easy` | `trial_plus` | 0.899976 [0.860516, 0.935701] | 0.732587 [0.662203, 0.805021] |
| `handover::hard` | `baseline` | 0.541425 [0.452592, 0.617920] | 0.394126 [0.318159, 0.474490] |
| `handover::hard` | `equivalent_a` | 0.870133 [0.799005, 0.926488] | 0.723642 [0.615858, 0.819377] |
| `handover::hard` | `equivalent_b` | 0.870133 [0.799005, 0.926488] | 0.723642 [0.615858, 0.819377] |
| `handover::hard` | `hybrid` | 0.991912 [0.982585, 0.998788] | 0.972447 [0.944186, 0.993162] |
| `handover::hard` | `semantic` | 0.870133 [0.799005, 0.926488] | 0.723642 [0.615858, 0.819377] |
| `handover::hard` | `trial_base` | 0.575158 [0.379971, 0.757723] | 0.481274 [0.310086, 0.655592] |
| `handover::hard` | `trial_plus` | 0.908491 [0.833073, 0.966248] | 0.814607 [0.697676, 0.912916] |
| `handover::medium` | `baseline` | 0.600564 [0.476006, 0.721213] | 0.491429 [0.368222, 0.609150] |
| `handover::medium` | `equivalent_a` | 0.892080 [0.845496, 0.928882] | 0.808025 [0.736339, 0.874792] |
| `handover::medium` | `equivalent_b` | 0.892080 [0.845496, 0.928882] | 0.808025 [0.736339, 0.874792] |
| `handover::medium` | `hybrid` | 0.994217 [0.989541, 0.997798] | 0.967725 [0.943747, 0.991402] |
| `handover::medium` | `semantic` | 0.892080 [0.845496, 0.928882] | 0.808025 [0.736339, 0.874792] |
| `handover::medium` | `trial_base` | 0.892080 [0.845496, 0.928882] | 0.808025 [0.736339, 0.874792] |
| `handover::medium` | `trial_plus` | 0.892080 [0.845496, 0.928882] | 0.808025 [0.736339, 0.874792] |
| `pick_place::easy` | `baseline` | 0.541067 [0.445733, 0.644644] | 0.362666 [0.271166, 0.463587] |
| `pick_place::easy` | `equivalent_a` | 0.874840 [0.789471, 0.937935] | 0.801713 [0.698806, 0.887220] |
| `pick_place::easy` | `equivalent_b` | 0.874840 [0.789471, 0.937935] | 0.801713 [0.698806, 0.887220] |
| `pick_place::easy` | `hybrid` | 0.995836 [0.990101, 0.999132] | 0.987656 [0.971551, 0.998677] |
| `pick_place::easy` | `semantic` | 0.874840 [0.789471, 0.937935] | 0.801713 [0.698806, 0.887220] |
| `pick_place::easy` | `trial_base` | 0.874840 [0.789471, 0.937935] | 0.801713 [0.698806, 0.887220] |
| `pick_place::easy` | `trial_plus` | 0.874840 [0.789471, 0.937935] | 0.801713 [0.698806, 0.887220] |
| `pick_place::hard` | `baseline` | 0.498526 [0.405833, 0.594302] | 0.393291 [0.319420, 0.472141] |
| `pick_place::hard` | `equivalent_a` | 0.858351 [0.778886, 0.922917] | 0.805833 [0.734950, 0.878197] |
| `pick_place::hard` | `equivalent_b` | 0.858351 [0.778886, 0.922917] | 0.805833 [0.734950, 0.878197] |
| `pick_place::hard` | `hybrid` | 0.990459 [0.975102, 0.998708] | 0.976207 [0.958037, 0.990735] |
| `pick_place::hard` | `semantic` | 0.858351 [0.778886, 0.922917] | 0.805833 [0.734950, 0.878197] |
| `pick_place::hard` | `trial_base` | 0.858351 [0.778886, 0.922917] | 0.805833 [0.734950, 0.878197] |
| `pick_place::hard` | `trial_plus` | 0.858351 [0.778886, 0.922917] | 0.805833 [0.734950, 0.878197] |
| `pick_place::medium` | `baseline` | 0.487888 [0.425291, 0.559769] | 0.308597 [0.249137, 0.370878] |
| `pick_place::medium` | `equivalent_a` | 0.902747 [0.868990, 0.935494] | 0.787904 [0.685065, 0.884795] |
| `pick_place::medium` | `equivalent_b` | 0.902747 [0.868990, 0.935494] | 0.787904 [0.685065, 0.884795] |
| `pick_place::medium` | `hybrid` | 0.993608 [0.988694, 0.997727] | 0.953033 [0.917250, 0.980351] |
| `pick_place::medium` | `semantic` | 0.902747 [0.868990, 0.935494] | 0.787904 [0.685065, 0.884795] |
| `pick_place::medium` | `trial_base` | 0.902747 [0.868990, 0.935494] | 0.787904 [0.685065, 0.884795] |
| `pick_place::medium` | `trial_plus` | 0.902747 [0.868990, 0.935494] | 0.787904 [0.685065, 0.884795] |

## 策略差异与显著性

A-B 为配对 bootstrap 差；双侧 p 值由零中心化配对分布计算。显著要求 `p < alpha` 且差异 CI 不包含 0。完整分层对比见 `pairwise_differences.csv`。

| 范围 | 指标 | A | B | 差值 | 差异CI | p | 判定 |
|---|---|---|---|---:|---|---:|---|
| 整体 | ndcg@10 | `baseline` | `equivalent_a` | -0.343762 | [-0.379312, -0.307705] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `baseline` | `equivalent_b` | -0.343762 | [-0.379312, -0.307705] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `baseline` | `hybrid` | -0.449541 | [-0.478913, -0.417676] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `baseline` | `semantic` | -0.343762 | [-0.379312, -0.307705] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `baseline` | `trial_base` | -0.310987 | [-0.353473, -0.267657] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `baseline` | `trial_plus` | -0.348024 | [-0.384513, -0.311865] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `equivalent_a` | `equivalent_b` | 0.000000 | [0.000000, 0.000000] | 1.000000 | not_significant |
| 整体 | ndcg@10 | `equivalent_a` | `hybrid` | -0.105778 | [-0.125150, -0.088417] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `equivalent_a` | `semantic` | 0.000000 | [0.000000, 0.000000] | 1.000000 | not_significant |
| 整体 | ndcg@10 | `equivalent_a` | `trial_base` | 0.032775 | [0.011369, 0.055992] | 0.001998 | significant_superior |
| 整体 | ndcg@10 | `equivalent_a` | `trial_plus` | -0.004262 | [-0.008535, -0.000668] | 0.029970 | significant_inferior |
| 整体 | ndcg@10 | `equivalent_b` | `hybrid` | -0.105778 | [-0.125150, -0.088417] | 0.000999 | significant_inferior |
| 整体 | ndcg@10 | `equivalent_b` | `semantic` | 0.000000 | [0.000000, 0.000000] | 1.000000 | not_significant |
| 整体 | ndcg@10 | `equivalent_b` | `trial_base` | 0.032775 | [0.011369, 0.055992] | 0.001998 | significant_superior |
| 整体 | ndcg@10 | `equivalent_b` | `trial_plus` | -0.004262 | [-0.008535, -0.000668] | 0.029970 | significant_inferior |
| 整体 | ndcg@10 | `hybrid` | `semantic` | 0.105778 | [0.088417, 0.125150] | 0.000999 | significant_superior |
| 整体 | ndcg@10 | `hybrid` | `trial_base` | 0.138553 | [0.110874, 0.167644] | 0.000999 | significant_superior |
| 整体 | ndcg@10 | `hybrid` | `trial_plus` | 0.101516 | [0.084874, 0.121046] | 0.000999 | significant_superior |
| 整体 | ndcg@10 | `semantic` | `trial_base` | 0.032775 | [0.011369, 0.055992] | 0.001998 | significant_superior |
| 整体 | ndcg@10 | `semantic` | `trial_plus` | -0.004262 | [-0.008535, -0.000668] | 0.029970 | significant_inferior |
| 整体 | ndcg@10 | `trial_base` | `trial_plus` | -0.037037 | [-0.061728, -0.012346] | 0.003996 | significant_inferior |
| 整体 | map@10 | `baseline` | `equivalent_a` | -0.397670 | [-0.433617, -0.360534] | 0.000999 | significant_inferior |
| 整体 | map@10 | `baseline` | `equivalent_b` | -0.397670 | [-0.433617, -0.360534] | 0.000999 | significant_inferior |
| 整体 | map@10 | `baseline` | `hybrid` | -0.577212 | [-0.607161, -0.547391] | 0.000999 | significant_inferior |
| 整体 | map@10 | `baseline` | `semantic` | -0.397670 | [-0.433617, -0.360534] | 0.000999 | significant_inferior |
| 整体 | map@10 | `baseline` | `trial_base` | -0.370741 | [-0.413131, -0.329219] | 0.000999 | significant_inferior |
| 整体 | map@10 | `baseline` | `trial_plus` | -0.407778 | [-0.443627, -0.369876] | 0.000999 | significant_inferior |
| 整体 | map@10 | `equivalent_a` | `equivalent_b` | 0.000000 | [0.000000, 0.000000] | 1.000000 | not_significant |
| 整体 | map@10 | `equivalent_a` | `hybrid` | -0.179541 | [-0.205805, -0.152484] | 0.000999 | significant_inferior |
| 整体 | map@10 | `equivalent_a` | `semantic` | 0.000000 | [0.000000, 0.000000] | 1.000000 | not_significant |
| 整体 | map@10 | `equivalent_a` | `trial_base` | 0.026930 | [0.009290, 0.046938] | 0.001998 | significant_superior |
| 整体 | map@10 | `equivalent_a` | `trial_plus` | -0.010107 | [-0.018980, -0.003044] | 0.018981 | significant_inferior |
| 整体 | map@10 | `equivalent_b` | `hybrid` | -0.179541 | [-0.205805, -0.152484] | 0.000999 | significant_inferior |
| 整体 | map@10 | `equivalent_b` | `semantic` | 0.000000 | [0.000000, 0.000000] | 1.000000 | not_significant |
| 整体 | map@10 | `equivalent_b` | `trial_base` | 0.026930 | [0.009290, 0.046938] | 0.001998 | significant_superior |
| 整体 | map@10 | `equivalent_b` | `trial_plus` | -0.010107 | [-0.018980, -0.003044] | 0.018981 | significant_inferior |
| 整体 | map@10 | `hybrid` | `semantic` | 0.179541 | [0.152484, 0.205805] | 0.000999 | significant_superior |
| 整体 | map@10 | `hybrid` | `trial_base` | 0.206471 | [0.174073, 0.238777] | 0.000999 | significant_superior |
| 整体 | map@10 | `hybrid` | `trial_plus` | 0.169434 | [0.142735, 0.196444] | 0.000999 | significant_superior |
| 整体 | map@10 | `semantic` | `trial_base` | 0.026930 | [0.009290, 0.046938] | 0.001998 | significant_superior |
| 整体 | map@10 | `semantic` | `trial_plus` | -0.010107 | [-0.018980, -0.003044] | 0.018981 | significant_inferior |
| 整体 | map@10 | `trial_base` | `trial_plus` | -0.037037 | [-0.061728, -0.012346] | 0.003996 | significant_inferior |

分层中检出显著差异的比较共 `210` 项。

| 分层 | 指标 | A | B | 差值 | 差异CI | p | 判定 |
|---|---|---|---|---:|---|---:|---|
| `assembly::easy` | ndcg@10 | `baseline` | `equivalent_a` | -0.225554 | [-0.297102, -0.157463] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `baseline` | `equivalent_b` | -0.225554 | [-0.297102, -0.157463] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `baseline` | `hybrid` | -0.316368 | [-0.378473, -0.258741] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `baseline` | `semantic` | -0.225554 | [-0.297102, -0.157463] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `baseline` | `trial_base` | -0.225554 | [-0.297102, -0.157463] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `baseline` | `trial_plus` | -0.225554 | [-0.297102, -0.157463] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `equivalent_a` | `hybrid` | -0.090814 | [-0.137730, -0.052992] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `equivalent_b` | `hybrid` | -0.090814 | [-0.137730, -0.052992] | 0.000999 | significant_inferior |
| `assembly::easy` | ndcg@10 | `hybrid` | `semantic` | 0.090814 | [0.052992, 0.137730] | 0.000999 | significant_superior |
| `assembly::easy` | ndcg@10 | `hybrid` | `trial_base` | 0.090814 | [0.052992, 0.137730] | 0.000999 | significant_superior |
| `assembly::easy` | ndcg@10 | `hybrid` | `trial_plus` | 0.090814 | [0.052992, 0.137730] | 0.000999 | significant_superior |
| `assembly::easy` | map@10 | `baseline` | `equivalent_a` | -0.316194 | [-0.409172, -0.213748] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `baseline` | `equivalent_b` | -0.316194 | [-0.409172, -0.213748] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `baseline` | `hybrid` | -0.479777 | [-0.558673, -0.387123] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `baseline` | `semantic` | -0.316194 | [-0.409172, -0.213748] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `baseline` | `trial_base` | -0.316194 | [-0.409172, -0.213748] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `baseline` | `trial_plus` | -0.316194 | [-0.409172, -0.213748] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `equivalent_a` | `hybrid` | -0.163583 | [-0.238146, -0.095153] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `equivalent_b` | `hybrid` | -0.163583 | [-0.238146, -0.095153] | 0.000999 | significant_inferior |
| `assembly::easy` | map@10 | `hybrid` | `semantic` | 0.163583 | [0.095153, 0.238146] | 0.000999 | significant_superior |
| `assembly::easy` | map@10 | `hybrid` | `trial_base` | 0.163583 | [0.095153, 0.238146] | 0.000999 | significant_superior |
| `assembly::easy` | map@10 | `hybrid` | `trial_plus` | 0.163583 | [0.095153, 0.238146] | 0.000999 | significant_superior |
| `assembly::hard` | ndcg@10 | `baseline` | `equivalent_a` | -0.358972 | [-0.438223, -0.280788] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `baseline` | `equivalent_b` | -0.358972 | [-0.438223, -0.280788] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `baseline` | `hybrid` | -0.470388 | [-0.570828, -0.376147] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `baseline` | `semantic` | -0.358972 | [-0.438223, -0.280788] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `baseline` | `trial_base` | -0.358972 | [-0.438223, -0.280788] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `baseline` | `trial_plus` | -0.358972 | [-0.438223, -0.280788] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `equivalent_a` | `hybrid` | -0.111416 | [-0.163875, -0.067375] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `equivalent_b` | `hybrid` | -0.111416 | [-0.163875, -0.067375] | 0.000999 | significant_inferior |
| `assembly::hard` | ndcg@10 | `hybrid` | `semantic` | 0.111416 | [0.067375, 0.163875] | 0.000999 | significant_superior |
| `assembly::hard` | ndcg@10 | `hybrid` | `trial_base` | 0.111416 | [0.067375, 0.163875] | 0.000999 | significant_superior |
| `assembly::hard` | ndcg@10 | `hybrid` | `trial_plus` | 0.111416 | [0.067375, 0.163875] | 0.000999 | significant_superior |
| `assembly::hard` | map@10 | `baseline` | `equivalent_a` | -0.519089 | [-0.608064, -0.427047] | 0.000999 | significant_inferior |
| `assembly::hard` | map@10 | `baseline` | `equivalent_b` | -0.519089 | [-0.608064, -0.427047] | 0.000999 | significant_inferior |
| `assembly::hard` | map@10 | `baseline` | `hybrid` | -0.628501 | [-0.710503, -0.547975] | 0.000999 | significant_inferior |
| `assembly::hard` | map@10 | `baseline` | `semantic` | -0.519089 | [-0.608064, -0.427047] | 0.000999 | significant_inferior |
| `assembly::hard` | map@10 | `baseline` | `trial_base` | -0.519089 | [-0.608064, -0.427047] | 0.000999 | significant_inferior |
| `assembly::hard` | map@10 | `baseline` | `trial_plus` | -0.519089 | [-0.608064, -0.427047] | 0.000999 | significant_inferior |
| `assembly::hard` | map@10 | `equivalent_a` | `hybrid` | -0.109413 | [-0.186996, -0.036193] | 0.006993 | significant_inferior |
| `assembly::hard` | map@10 | `equivalent_b` | `hybrid` | -0.109413 | [-0.186996, -0.036193] | 0.006993 | significant_inferior |
| `assembly::hard` | map@10 | `hybrid` | `semantic` | 0.109413 | [0.036193, 0.186996] | 0.006993 | significant_superior |
| `assembly::hard` | map@10 | `hybrid` | `trial_base` | 0.109413 | [0.036193, 0.186996] | 0.006993 | significant_superior |
| `assembly::hard` | map@10 | `hybrid` | `trial_plus` | 0.109413 | [0.036193, 0.186996] | 0.006993 | significant_superior |
| `assembly::medium` | ndcg@10 | `baseline` | `equivalent_a` | -0.416091 | [-0.543514, -0.290663] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `baseline` | `equivalent_b` | -0.416091 | [-0.543514, -0.290663] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `baseline` | `hybrid` | -0.505967 | [-0.619549, -0.392661] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `baseline` | `semantic` | -0.416091 | [-0.543514, -0.290663] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `baseline` | `trial_base` | -0.416091 | [-0.543514, -0.290663] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `baseline` | `trial_plus` | -0.416091 | [-0.543514, -0.290663] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `equivalent_a` | `hybrid` | -0.089876 | [-0.127263, -0.057152] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `equivalent_b` | `hybrid` | -0.089876 | [-0.127263, -0.057152] | 0.000999 | significant_inferior |
| `assembly::medium` | ndcg@10 | `hybrid` | `semantic` | 0.089876 | [0.057152, 0.127263] | 0.000999 | significant_superior |
| `assembly::medium` | ndcg@10 | `hybrid` | `trial_base` | 0.089876 | [0.057152, 0.127263] | 0.000999 | significant_superior |
| `assembly::medium` | ndcg@10 | `hybrid` | `trial_plus` | 0.089876 | [0.057152, 0.127263] | 0.000999 | significant_superior |
| `assembly::medium` | map@10 | `baseline` | `equivalent_a` | -0.406542 | [-0.514463, -0.295589] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `baseline` | `equivalent_b` | -0.406542 | [-0.514463, -0.295589] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `baseline` | `hybrid` | -0.591945 | [-0.680381, -0.496789] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `baseline` | `semantic` | -0.406542 | [-0.514463, -0.295589] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `baseline` | `trial_base` | -0.406542 | [-0.514463, -0.295589] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `baseline` | `trial_plus` | -0.406542 | [-0.514463, -0.295589] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `equivalent_a` | `hybrid` | -0.185402 | [-0.261130, -0.109393] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `equivalent_b` | `hybrid` | -0.185402 | [-0.261130, -0.109393] | 0.000999 | significant_inferior |
| `assembly::medium` | map@10 | `hybrid` | `semantic` | 0.185402 | [0.109393, 0.261130] | 0.000999 | significant_superior |
| `assembly::medium` | map@10 | `hybrid` | `trial_base` | 0.185402 | [0.109393, 0.261130] | 0.000999 | significant_superior |
| `assembly::medium` | map@10 | `hybrid` | `trial_plus` | 0.185402 | [0.109393, 0.261130] | 0.000999 | significant_superior |
| `handover::easy` | ndcg@10 | `baseline` | `equivalent_a` | -0.364561 | [-0.452031, -0.273488] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `baseline` | `equivalent_b` | -0.364561 | [-0.452031, -0.273488] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `baseline` | `hybrid` | -0.456579 | [-0.530500, -0.384839] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `baseline` | `semantic` | -0.364561 | [-0.452031, -0.273488] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `baseline` | `trial_base` | -0.364561 | [-0.452031, -0.273488] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `baseline` | `trial_plus` | -0.364561 | [-0.452031, -0.273488] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `equivalent_a` | `hybrid` | -0.092018 | [-0.126097, -0.059810] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `equivalent_b` | `hybrid` | -0.092018 | [-0.126097, -0.059810] | 0.000999 | significant_inferior |
| `handover::easy` | ndcg@10 | `hybrid` | `semantic` | 0.092018 | [0.059810, 0.126097] | 0.000999 | significant_superior |
| `handover::easy` | ndcg@10 | `hybrid` | `trial_base` | 0.092018 | [0.059810, 0.126097] | 0.000999 | significant_superior |
| `handover::easy` | ndcg@10 | `hybrid` | `trial_plus` | 0.092018 | [0.059810, 0.126097] | 0.000999 | significant_superior |
| `handover::easy` | map@10 | `baseline` | `equivalent_a` | -0.360199 | [-0.463769, -0.269689] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `baseline` | `equivalent_b` | -0.360199 | [-0.463769, -0.269689] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `baseline` | `hybrid` | -0.587722 | [-0.667039, -0.503053] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `baseline` | `semantic` | -0.360199 | [-0.463769, -0.269689] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `baseline` | `trial_base` | -0.360199 | [-0.463769, -0.269689] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `baseline` | `trial_plus` | -0.360199 | [-0.463769, -0.269689] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `equivalent_a` | `hybrid` | -0.227523 | [-0.299299, -0.154939] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `equivalent_b` | `hybrid` | -0.227523 | [-0.299299, -0.154939] | 0.000999 | significant_inferior |
| `handover::easy` | map@10 | `hybrid` | `semantic` | 0.227523 | [0.154939, 0.299299] | 0.000999 | significant_superior |
| `handover::easy` | map@10 | `hybrid` | `trial_base` | 0.227523 | [0.154939, 0.299299] | 0.000999 | significant_superior |
| `handover::easy` | map@10 | `hybrid` | `trial_plus` | 0.227523 | [0.154939, 0.299299] | 0.000999 | significant_superior |
| `handover::hard` | ndcg@10 | `baseline` | `equivalent_a` | -0.328708 | [-0.430927, -0.235440] | 0.000999 | significant_inferior |
| `handover::hard` | ndcg@10 | `baseline` | `equivalent_b` | -0.328708 | [-0.430927, -0.235440] | 0.000999 | significant_inferior |
| `handover::hard` | ndcg@10 | `baseline` | `hybrid` | -0.450486 | [-0.536742, -0.374436] | 0.000999 | significant_inferior |
| `handover::hard` | ndcg@10 | `baseline` | `semantic` | -0.328708 | [-0.430927, -0.235440] | 0.000999 | significant_inferior |
| `handover::hard` | ndcg@10 | `baseline` | `trial_plus` | -0.367066 | [-0.472687, -0.272768] | 0.000999 | significant_inferior |
| `handover::hard` | ndcg@10 | `equivalent_a` | `hybrid` | -0.121778 | [-0.194723, -0.063384] | 0.002997 | significant_inferior |
| `handover::hard` | ndcg@10 | `equivalent_a` | `trial_base` | 0.294975 | [0.102324, 0.503926] | 0.001998 | significant_superior |
| `handover::hard` | ndcg@10 | `equivalent_a` | `trial_plus` | -0.038358 | [-0.076812, -0.006008] | 0.029970 | significant_inferior |
| `handover::hard` | ndcg@10 | `equivalent_b` | `hybrid` | -0.121778 | [-0.194723, -0.063384] | 0.002997 | significant_inferior |
| `handover::hard` | ndcg@10 | `equivalent_b` | `trial_base` | 0.294975 | [0.102324, 0.503926] | 0.001998 | significant_superior |
| `handover::hard` | ndcg@10 | `equivalent_b` | `trial_plus` | -0.038358 | [-0.076812, -0.006008] | 0.029970 | significant_inferior |
| `handover::hard` | ndcg@10 | `hybrid` | `semantic` | 0.121778 | [0.063384, 0.194723] | 0.002997 | significant_superior |
| `handover::hard` | ndcg@10 | `hybrid` | `trial_base` | 0.416754 | [0.232275, 0.612449] | 0.000999 | significant_superior |
| `handover::hard` | ndcg@10 | `hybrid` | `trial_plus` | 0.083420 | [0.025898, 0.157046] | 0.020979 | significant_superior |
| `handover::hard` | ndcg@10 | `semantic` | `trial_base` | 0.294975 | [0.102324, 0.503926] | 0.001998 | significant_superior |
| `handover::hard` | ndcg@10 | `semantic` | `trial_plus` | -0.038358 | [-0.076812, -0.006008] | 0.029970 | significant_inferior |
| `handover::hard` | ndcg@10 | `trial_base` | `trial_plus` | -0.333333 | [-0.555556, -0.111111] | 0.003996 | significant_inferior |
| `handover::hard` | map@10 | `baseline` | `equivalent_a` | -0.329516 | [-0.421928, -0.232373] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `baseline` | `equivalent_b` | -0.329516 | [-0.421928, -0.232373] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `baseline` | `hybrid` | -0.578321 | [-0.651741, -0.500994] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `baseline` | `semantic` | -0.329516 | [-0.421928, -0.232373] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `baseline` | `trial_plus` | -0.420481 | [-0.531054, -0.311682] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `equivalent_a` | `hybrid` | -0.248805 | [-0.347807, -0.158718] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `equivalent_a` | `trial_base` | 0.242368 | [0.083611, 0.422438] | 0.001998 | significant_superior |
| `handover::hard` | map@10 | `equivalent_a` | `trial_plus` | -0.090965 | [-0.170821, -0.027396] | 0.018981 | significant_inferior |
| `handover::hard` | map@10 | `equivalent_b` | `hybrid` | -0.248805 | [-0.347807, -0.158718] | 0.000999 | significant_inferior |
| `handover::hard` | map@10 | `equivalent_b` | `trial_base` | 0.242368 | [0.083611, 0.422438] | 0.001998 | significant_superior |
| `handover::hard` | map@10 | `equivalent_b` | `trial_plus` | -0.090965 | [-0.170821, -0.027396] | 0.018981 | significant_inferior |
| `handover::hard` | map@10 | `hybrid` | `semantic` | 0.248805 | [0.158718, 0.347807] | 0.000999 | significant_superior |
| `handover::hard` | map@10 | `hybrid` | `trial_base` | 0.491173 | [0.313878, 0.662579] | 0.000999 | significant_superior |
| `handover::hard` | map@10 | `hybrid` | `trial_plus` | 0.157840 | [0.057902, 0.272057] | 0.006993 | significant_superior |
| `handover::hard` | map@10 | `semantic` | `trial_base` | 0.242368 | [0.083611, 0.422438] | 0.001998 | significant_superior |
| `handover::hard` | map@10 | `semantic` | `trial_plus` | -0.090965 | [-0.170821, -0.027396] | 0.018981 | significant_inferior |
| `handover::hard` | map@10 | `trial_base` | `trial_plus` | -0.333333 | [-0.555556, -0.111111] | 0.003996 | significant_inferior |
| `handover::medium` | ndcg@10 | `baseline` | `equivalent_a` | -0.291517 | [-0.436503, -0.146413] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `baseline` | `equivalent_b` | -0.291517 | [-0.436503, -0.146413] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `baseline` | `hybrid` | -0.393653 | [-0.515626, -0.274803] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `baseline` | `semantic` | -0.291517 | [-0.436503, -0.146413] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `baseline` | `trial_base` | -0.291517 | [-0.436503, -0.146413] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `baseline` | `trial_plus` | -0.291517 | [-0.436503, -0.146413] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `equivalent_a` | `hybrid` | -0.102137 | [-0.149054, -0.064067] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `equivalent_b` | `hybrid` | -0.102137 | [-0.149054, -0.064067] | 0.000999 | significant_inferior |
| `handover::medium` | ndcg@10 | `hybrid` | `semantic` | 0.102137 | [0.064067, 0.149054] | 0.000999 | significant_superior |
| `handover::medium` | ndcg@10 | `hybrid` | `trial_base` | 0.102137 | [0.064067, 0.149054] | 0.000999 | significant_superior |
| `handover::medium` | ndcg@10 | `hybrid` | `trial_plus` | 0.102137 | [0.064067, 0.149054] | 0.000999 | significant_superior |
| `handover::medium` | map@10 | `baseline` | `equivalent_a` | -0.316596 | [-0.477565, -0.166351] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `baseline` | `equivalent_b` | -0.316596 | [-0.477565, -0.166351] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `baseline` | `hybrid` | -0.476296 | [-0.597521, -0.357473] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `baseline` | `semantic` | -0.316596 | [-0.477565, -0.166351] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `baseline` | `trial_base` | -0.316596 | [-0.477565, -0.166351] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `baseline` | `trial_plus` | -0.316596 | [-0.477565, -0.166351] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `equivalent_a` | `hybrid` | -0.159700 | [-0.235948, -0.089979] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `equivalent_b` | `hybrid` | -0.159700 | [-0.235948, -0.089979] | 0.000999 | significant_inferior |
| `handover::medium` | map@10 | `hybrid` | `semantic` | 0.159700 | [0.089979, 0.235948] | 0.000999 | significant_superior |
| `handover::medium` | map@10 | `hybrid` | `trial_base` | 0.159700 | [0.089979, 0.235948] | 0.000999 | significant_superior |
| `handover::medium` | map@10 | `hybrid` | `trial_plus` | 0.159700 | [0.089979, 0.235948] | 0.000999 | significant_superior |
| `pick_place::easy` | ndcg@10 | `baseline` | `equivalent_a` | -0.333774 | [-0.478687, -0.192885] | 0.000999 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `baseline` | `equivalent_b` | -0.333774 | [-0.478687, -0.192885] | 0.000999 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `baseline` | `hybrid` | -0.454770 | [-0.549879, -0.353433] | 0.000999 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `baseline` | `semantic` | -0.333774 | [-0.478687, -0.192885] | 0.000999 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `baseline` | `trial_base` | -0.333774 | [-0.478687, -0.192885] | 0.000999 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `baseline` | `trial_plus` | -0.333774 | [-0.478687, -0.192885] | 0.000999 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `equivalent_a` | `hybrid` | -0.120996 | [-0.206952, -0.056341] | 0.001998 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `equivalent_b` | `hybrid` | -0.120996 | [-0.206952, -0.056341] | 0.001998 | significant_inferior |
| `pick_place::easy` | ndcg@10 | `hybrid` | `semantic` | 0.120996 | [0.056341, 0.206952] | 0.001998 | significant_superior |
| `pick_place::easy` | ndcg@10 | `hybrid` | `trial_base` | 0.120996 | [0.056341, 0.206952] | 0.001998 | significant_superior |
| `pick_place::easy` | ndcg@10 | `hybrid` | `trial_plus` | 0.120996 | [0.056341, 0.206952] | 0.001998 | significant_superior |
| `pick_place::easy` | map@10 | `baseline` | `equivalent_a` | -0.439047 | [-0.595179, -0.278110] | 0.000999 | significant_inferior |
| `pick_place::easy` | map@10 | `baseline` | `equivalent_b` | -0.439047 | [-0.595179, -0.278110] | 0.000999 | significant_inferior |
| `pick_place::easy` | map@10 | `baseline` | `hybrid` | -0.624989 | [-0.722334, -0.517783] | 0.000999 | significant_inferior |
| `pick_place::easy` | map@10 | `baseline` | `semantic` | -0.439047 | [-0.595179, -0.278110] | 0.000999 | significant_inferior |
| `pick_place::easy` | map@10 | `baseline` | `trial_base` | -0.439047 | [-0.595179, -0.278110] | 0.000999 | significant_inferior |
| `pick_place::easy` | map@10 | `baseline` | `trial_plus` | -0.439047 | [-0.595179, -0.278110] | 0.000999 | significant_inferior |
| `pick_place::easy` | map@10 | `equivalent_a` | `hybrid` | -0.185943 | [-0.283618, -0.102536] | 0.001998 | significant_inferior |
| `pick_place::easy` | map@10 | `equivalent_b` | `hybrid` | -0.185943 | [-0.283618, -0.102536] | 0.001998 | significant_inferior |
| `pick_place::easy` | map@10 | `hybrid` | `semantic` | 0.185943 | [0.102536, 0.283618] | 0.001998 | significant_superior |
| `pick_place::easy` | map@10 | `hybrid` | `trial_base` | 0.185943 | [0.102536, 0.283618] | 0.001998 | significant_superior |
| `pick_place::easy` | map@10 | `hybrid` | `trial_plus` | 0.185943 | [0.102536, 0.283618] | 0.001998 | significant_superior |
| `pick_place::hard` | ndcg@10 | `baseline` | `equivalent_a` | -0.359825 | [-0.468772, -0.239725] | 0.000999 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `baseline` | `equivalent_b` | -0.359825 | [-0.468772, -0.239725] | 0.000999 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `baseline` | `hybrid` | -0.491933 | [-0.583503, -0.402202] | 0.000999 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `baseline` | `semantic` | -0.359825 | [-0.468772, -0.239725] | 0.000999 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `baseline` | `trial_base` | -0.359825 | [-0.468772, -0.239725] | 0.000999 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `baseline` | `trial_plus` | -0.359825 | [-0.468772, -0.239725] | 0.000999 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `equivalent_a` | `hybrid` | -0.132108 | [-0.205360, -0.072388] | 0.001998 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `equivalent_b` | `hybrid` | -0.132108 | [-0.205360, -0.072388] | 0.001998 | significant_inferior |
| `pick_place::hard` | ndcg@10 | `hybrid` | `semantic` | 0.132108 | [0.072388, 0.205360] | 0.001998 | significant_superior |
| `pick_place::hard` | ndcg@10 | `hybrid` | `trial_base` | 0.132108 | [0.072388, 0.205360] | 0.001998 | significant_superior |
| `pick_place::hard` | ndcg@10 | `hybrid` | `trial_plus` | 0.132108 | [0.072388, 0.205360] | 0.001998 | significant_superior |
| `pick_place::hard` | map@10 | `baseline` | `equivalent_a` | -0.412542 | [-0.502978, -0.323879] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `baseline` | `equivalent_b` | -0.412542 | [-0.502978, -0.323879] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `baseline` | `hybrid` | -0.582916 | [-0.653528, -0.503578] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `baseline` | `semantic` | -0.412542 | [-0.502978, -0.323879] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `baseline` | `trial_base` | -0.412542 | [-0.502978, -0.323879] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `baseline` | `trial_plus` | -0.412542 | [-0.502978, -0.323879] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `equivalent_a` | `hybrid` | -0.170374 | [-0.241868, -0.093721] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `equivalent_b` | `hybrid` | -0.170374 | [-0.241868, -0.093721] | 0.000999 | significant_inferior |
| `pick_place::hard` | map@10 | `hybrid` | `semantic` | 0.170374 | [0.093721, 0.241868] | 0.000999 | significant_superior |
| `pick_place::hard` | map@10 | `hybrid` | `trial_base` | 0.170374 | [0.093721, 0.241868] | 0.000999 | significant_superior |
| `pick_place::hard` | map@10 | `hybrid` | `trial_plus` | 0.170374 | [0.093721, 0.241868] | 0.000999 | significant_superior |
| `pick_place::medium` | ndcg@10 | `baseline` | `equivalent_a` | -0.414859 | [-0.476894, -0.338804] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `baseline` | `equivalent_b` | -0.414859 | [-0.476894, -0.338804] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `baseline` | `hybrid` | -0.505720 | [-0.570367, -0.433436] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `baseline` | `semantic` | -0.414859 | [-0.476894, -0.338804] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `baseline` | `trial_base` | -0.414859 | [-0.476894, -0.338804] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `baseline` | `trial_plus` | -0.414859 | [-0.476894, -0.338804] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `equivalent_a` | `hybrid` | -0.090861 | [-0.124969, -0.057601] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `equivalent_b` | `hybrid` | -0.090861 | [-0.124969, -0.057601] | 0.000999 | significant_inferior |
| `pick_place::medium` | ndcg@10 | `hybrid` | `semantic` | 0.090861 | [0.057601, 0.124969] | 0.000999 | significant_superior |
| `pick_place::medium` | ndcg@10 | `hybrid` | `trial_base` | 0.090861 | [0.057601, 0.124969] | 0.000999 | significant_superior |
| `pick_place::medium` | ndcg@10 | `hybrid` | `trial_plus` | 0.090861 | [0.057601, 0.124969] | 0.000999 | significant_superior |
| `pick_place::medium` | map@10 | `baseline` | `equivalent_a` | -0.479308 | [-0.571492, -0.382790] | 0.000999 | significant_inferior |
| `pick_place::medium` | map@10 | `baseline` | `equivalent_b` | -0.479308 | [-0.571492, -0.382790] | 0.000999 | significant_inferior |
| `pick_place::medium` | map@10 | `baseline` | `hybrid` | -0.644436 | [-0.706994, -0.582506] | 0.000999 | significant_inferior |
| `pick_place::medium` | map@10 | `baseline` | `semantic` | -0.479308 | [-0.571492, -0.382790] | 0.000999 | significant_inferior |
| `pick_place::medium` | map@10 | `baseline` | `trial_base` | -0.479308 | [-0.571492, -0.382790] | 0.000999 | significant_inferior |
| `pick_place::medium` | map@10 | `baseline` | `trial_plus` | -0.479308 | [-0.571492, -0.382790] | 0.000999 | significant_inferior |
| `pick_place::medium` | map@10 | `equivalent_a` | `hybrid` | -0.165129 | [-0.275203, -0.061493] | 0.001998 | significant_inferior |
| `pick_place::medium` | map@10 | `equivalent_b` | `hybrid` | -0.165129 | [-0.275203, -0.061493] | 0.001998 | significant_inferior |
| `pick_place::medium` | map@10 | `hybrid` | `semantic` | 0.165129 | [0.061493, 0.275203] | 0.001998 | significant_superior |
| `pick_place::medium` | map@10 | `hybrid` | `trial_base` | 0.165129 | [0.061493, 0.275203] | 0.001998 | significant_superior |
| `pick_place::medium` | map@10 | `hybrid` | `trial_plus` | 0.165129 | [0.061493, 0.275203] | 0.001998 | significant_superior |

## 样本量敏感说明

| 范围 | 查询数 | 稳定性 | 说明 |
|---|---:|---|---|
| `assembly::easy` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `assembly::hard` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `assembly::medium` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `handover::easy` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `handover::hard` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `handover::medium` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `pick_place::easy` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `pick_place::hard` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| `pick_place::medium` | 18 | limited | 有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。 |
| 整体 | 162 | stable | 该层查询数不少于 30，但仍应关注区间宽度和业务最小可感知差异。 |

## 推荐排序

conservative_score = 0.5 * overall point estimate + 0.5 * overall CI lower bound; composite score is the mean of the metric scores. The lower bound protects against selecting a strategy whose point estimate is high only because of sampling noise.

| 范围 | 排名 | 策略 | 点估计 | CI 下界 | 保守分数 |
|---|---:|---|---:|---:|---:|
| ndcg@10 | 1 | `hybrid` | 0.992877 | 0.990147 | 0.991512 |
| ndcg@10 | 2 | `trial_plus` | 0.891361 | 0.871662 | 0.881512 |
| ndcg@10 | 3 | `equivalent_a` | 0.887099 | 0.867669 | 0.877384 |
| ndcg@10 | 4 | `equivalent_b` | 0.887099 | 0.867669 | 0.877384 |
| ndcg@10 | 5 | `semantic` | 0.887099 | 0.867669 | 0.877384 |
| ndcg@10 | 6 | `trial_base` | 0.854324 | 0.825528 | 0.839926 |
| ndcg@10 | 7 | `baseline` | 0.543337 | 0.513181 | 0.528259 |
| map@10 | 1 | `hybrid` | 0.971348 | 0.962743 | 0.967045 |
| map@10 | 2 | `trial_plus` | 0.801914 | 0.775107 | 0.788511 |
| map@10 | 3 | `equivalent_a` | 0.791807 | 0.765114 | 0.778460 |
| map@10 | 4 | `equivalent_b` | 0.791807 | 0.765114 | 0.778460 |
| map@10 | 5 | `semantic` | 0.791807 | 0.765114 | 0.778460 |
| map@10 | 6 | `trial_base` | 0.764877 | 0.733637 | 0.749257 |
| map@10 | 7 | `baseline` | 0.394137 | 0.365219 | 0.379678 |
| 综合 | 1 | `hybrid` | 0.982113 | 0.976445 | 0.979279 |
| 综合 | 2 | `trial_plus` | 0.846638 | 0.823385 | 0.835011 |
| 综合 | 3 | `equivalent_a` | 0.839453 | 0.816391 | 0.827922 |
| 综合 | 4 | `equivalent_b` | 0.839453 | 0.816391 | 0.827922 |
| 综合 | 5 | `semantic` | 0.839453 | 0.816391 | 0.827922 |
| 综合 | 6 | `trial_base` | 0.809601 | 0.779583 | 0.794592 |
| 综合 | 7 | `baseline` | 0.468737 | 0.439200 | 0.453968 |

推荐策略: `hybrid`

### 区间重叠无法区分

以下策略组合在整体指标的置信区间上重叠，不能仅凭区间区分。

| 指标 | 策略 A | 策略 B |
|---|---|---|
| ndcg@10 | `equivalent_a` | `equivalent_b` |
| ndcg@10 | `equivalent_a` | `semantic` |
| ndcg@10 | `equivalent_a` | `trial_base` |
| ndcg@10 | `equivalent_a` | `trial_plus` |
| ndcg@10 | `equivalent_b` | `semantic` |
| ndcg@10 | `equivalent_b` | `trial_base` |
| ndcg@10 | `equivalent_b` | `trial_plus` |
| ndcg@10 | `semantic` | `trial_base` |
| ndcg@10 | `semantic` | `trial_plus` |
| ndcg@10 | `trial_base` | `trial_plus` |
| map@10 | `equivalent_a` | `equivalent_b` |
| map@10 | `equivalent_a` | `semantic` |
| map@10 | `equivalent_a` | `trial_base` |
| map@10 | `equivalent_a` | `trial_plus` |
| map@10 | `equivalent_b` | `semantic` |
| map@10 | `equivalent_b` | `trial_base` |
| map@10 | `equivalent_b` | `trial_plus` |
| map@10 | `semantic` | `trial_base` |
| map@10 | `semantic` | `trial_plus` |
| map@10 | `trial_base` | `trial_plus` |

## 独立指标实现校验

- 对比项数: `2268`；不一致项: `0`；最大绝对差: `4.4408920985e-16`；容差: `1e-09`。
- 主实现与参考实现路径: primary: scalar Python loop path; reference: independent NumPy-vectorised path。
- 明细文件: `metric_self_check.csv`。

## 可复现性

- 所有重采样均由配置种子与分层 ID 派生独立 PCG64 流，无进程级全局随机状态。
- 重采样索引与指纹见 `bootstrap_indices.json`；同配置重跑会生成相同的索引、区间和 p 值。

- `assembly::easy`: `316be07f2c13e196917929a20ba7eb3825180140ddd9deec658b0fd46b215ede`
- `assembly::hard`: `7c89ea8d908cc3a5e2d88abce1d5f0342485e116b67831f5c9af1d0a3333e6af`
- `assembly::medium`: `a42a98b0d5a375d1a85109bf6e316b218d3a81a8c86c6cc15edbd986d132d79c`
- `handover::easy`: `ca93cdd1b23e525843b771809329b191f379181c9e1aeffd7d17445db139cd05`
- `handover::hard`: `4df293daaa95287f84b8c1bbb7510b45abb919f15e37536e8677f5e26519f161`
- `handover::medium`: `e87e9ded3e55619ba35a6e0b87ec78741af7c199330a66e028ff744b6440a459`
- `pick_place::easy`: `2818989f2ed8809badfa8dca0cfbf1b439b85e7e29f5bb6492dc751f20ae0475`
- `pick_place::hard`: `f6723d110de9a987cfac9c052f59bb6959031a9b173647ecfd071e295bf23dab`
- `pick_place::medium`: `f9eb5599ad5043cc7546b1628ab98cbb6bcc422785b89473d1a6bc7fed1976fa`

## 内嵌真值验收

- 状态: `pass`；检查项: `12`；失败项: `0`。
- [PASS] `reference_metrics_match`
- [PASS] `deterministic_rerun`
- [PASS] `intended_gain_overall:changed_rankings`
- [PASS] `intended_gain_overall:ndcg@10`
- [PASS] `intended_gain_overall:map@10`
- [PASS] `intended_gain_target_layer:changed_rankings`
- [PASS] `intended_gain_target_layer:ndcg@10`
- [PASS] `intended_gain_target_layer:map@10`
- [PASS] `same_distribution_overall:changed_rankings`
- [PASS] `same_distribution_overall:ndcg@10`
- [PASS] `same_distribution_overall:map@10`
- [PASS] `same_distribution_no_false_positive_any_scope`

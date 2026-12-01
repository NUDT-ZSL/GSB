# 水表读数多列统计与分区裁剪分析报告

- 种子: `42`；读数行数: 21600；查询数: 24
- 强相关阈值: `0.6`；强相关列对: `household_code__meter_id`(0.99861), `household_code__batch_no`(0.871693), `meter_id__batch_no`(0.869613)
- 偏差阈值: `0.25`

## 第一轮（v1 粗桶+预算合并统计）对账
- 超限查询数: 10；最大相对偏差: 0.6809；平均: 0.2587
- 裁剪错位查询数: 13
- 分区槽位：单列裁剪合计 104，多列统计 96，真实 56
- 超限标识: Q002, Q004, Q008, Q009, Q014, Q015, Q017, Q020, Q021, Q023

## 选择性重建后（受影响列对 v2 细桶精确统计）
- 重建列对: household_code__batch_no v1->v2
- 保留不变列对: household_code__meter_id v1, meter_id__batch_no v1
- 首个由超限转为未超限: `Q002`
- 恢复查询数: 8；仍超限数: 2 (Q017, Q023)
- 最大相对偏差: 0.6809 -> 0.7045；平均: 0.2587 -> 0.1150
- 裁剪错位查询数: 13 -> 0
- 分区槽位（重建后）：多列统计合计 56，真实 56（单列裁剪合计 104）
- 列对(H×B)选择率最大相对偏差: 0.6667 -> 0.000000（重建后全部查询列对精确）

## 残余超限归因
- `Q017` (inspection_broad): 端到端偏差 0.548，列对偏差 0.0；归因: pair_stats_exact_residual_from_inspection_predicate
- `Q023` (inspection_broad): 端到端偏差 0.704，列对偏差 0.0；归因: pair_stats_exact_residual_from_inspection_predicate

## 独立核算
- 复算一致: 24/24；不一致项: 0
- 核算对象: `ST-household_code__batch_no-v2`

## 快照
- 快照文件: `snapshots/snapshot.json`（临时文件 + os.replace 整体替换）
- 本次替换识别版本变化: household_code__batch_no v1->v2

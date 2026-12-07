# 索道编排内核验收报告

- 总体结论: **PASS** (16/16 项检查通过)
- 固定种子: `20261208`
- 选定切分粒度: `tp_size=2` (通信轮次预算 `80` round slots/step)
- 分片总数: `30`; 参考计算器逐样本核对: `0 分歧`

## 检查项

| 检查 | 结果 | 细节 |
| --- | --- | --- |
| run_manifest_exists | ✅ | /home/liang/feedback/uid42a8691e-default-1086/outputs/run_manifest.json |
| generated_inputs_sha256 | ✅ | params.json:ok; nodes.json:ok; nodes_recovery.json:ok; shard_config.json:ok; shard_config_invalid.json:ok; terminal_event_stream.json:ok; backfill_fragments.... |
| chosen_shard_config_valid | ✅ | offenders=0 |
| invalid_config_rejected_with_business_codes | ✅ | primary=E_SHARD_INDEX_NOT_CLOSED codes=['E_PLACEMENT_MISSING', 'E_SHARD_INDEX_NOT_CLOSED', 'E_SHARD_RANGE_OUT_OF_BOUNDS', 'E_SHARD_TP_SIZE_MISMATCH'] offende... |
| shard_mapping_30_and_geometry_closed | ✅ | shard_count=30 |
| granularity_choice_within_round_budget | ✅ | selected_tp=2 budget=80 slots=[30, 60, 120] |
| comm_plan_pairs_groups_and_metrics | ✅ | edges_nodes=6 reduce_groups=10 slots=60 |
| reference_calculator_per_sample_match | ✅ | compared=144 matched=144 categories={} |
| reference_shard_intervals_match | ✅ | shards=30 |
| divergence_detector_catches_injected_faults | ✅ | {"injected_step_mismatch": "STEP_ASSIGNMENT_MISMATCH", "injected_order_mismatch": "ORDER_MISMATCH", "injected_duplicate_step": "STEP_ASSIGNMENT_MISMATCH"} |
| consumption_ledger_144_unique_bindings | ✅ | rows=144 unique=144 |
| case_mid_accumulation_bound_audit_alignment | ✅ | global_step_lb=1 max_diff=0.0 audit_resumable=30 |
| mid_case_checkpoint_files_on_disk | ✅ | emergency=30 durable_versioned=90 |
| case_backfill_cross_step_no_duplicate | ✅ | BF-CROSS steps=[0, 1] conflicting_refusals=18/18 alignment=True |
| case_node_migration_selective_reload_alignment | ✅ | reloads=10 max_diff=0.0 p02_migrated=5 p03_migrated=5 spare_placements=10 |
| case_checkpoint_audit_flags_bad_shards | ✅ | non_resumable=4 flagged={'head.cls.weight.tp0.dp2': {'E_CHECKPOINT_CHECKSUM_MISMATCH'}, 'temporal.gru.weight_ih.tp1.dp0': {'E_CHECKPOINT_GROUP_MEMBERS_MISSIN... |

## 验收案例

| 案例 | 关键结果 |
| --- | --- |
| `mid_accumulation` | 续训全局步下界=1（不回退已提交步0）；恢复后状态对齐=True；紧急检查点可续训=True |
| `backfill_cross_step` | BF-CROSS 跨越 optimizer 步 [0, 1]；补传重投去重=True；状态对齐=True |
| `node_migration` | 两次抢占共迁移重载 10 个分片；恢复可行=True；状态对齐=True |
| `checkpoint_audit` | 健康检查点全部可续训；篡改/缺失/位点错乱分片全部按业务码标记；期望命中=True |

## 产物索引

- 生成输入: `outputs/generated/`（事件流、补传片段、抢占序列、参数、台账、分片配置）
- 规划产物: `outputs/kernel/`（分片映射、通信计划、粒度评估、重排计划、账本、参考核对）
- 案例产物: `outputs/cases/<case>/`（下界、检查点、审计、恢复计划、重算闭包、对齐报告）
- 机读报告: `outputs/verification_report.json`


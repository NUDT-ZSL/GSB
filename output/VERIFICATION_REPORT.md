# 预取与通信重叠内核 — 验收核对报告

- 总体结论：**全部通过**（26/26 项检查通过）
- 核对时间基准：虚拟微秒（确定性，无墙钟随机）

## 检查项

| 检查 ID | 检查内容 | 结果 | 关键明细 |
| --- | --- | --- | --- |
| `GEN_REPRO` | 生成器同种子逐字节复现 | PASS | {"compared_files": 27, "mismatch_count": 0} |
| `SEQ_normal` | normal 消费序列不重复不跳过且与清单一致 | PASS | {"samples": 48, "steps": 12} |
| `COMM_normal` | normal 桶通信均在就绪后调度且重叠账目合法 | PASS | {"mean_overlap_ratio": 0.9324786324786324, "steps": 12} |
| `MEM_normal` | normal 已分配字节未突破内存预算 | PASS | {"budget_bytes": 4194304, "max_allocated_bytes": 90112, "never_exceed_budget": true} |
| `BP_LEDGER_normal` | normal 背压时刻/水位/恢复独立复算一致 | PASS | {"invariant_violations": [], "ledger_states": 467, "memory_resume_bytes": 2097152, "pause_checks": [{"bytes_match": true, "clear_time_matches_resume": true, "duration_match": true, "first_clear_t_us": 82000, "ledger_bytes_at_pause": 8192... |
| `SEQ_tiny_memory` | tiny_memory 消费序列不重复不跳过且与清单一致 | PASS | {"samples": 24, "steps": 6} |
| `COMM_tiny_memory` | tiny_memory 桶通信均在就绪后调度且重叠账目合法 | PASS | {"mean_overlap_ratio": 1.0, "steps": 6} |
| `MEM_tiny_memory` | tiny_memory 已分配字节未突破内存预算 | PASS | {"budget_bytes": 24576, "max_allocated_bytes": 24576, "never_exceed_budget": true} |
| `BP_LEDGER_tiny_memory` | tiny_memory 背压时刻/水位/恢复独立复算一致 | PASS | {"invariant_violations": [], "ledger_states": 240, "memory_resume_bytes": 12288, "pause_checks": [{"bytes_match": true, "clear_time_matches_resume": true, "duration_match": true, "first_clear_t_us": 34500, "ledger_bytes_at_pause": 24576,... |
| `SEQ_empty_queue` | empty_queue 消费序列不重复不跳过且与清单一致 | PASS | {"samples": 32, "steps": 8} |
| `COMM_empty_queue` | empty_queue 桶通信均在就绪后调度且重叠账目合法 | PASS | {"mean_overlap_ratio": 1.0, "steps": 8} |
| `MEM_empty_queue` | empty_queue 已分配字节未突破内存预算 | PASS | {"budget_bytes": 67108864, "max_allocated_bytes": 8192, "never_exceed_budget": true} |
| `BP_LEDGER_empty_queue` | empty_queue 背压时刻/水位/恢复独立复算一致 | PASS | {"invariant_violations": [], "ledger_states": 306, "memory_resume_bytes": 33554432, "pause_checks": [], "pause_count": 0, "queue_low_watermarks": {"io_l0": 1, "ready_l1": 2}} |
| `SEQ_interrupt_mid_accum` | interrupt_mid_accum 消费序列不重复不跳过且与清单一致 | PASS | {"samples": 32, "steps": 8} |
| `COMM_interrupt_mid_accum` | interrupt_mid_accum 桶通信均在就绪后调度且重叠账目合法 | PASS | {"mean_overlap_ratio": 0.9358333333333333, "steps": 8} |
| `MEM_interrupt_mid_accum` | interrupt_mid_accum 已分配字节未突破内存预算 | PASS | {"budget_bytes": 16777216, "max_allocated_bytes": 40960, "never_exceed_budget": true} |
| `BP_LEDGER_interrupt_mid_accum` | interrupt_mid_accum 背压时刻/水位/恢复独立复算一致 | PASS | {"invariant_violations": [], "ledger_states": 311, "memory_resume_bytes": 8388608, "pause_checks": [{"bytes_match": true, "clear_time_matches_resume": true, "duration_match": true, "first_clear_t_us": 47296, "ledger_bytes_at_pause": 3686... |
| `ATTR_COMM` | 常规节奏产出通信未重叠归因步骤 | PASS | {"step_numbers": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]} |
| `EMPTY_QUEUE` | 连续空队列分支：起步零水位且归因队列不足 | PASS | {"queue_insufficient_steps": [1, 2, 3, 4, 5, 6, 7, 8], "zero_water_start_steps": [1, 2, 3, 4, 5, 6, 7, 8]} |
| `TINY_MEM` | 极小预算触发 MEM_BUDGET 背压并产出背压归因 | PASS | {"backpressure_cause_steps": [1, 2, 3, 4, 5], "first_mem_pause": {"bytes": 24576, "pause_t_us": 2500, "position": {"consume_cursor": 0, "last_consumed_sample_id": null, "next_consume_order_index": 0, "reader_next_order_index": 6}, "water... |
| `RESUME` | 中断续训序列与桶通信顺序和不中断运行逐桶一致 | PASS | {"bucket_comm_order_match": true, "consumed_sequence_match": true, "interrupt_point": {"kind": "BUCKET_READY", "payload": {"bucket_id": "grad_bucket_1", "step": 1}, "t_us": 76046}, "merged_step_indices": [0, 1, 2, 3, 4, 5, 6, 7], "sequen... |
| `REPLAY_normal` | normal 固定输入重放事件逐训练步一致 | PASS | {"event_type": null, "record_field": null, "step_no": null} |
| `REPLAY_tiny_memory` | tiny_memory 固定输入重放事件逐训练步一致 | PASS | {"event_type": null, "record_field": null, "step_no": null} |
| `REPLAY_empty_queue` | empty_queue 固定输入重放事件逐训练步一致 | PASS | {"event_type": null, "record_field": null, "step_no": null} |
| `REPLAY_interrupt_mid_accum` | interrupt_mid_accum 固定输入重放事件逐训练步一致 | PASS | {"event_type": null, "record_field": null, "step_no": null} |
| `CKPT_REFUSAL` | 检查点缺失/不匹配均返回明确业务码并拒绝续训 | PASS | {"cases": [{"case": "检查点文件缺失", "expected": "CKPT_NOT_FOUND", "observed": "CKPT_NOT_FOUND", "passed": true}, {"case": "检查点 JSON 损坏", "expected": "CKPT_BAD_JSON", "observed": "CKPT_BAD_JSON", "passed": true}, {"case": "schema 版本不兼容", "expe... |

## 逐场景瓶颈归因（训练步编号从 1 开始）

### 场景 `normal`

- 种子 `1116290122`，训练步 12，样本 48，平均预取命中率 `0.9167`，平均通信重叠占比 `0.9325`
- 队列不足步骤：[1]
- 背压未及时恢复步骤：[]
- 通信未重叠步骤：[2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
- 背压记录：
  - `bp_pause_001` 暂停 t=51200us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=4 恢复 t=82000us 暂停时长=30800us
  - `bp_pause_002` 暂停 t=98200us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=8 恢复 t=145260us 暂停时长=47060us
  - `bp_pause_003` 暂停 t=161260us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=12 恢复 t=210980us 暂停时长=49720us
  - `bp_pause_004` 暂停 t=226980us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=16 恢复 t=272760us 暂停时长=45780us
  - `bp_pause_005` 暂停 t=288960us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=20 恢复 t=337000us 暂停时长=48040us
  - `bp_pause_006` 暂停 t=353000us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=24 恢复 t=398800us 暂停时长=45800us
  - `bp_pause_007` 暂停 t=414800us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=28 恢复 t=461560us 暂停时长=46760us
  - `bp_pause_008` 暂停 t=477760us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=32 恢复 t=526780us 暂停时长=49020us
  - `bp_pause_009` 暂停 t=542780us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=36 恢复 t=589560us 暂停时长=46780us
  - `bp_pause_010` 暂停 t=605560us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 6} 字节=81920 消费位点=40 恢复 t=653300us 暂停时长=47740us

### 场景 `tiny_memory`

- 种子 `1116385150`，训练步 6，样本 24，平均预取命中率 `0.4167`，平均通信重叠占比 `1.0000`
- 队列不足步骤：[6]
- 背压未及时恢复步骤：[1, 2, 3, 4, 5]
- 通信未重叠步骤：[]
- 背压记录：
  - `bp_pause_001` 暂停 t=2500us 依据=[MEM_BUDGET] 水位={'io_l0': 5, 'ready_l1': 0} 字节=24576 消费位点=0 恢复 t=34500us 暂停时长=32000us
  - `bp_pause_002` 暂停 t=36200us 依据=[MEM_BUDGET] 水位={'io_l0': 3, 'ready_l1': 2} 字节=24576 消费位点=4 恢复 t=66400us 暂停时长=30200us
  - `bp_pause_003` 暂停 t=68000us 依据=[MEM_BUDGET] 水位={'io_l0': 3, 'ready_l1': 2} 字节=24576 消费位点=8 恢复 t=100800us 暂停时长=32800us
  - `bp_pause_004` 暂停 t=102500us 依据=[MEM_BUDGET] 水位={'io_l0': 3, 'ready_l1': 2} 字节=24576 消费位点=12 恢复 t=131200us 暂停时长=28700us
  - `bp_pause_005` 暂停 t=132800us 依据=[MEM_BUDGET] 水位={'io_l0': 3, 'ready_l1': 2} 字节=24576 消费位点=16 恢复 t=164100us 暂停时长=31300us

### 场景 `empty_queue`

- 种子 `1116496016`，训练步 8，样本 32，平均预取命中率 `0.0000`，平均通信重叠占比 `1.0000`
- 队列不足步骤：[1, 2, 3, 4, 5, 6, 7, 8]
- 背压未及时恢复步骤：[]
- 通信未重叠步骤：[]

### 场景 `interrupt_mid_accum`

- 种子 `1116606882`，训练步 8，样本 32，平均预取命中率 `0.8750`，平均通信重叠占比 `0.9358`
- 队列不足步骤：[1]
- 背压未及时恢复步骤：[]
- 通信未重叠步骤：[2, 3, 4, 5, 6, 7, 8]
- 背压记录：
  - `bp_pause_001` 暂停 t=23500us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 5} 字节=36864 消费位点=4 恢复 t=47296us 暂停时长=23796us
  - `bp_pause_002` 暂停 t=55396us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 5} 字节=36864 消费位点=8 恢复 t=86250us 暂停时长=30854us
  - `bp_pause_003` 暂停 t=94550us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 5} 字节=36864 消费位点=12 恢复 t=127662us 暂停时长=33112us
  - `bp_pause_004` 暂停 t=135762us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 5} 字节=36864 消费位点=16 恢复 t=165137us 暂停时长=29375us
  - `bp_pause_005` 暂停 t=173437us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 5} 字节=36864 消费位点=20 恢复 t=205070us 暂停时长=31633us
  - `bp_pause_006` 暂停 t=213170us 依据=[WATER_HIGH:ready_l1] 水位={'io_l0': 0, 'ready_l1': 5} 字节=36864 消费位点=24 恢复 t=242566us 暂停时长=29396us

## 复现方式

```bash
bash run/run_all.sh
```

生成器逐字节复现、重放逐训练步比对、中断续训序列核对与检查点业务码拒绝测试
的机器可读结果分别见 `generator_byte_repro.json`、`*_replay/replay_comparison.json`、
`interrupt_mid_accum/resume_consistency.json` 与 `checkpoint_refusal_tests.json`。

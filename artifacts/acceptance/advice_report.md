# 下一次集中到港整形建议账目

- 运行 ID：`ACCEPTANCE-RUN`；守恒：`True`；峰值队列：`13`（入队原始峰值 `13`）。

## 舱位与优先级统计

| 舱位 | 优先级 | 总数 | 发送 | 丢弃率 | 超时率 | 平均排队(s) | 最大排队(s) | 峰值队列 | 依据窗口 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| C01 一号冷冻牛肉舱 | HIGH | 8 | 8 | 0.000000 | 0.000000 | 0.062 | 0.500 | 1 | W01,W02,W03,W04 |
| C01 一号冷冻牛肉舱 | LOW | 8 | 3 | 0.500000 | 0.125000 | 2.388 | 4.600 | 2 | W01,W02,W03,W04 |
| C01 一号冷冻牛肉舱 | MEDIUM | 6 | 6 | 0.000000 | 0.000000 | 1.083 | 2.000 | 2 | W01,W02,W03 |
| C02 二号冷冻海鲜舱 | HIGH | 7 | 7 | 0.000000 | 0.000000 | 0.214 | 1.000 | 1 | W01,W02,W03,W04 |
| C02 二号冷冻海鲜舱 | LOW | 6 | 2 | 0.500000 | 0.166667 | 1.450 | 4.700 | 2 | W01,W02,W03 |
| C02 二号冷冻海鲜舱 | MEDIUM | 5 | 5 | 0.000000 | 0.000000 | 1.000 | 3.000 | 1 | W01,W02,W03 |
| C03 三号冷藏水果舱 | HIGH | 1 | 1 | 0.000000 | 0.000000 | 0.500 | 0.500 | 1 | W02 |
| C03 三号冷藏水果舱 | LOW | 7 | 3 | 0.428571 | 0.142857 | 1.400 | 4.800 | 2 | W01,W02,W03 |
| C03 三号冷藏水果舱 | MEDIUM | 7 | 7 | 0.000000 | 0.000000 | 1.071 | 4.000 | 2 | W01,W02,W03,W04 |
| C04 四号乳品冷藏舱 | HIGH | 4 | 4 | 0.000000 | 0.000000 | 0.500 | 1.500 | 1 | W01,W02 |
| C04 四号乳品冷藏舱 | LOW | 6 | 0 | 0.833333 | 0.166667 | 1.150 | 4.900 | 2 | W01,W02,W03 |
| C04 四号乳品冷藏舱 | MEDIUM | 6 | 6 | 0.000000 | 0.000000 | 1.083 | 2.000 | 1 | W01,W02,W03,W04 |
| C05 五号即食冷链舱 | HIGH | 2 | 2 | 0.000000 | 0.000000 | 0.500 | 1.000 | 1 | W01,W02 |
| C05 五号即食冷链舱 | LOW | 7 | 3 | 0.571429 | 0.000000 | 1.429 | 4.000 | 2 | W01,W02,W03,W04 |
| C05 五号即食冷链舱 | MEDIUM | 6 | 6 | 0.000000 | 0.000000 | 1.000 | 2.000 | 1 | W01,W02,W03 |

## 参数调整建议

### REC-QUEUE-CAPACITY-01 `queue_capacity` 12 → `22`
- 行动：下一次集中到港前将限速队列上限调大，并按舱位设置可观测队列水位告警。
- 依据舱位：C01, C02, C03, C04, C05；依据窗口：W01, W02, W03
- 账目依据：`{'capacity_trigger_count': 14, 'queue_full_drop_count': 14, 'global_peak_queue_length': 13, 'peak_raw_queue_length_before_eviction': 13, 'max_post_group_queue_length': 8, 'max_queue_after_enforcement': 12, 'max_same_time_arrival': 20, 'trigger_sequence_nos': [113, 114, 115, 116, 117, 118, 119, 120, 413, 414, 415, 416, 813, 814], 'drop_ids': ['DROP-0001', 'DROP-0002', 'DROP-0003', 'DROP-0004', 'DROP-0005', 'DROP-0006', 'DROP-0007', 'DROP-0008', 'DROP-0011', 'DROP-0012', 'DROP-0013', 'DROP-0014', 'DROP-0018', 'DROP-0019']}`
- 理由：本次在 14 次入队触发上限，并产生 14 条 queue_full 丢弃；最大同刻到达 20 条，容量裁决后队列峰值 12，建议上限取 22，覆盖整批突发并为优先级重排保留余量。

### REC-BURST-CAPACITY-01 `burst_capacity` 6.000 → `21.0`
- 行动：将初始突发容量提高到建议值，同时把同一时刻到港事件按 0.5–1 秒粒度打散；若窗口仍越界，应在合同允许范围内提高补充速率或提前开始整形。
- 依据舱位：C01, C02, C03, C04, C05；依据窗口：W01, W02, W03
- 账目依据：`{'token_insufficient_drop_count': 5, 'token_drop_ids': ['DROP-0009', 'DROP-0010', 'DROP-0015', 'DROP-0016', 'DROP-0017'], 'max_arrival_group_size': 20, 'max_post_group_queue_length': 8, 'over_window_ids': ['W01', 'W02', 'W03'], 'over_window_token_consumed': {'W01': '21.000', 'W02': '22.000', 'W03': '11.000'}, 'over_window_excess_tokens': {'W01': '1.000000', 'W02': '2.000000', 'W03': '1.000000'}}`
- 理由：突发组最大同刻到达 20 条，组后队列峰值 8；令牌不足丢弃 5 条，越界窗口 ['W01', 'W02', 'W03']。建议突发容量至少覆盖组后待整形量并加 1 个令牌余量，取值 21.0。

### REC-AGING-PRIORITY-01 `priority_aging_and_timeout` static_priority_order → `low_priority_age_boost_and_shorter_freshness`
- 行动：对低优先级但采集时刻最早的事件增加老化提权；超时事件立即转人工补录，不要继续占用队列和令牌。
- 依据舱位：C01, C02, C03, C04；依据窗口：W01, W02, W03, W04
- 账目依据：`{'timeout_count': 4, 'timeout_ids': ['TO-0001', 'TO-0002', 'TO-0003', 'TO-0004'], 'timeout_sequence_nos': [811, 812, 813, 814], 'groups': [{'cabin_id': 'C01', 'priority': 'LOW', 'timeout_rate': '0.125000', 'average_queue_wait_seconds': '2.388', 'max_queue_wait_seconds': '4.600', 'affected_window_ids': ['W01', 'W02', 'W03', 'W04']}, {'cabin_id': 'C02', 'priority': 'LOW', 'timeout_rate': '0.166667', 'average_queue_wait_seconds': '1.450', 'max_queue_wait_seconds': '4.700', 'affected_window_ids': ['W01', 'W02', 'W03']}, {'cabin_id': 'C03', 'priority': 'LOW', 'timeout_rate': '0.142857', 'average_queue_wait_seconds': '1.400', 'max_queue_wait_seconds': '4.800', 'affected_window_ids': ['W01', 'W02', 'W03']}, {'cabin_id': 'C04', 'priority': 'LOW', 'timeout_rate': '0.166667', 'average_queue_wait_seconds': '1.150', 'max_queue_wait_seconds': '4.900', 'affected_window_ids': ['W01', 'W02', 'W03']}]}`
- 理由：超时与长等待集中在下列舱位/优先级组，扩容队列会延长旧事件等待，必须配合老化和超时转出。

## 越界窗口打散建议

- `W01` 均值 2.1/s vs 合同 2.000/s，超 1.000000 tokens；成因序号 1,2,3,101,102,103,104,105,106,107,108,109,110,120,201,202,203,204,205,207,208；建议额外打散 0.5s。
- `W02` 均值 2.2/s vs 合同 2.000/s，超 2.000000 tokens；成因序号 301,302,303,304,401,402,403,404,405,406,412,413,501,502,503,415,601,602,603,604,701,702；建议额外打散 1.0s。
- `W03` 均值 1.1/s vs 合同 1.000/s，超 1.000000 tokens；成因序号 801,802,803,804,805,806,807,808,1001,1002,1003；建议额外打散 0.5s。

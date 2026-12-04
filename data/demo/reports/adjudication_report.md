# 标记点轨迹链路离线裁决报告

## 运行参数

| 参数 | 值 |
| --- | --- |
| 固定种子 seed | 20261205 |
| 事件数 / 设备数 / 链路段数 | 60 / 5 / 2 |
| 推进终点 t(ms) | 6194 |
| RTO 初值/最小/最大(ms) | 24 / 20 / 2000 |
| 退避倍数 / 快速重传阈值 / 最大重传 | 2.0 / 3 / 4 |
| 丢包率 / 乱序深度 / 确认丢失率 / 重组窗口 | 0.12 / 4 / 0.1 / 4 |

## 总览

| 指标 | 数值 |
| --- | --- |
| 首次发送事件 | 60 |
| 实际唯一交付事件 | 48 |
| 最终缺失事件 | 12 |
| 重复到达记录（接收端均去重） | 5 |
| 越界丢弃记录 | 1 |
| 发送尝试总数（含重传） | 119 |
| 重传记录总数 | 59 |
| 快速重传 / 超时重传 | 1 / 58 |
| 超时事件 / 放弃段 | 70 / 12 |
| 确认报文 / RTO 变化记录 | 51 / 121 |
| 首次载荷字节 / 重传载荷字节 | 19098 / 19097 |
| 总发送载荷字节 / 唯一交付载荷字节 | 38195 / 15076 |
| 载荷有效率（交付/总发送） | 0.3947 |
| 重传字节相对首次载荷开销 | 99.99% |

## 关键分支逐段裁决

| 事件 | 设备/序号 | 段 | 场景 | 状态 | 触发依据 | 重传次数 | 超时 | 快重传 | 重复到达 | 越界 | 交付时刻 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EVT-0001 | DEV-RTO#1 | SEG-LOOP-A | rto_short | acked | timeout_retransmit | 1 | 1 | 0 | 1 | 0 | 31 |
| EVT-0002 | DEV-ACK#1 | SEG-LOOP-A | ack_loss | acked | timeout_retransmit | 1 | 1 | 0 | 1 | 0 | 1008 |
| EVT-0014 | DEV-LOSS#1 | SEG-LOOP-B | consecutive_loss_recovered | acked | timeout_retransmit | 3 | 3 | 0 | 0 | 0 | 2176 |
| EVT-0026 | DEV-REORD#1 | SEG-LOOP-B | reorder_block | acked | fast_retransmit | 1 | 0 | 1 | 1 | 0 | 3021 |
| EVT-0027 | DEV-REORD#2 | SEG-LOOP-B | reorder_block | acked | no_retransmission | 0 | 0 | 0 | 0 | 0 | 3021 |
| EVT-0028 | DEV-REORD#3 | SEG-LOOP-B | reorder_block | acked | no_retransmission | 0 | 0 | 0 | 0 | 0 | 3021 |
| EVT-0029 | DEV-REORD#4 | SEG-LOOP-B | reorder_block | acked | no_retransmission | 0 | 0 | 0 | 0 | 0 | 3021 |
| EVT-0030 | DEV-REORD#5 | SEG-LOOP-B | reorder_block | acked | timeout_retransmit | 1 | 1 | 0 | 0 | 1 | 3043 |
| EVT-0031 | DEV-REORD#6 | SEG-LOOP-B | reorder_block | acked | timeout_retransmit | 1 | 1 | 0 | 1 | 0 | 3043 |
| EVT-0043 | DEV-DEAD#1 | SEG-LOOP-A | loss_abandoned | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0050 | DEV-DEAD#2 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0051 | DEV-DEAD#3 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0052 | DEV-DEAD#4 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0053 | DEV-DEAD#5 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0054 | DEV-DEAD#6 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0055 | DEV-DEAD#7 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0056 | DEV-DEAD#8 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0057 | DEV-DEAD#9 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0058 | DEV-DEAD#10 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0059 | DEV-DEAD#11 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |
| EVT-0060 | DEV-DEAD#12 | SEG-LOOP-A | persistent_loss | abandoned | abandoned | 4 | 4 | 0 | 0 | 0 |  |

## 重传触发记录

| 重传ID | 事件 | 设备/序号 | 时刻(ms) | 依据 | 触发原因 | 重复确认原因 | 触发时RTO(ms) | 退避后RTO(ms) | 上一尝试线索 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RET-00001 | EVT-0001 | DEV-RTO#1 | 24 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | rto_shorter_than_planned_round_trip |
| RET-00002 | EVT-0002 | DEV-ACK#1 | 1024 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | ack_injected_loss |
| RET-00003 | EVT-0014 | DEV-LOSS#1 | 2024 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00004 | EVT-0014 | DEV-LOSS#1 | 2072 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00005 | EVT-0014 | DEV-LOSS#1 | 2168 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00006 | EVT-0026 | DEV-REORD#1 | 3018 | fast_retransmit | duplicate_ack_threshold_reached | out_of_order_gap | 24 | — | 乱序缺口产生重复确认，阈值先于 RTO 超时达成 |
| RET-00007 | EVT-0030 | DEV-REORD#5 | 3040 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | receiver_out_of_window_discard |
| RET-00008 | EVT-0031 | DEV-REORD#6 | 3044 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | delivered_waiting_cumulative_ack |
| RET-00009 | EVT-0032 | DEV-LOSS#2 | 3224 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | delivered_waiting_cumulative_ack |
| RET-00010 | EVT-0042 | DEV-LOSS#12 | 3499 | timeout_retransmit | rto_deadline_expired | none | 49 | 98 | true_data_loss |
| RET-00011 | EVT-0043 | DEV-DEAD#1 | 4024 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00012 | EVT-0043 | DEV-DEAD#1 | 4072 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00013 | EVT-0043 | DEV-DEAD#1 | 4168 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00014 | EVT-0046 | DEV-REORD#9 | 4297 | timeout_retransmit | rto_deadline_expired | none | 47 | 94 | true_data_loss |
| RET-00015 | EVT-0043 | DEV-DEAD#1 | 4360 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00016 | EVT-0050 | DEV-DEAD#2 | 5224 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00017 | EVT-0051 | DEV-DEAD#3 | 5249 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00018 | EVT-0050 | DEV-DEAD#2 | 5272 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00019 | EVT-0052 | DEV-DEAD#4 | 5274 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00020 | EVT-0051 | DEV-DEAD#3 | 5297 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00021 | EVT-0053 | DEV-DEAD#5 | 5299 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00022 | EVT-0052 | DEV-DEAD#4 | 5322 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00023 | EVT-0054 | DEV-DEAD#6 | 5324 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00024 | EVT-0053 | DEV-DEAD#5 | 5347 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00025 | EVT-0055 | DEV-DEAD#7 | 5349 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00026 | EVT-0050 | DEV-DEAD#2 | 5368 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00027 | EVT-0054 | DEV-DEAD#6 | 5372 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00028 | EVT-0056 | DEV-DEAD#8 | 5374 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00029 | EVT-0051 | DEV-DEAD#3 | 5393 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00030 | EVT-0055 | DEV-DEAD#7 | 5397 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00031 | EVT-0057 | DEV-DEAD#9 | 5399 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00032 | EVT-0052 | DEV-DEAD#4 | 5418 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00033 | EVT-0056 | DEV-DEAD#8 | 5422 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00034 | EVT-0058 | DEV-DEAD#10 | 5424 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00035 | EVT-0053 | DEV-DEAD#5 | 5443 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00036 | EVT-0057 | DEV-DEAD#9 | 5447 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00037 | EVT-0059 | DEV-DEAD#11 | 5449 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00038 | EVT-0054 | DEV-DEAD#6 | 5468 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00039 | EVT-0058 | DEV-DEAD#10 | 5472 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00040 | EVT-0060 | DEV-DEAD#12 | 5474 | timeout_retransmit | rto_deadline_expired | none | 24 | 48 | true_data_loss |
| RET-00041 | EVT-0055 | DEV-DEAD#7 | 5493 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00042 | EVT-0059 | DEV-DEAD#11 | 5497 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00043 | EVT-0056 | DEV-DEAD#8 | 5518 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00044 | EVT-0060 | DEV-DEAD#12 | 5522 | timeout_retransmit | rto_deadline_expired | none | 48 | 96 | true_data_loss |
| RET-00045 | EVT-0057 | DEV-DEAD#9 | 5543 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00046 | EVT-0050 | DEV-DEAD#2 | 5560 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00047 | EVT-0058 | DEV-DEAD#10 | 5568 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00048 | EVT-0051 | DEV-DEAD#3 | 5585 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00049 | EVT-0059 | DEV-DEAD#11 | 5593 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00050 | EVT-0052 | DEV-DEAD#4 | 5610 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00051 | EVT-0060 | DEV-DEAD#12 | 5618 | timeout_retransmit | rto_deadline_expired | none | 96 | 192 | true_data_loss |
| RET-00052 | EVT-0053 | DEV-DEAD#5 | 5635 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00053 | EVT-0054 | DEV-DEAD#6 | 5660 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00054 | EVT-0055 | DEV-DEAD#7 | 5685 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00055 | EVT-0056 | DEV-DEAD#8 | 5710 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00056 | EVT-0057 | DEV-DEAD#9 | 5735 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00057 | EVT-0058 | DEV-DEAD#10 | 5760 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00058 | EVT-0059 | DEV-DEAD#11 | 5785 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |
| RET-00059 | EVT-0060 | DEV-DEAD#12 | 5810 | timeout_retransmit | rto_deadline_expired | none | 192 | 384 | true_data_loss |

## RTO 观测与变化

Karn 算法下，覆盖重传样本的确认只记录排除事件；只有首次发送样本更新 SRTT/RTTVAR。

| RTO记录 | 时刻 | 范围 | 对象 | 前值 | 后值 | 触发 | 样本归属 | RTT样本 | SRTT | RTTVAR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RTO-00001 | 0 | stream | SEG-LOOP-A|DEV-RTO |  | 24 | config_initial | configured_rto_initial |  |  |  |
| RTO-00002 | 24 | segment | EVT-0001 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00003 | 38 | segment | EVT-0001 | 48 | 24 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00004 | 38 | segment | EVT-0001 | 48 | 24 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00005 | 1000 | stream | SEG-LOOP-A|DEV-ACK |  | 24 | config_initial | configured_rto_initial |  |  |  |
| RTO-00006 | 1024 | segment | EVT-0002 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00007 | 1040 | segment | EVT-0002 | 48 | 24 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00008 | 1040 | segment | EVT-0002 | 48 | 24 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00009 | 1220 | stream | SEG-LOOP-A|DEV-RTO | 24 | 60 | ack_rtt_sample | non_retransmission_first_send_sample | 20 | 20.0 | 10.0 |
| RTO-00010 | 1247 | stream | SEG-LOOP-A|DEV-RTO | 60 | 52 | ack_rtt_sample | non_retransmission_first_send_sample | 22 | 20.25 | 8.0 |
| RTO-00011 | 1280 | stream | SEG-LOOP-A|DEV-RTO | 52 | 55 | ack_rtt_sample | non_retransmission_first_send_sample | 30 | 21.469 | 8.438 |
| RTO-00012 | 1309 | stream | SEG-LOOP-A|DEV-RTO | 55 | 61 | ack_rtt_sample | non_retransmission_first_send_sample | 34 | 23.035 | 9.461 |
| RTO-00013 | 1322 | stream | SEG-LOOP-A|DEV-RTO | 61 | 52 | ack_rtt_sample | non_retransmission_first_send_sample | 22 | 22.906 | 7.354 |
| RTO-00014 | 1375 | stream | SEG-LOOP-A|DEV-RTO | 52 | 75 | ack_rtt_sample | non_retransmission_first_send_sample | 50 | 26.293 | 12.289 |
| RTO-00015 | 1375 | stream | SEG-LOOP-A|DEV-RTO | 75 | 64 | ack_rtt_sample | non_retransmission_first_send_sample | 25 | 26.131 | 9.54 |
| RTO-00016 | 1410 | stream | SEG-LOOP-A|DEV-RTO | 64 | 65 | ack_rtt_sample | non_retransmission_first_send_sample | 35 | 27.24 | 9.372 |
| RTO-00017 | 1427 | stream | SEG-LOOP-A|DEV-RTO | 65 | 56 | ack_rtt_sample | non_retransmission_first_send_sample | 27 | 27.21 | 7.089 |
| RTO-00018 | 1446 | stream | SEG-LOOP-A|DEV-RTO | 56 | 54 | ack_rtt_sample | non_retransmission_first_send_sample | 21 | 26.433 | 6.869 |
| RTO-00019 | 1485 | stream | SEG-LOOP-A|DEV-RTO | 54 | 57 | ack_rtt_sample | non_retransmission_first_send_sample | 35 | 27.504 | 7.294 |
| RTO-00020 | 2000 | stream | SEG-LOOP-B|DEV-LOSS |  | 24 | config_initial | configured_rto_initial |  |  |  |
| RTO-00021 | 2024 | segment | EVT-0014 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00022 | 2072 | segment | EVT-0014 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00023 | 2168 | segment | EVT-0014 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00024 | 2184 | segment | EVT-0014 | 192 | 24 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00025 | 2184 | segment | EVT-0014 | 192 | 24 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00026 | 2224 | stream | SEG-LOOP-A|DEV-ACK | 24 | 72 | ack_rtt_sample | non_retransmission_first_send_sample | 24 | 24.0 | 12.0 |
| RTO-00027 | 2249 | stream | SEG-LOOP-A|DEV-ACK | 72 | 60 | ack_rtt_sample | non_retransmission_first_send_sample | 24 | 24.0 | 9.0 |
| RTO-00028 | 2273 | stream | SEG-LOOP-A|DEV-ACK | 60 | 52 | ack_rtt_sample | non_retransmission_first_send_sample | 23 | 23.875 | 7.0 |
| RTO-00029 | 2322 | stream | SEG-LOOP-A|DEV-ACK | 52 | 71 | ack_rtt_sample | non_retransmission_first_send_sample | 47 | 26.766 | 11.031 |
| RTO-00030 | 2322 | stream | SEG-LOOP-A|DEV-ACK | 71 | 64 | ack_rtt_sample | non_retransmission_first_send_sample | 22 | 26.17 | 9.465 |
| RTO-00031 | 2360 | stream | SEG-LOOP-A|DEV-ACK | 64 | 64 | ack_rtt_sample | non_retransmission_first_send_sample | 35 | 27.274 | 9.306 |
| RTO-00032 | 2383 | stream | SEG-LOOP-A|DEV-ACK | 64 | 62 | ack_rtt_sample | non_retransmission_first_send_sample | 33 | 27.989 | 8.411 |
| RTO-00033 | 2395 | stream | SEG-LOOP-A|DEV-ACK | 62 | 60 | ack_rtt_sample | non_retransmission_first_send_sample | 20 | 26.991 | 8.306 |
| RTO-00034 | 2436 | stream | SEG-LOOP-A|DEV-ACK | 60 | 62 | ack_rtt_sample | non_retransmission_first_send_sample | 36 | 28.117 | 8.482 |
| RTO-00035 | 2461 | stream | SEG-LOOP-A|DEV-ACK | 62 | 62 | ack_rtt_sample | non_retransmission_first_send_sample | 36 | 29.102 | 8.332 |
| RTO-00036 | 2467 | stream | SEG-LOOP-A|DEV-ACK | 62 | 65 | ack_rtt_sample | non_retransmission_first_send_sample | 17 | 27.59 | 9.275 |
| RTO-00037 | 3000 | stream | SEG-LOOP-B|DEV-REORD |  | 24 | config_initial | configured_rto_initial |  |  |  |
| RTO-00038 | 3018 | segment | EVT-0026 | 24 | 24 | fast_retransmit_rearm | fast_retransmit_no_backoff_increase |  |  |  |
| RTO-00039 | 3024 | segment | EVT-0026 | 24 | 24 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00040 | 3024 | segment | EVT-0026 | 24 | 24 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00041 | 3024 | stream | SEG-LOOP-B|DEV-REORD | 24 | 60 | ack_rtt_sample | non_retransmission_first_send_sample | 20 | 20.0 | 10.0 |
| RTO-00042 | 3024 | stream | SEG-LOOP-B|DEV-REORD | 60 | 54 | ack_rtt_sample | non_retransmission_first_send_sample | 16 | 19.5 | 8.5 |
| RTO-00043 | 3024 | stream | SEG-LOOP-B|DEV-REORD | 54 | 52 | ack_rtt_sample | non_retransmission_first_send_sample | 12 | 18.562 | 8.25 |
| RTO-00044 | 3040 | segment | EVT-0030 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00045 | 3044 | segment | EVT-0031 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00046 | 3046 | segment | EVT-0030 | 48 | 52 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00047 | 3046 | segment | EVT-0030 | 48 | 52 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00048 | 3046 | segment | EVT-0031 | 48 | 52 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00049 | 3046 | segment | EVT-0031 | 48 | 52 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00050 | 3224 | segment | EVT-0032 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00051 | 3226 | segment | EVT-0032 | 48 | 24 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00052 | 3226 | segment | EVT-0032 | 48 | 24 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00053 | 3249 | stream | SEG-LOOP-B|DEV-LOSS | 24 | 72 | ack_rtt_sample | non_retransmission_first_send_sample | 24 | 24.0 | 12.0 |
| RTO-00054 | 3286 | stream | SEG-LOOP-B|DEV-LOSS | 72 | 74 | ack_rtt_sample | non_retransmission_first_send_sample | 36 | 25.5 | 12.0 |
| RTO-00055 | 3302 | stream | SEG-LOOP-B|DEV-LOSS | 74 | 63 | ack_rtt_sample | non_retransmission_first_send_sample | 27 | 25.688 | 9.375 |
| RTO-00056 | 3321 | stream | SEG-LOOP-B|DEV-LOSS | 63 | 58 | ack_rtt_sample | non_retransmission_first_send_sample | 21 | 25.102 | 8.203 |
| RTO-00057 | 3361 | stream | SEG-LOOP-B|DEV-LOSS | 58 | 62 | ack_rtt_sample | non_retransmission_first_send_sample | 36 | 26.464 | 8.877 |
| RTO-00058 | 3385 | stream | SEG-LOOP-B|DEV-LOSS | 62 | 63 | ack_rtt_sample | non_retransmission_first_send_sample | 35 | 27.531 | 8.792 |
| RTO-00059 | 3404 | stream | SEG-LOOP-B|DEV-LOSS | 63 | 56 | ack_rtt_sample | non_retransmission_first_send_sample | 29 | 27.715 | 6.961 |
| RTO-00060 | 3427 | stream | SEG-LOOP-B|DEV-LOSS | 56 | 49 | ack_rtt_sample | non_retransmission_first_send_sample | 27 | 27.625 | 5.399 |
| RTO-00061 | 3447 | stream | SEG-LOOP-B|DEV-LOSS | 49 | 49 | ack_rtt_sample | non_retransmission_first_send_sample | 22 | 26.922 | 5.456 |
| RTO-00062 | 3499 | segment | EVT-0042 | 49 | 98 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00063 | 3524 | segment | EVT-0042 | 98 | 49 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00064 | 3524 | segment | EVT-0042 | 98 | 49 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00065 | 4000 | stream | SEG-LOOP-A|DEV-DEAD |  | 24 | config_initial | configured_rto_initial |  |  |  |
| RTO-00066 | 4024 | segment | EVT-0043 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00067 | 4072 | segment | EVT-0043 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00068 | 4168 | segment | EVT-0043 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00069 | 4222 | stream | SEG-LOOP-B|DEV-REORD | 52 | 47 | ack_rtt_sample | non_retransmission_first_send_sample | 22 | 18.992 | 7.047 |
| RTO-00070 | 4261 | stream | SEG-LOOP-B|DEV-REORD | 47 | 59 | ack_rtt_sample | non_retransmission_first_send_sample | 36 | 21.118 | 9.537 |
| RTO-00071 | 4297 | segment | EVT-0046 | 47 | 94 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00072 | 4316 | segment | EVT-0046 | 94 | 59 | ack_karn_excluded | retransmitted_segment_karn_skip |  |  |  |
| RTO-00073 | 4316 | segment | EVT-0046 | 94 | 59 | valid_ack_fallback | valid_ack_resets_backoff |  |  |  |
| RTO-00074 | 4316 | stream | SEG-LOOP-B|DEV-REORD | 59 | 72 | ack_rtt_sample | non_retransmission_first_send_sample | 41 | 23.603 | 12.123 |
| RTO-00075 | 4324 | stream | SEG-LOOP-B|DEV-REORD | 72 | 60 | ack_rtt_sample | non_retransmission_first_send_sample | 24 | 23.653 | 9.192 |
| RTO-00076 | 4358 | stream | SEG-LOOP-B|DEV-REORD | 60 | 62 | ack_rtt_sample | non_retransmission_first_send_sample | 33 | 24.821 | 9.23 |
| RTO-00077 | 4360 | segment | EVT-0043 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00078 | 5224 | segment | EVT-0050 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00079 | 5249 | segment | EVT-0051 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00080 | 5272 | segment | EVT-0050 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00081 | 5274 | segment | EVT-0052 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00082 | 5297 | segment | EVT-0051 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00083 | 5299 | segment | EVT-0053 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00084 | 5322 | segment | EVT-0052 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00085 | 5324 | segment | EVT-0054 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00086 | 5347 | segment | EVT-0053 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00087 | 5349 | segment | EVT-0055 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00088 | 5368 | segment | EVT-0050 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00089 | 5372 | segment | EVT-0054 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00090 | 5374 | segment | EVT-0056 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00091 | 5393 | segment | EVT-0051 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00092 | 5397 | segment | EVT-0055 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00093 | 5399 | segment | EVT-0057 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00094 | 5418 | segment | EVT-0052 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00095 | 5422 | segment | EVT-0056 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00096 | 5424 | segment | EVT-0058 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00097 | 5443 | segment | EVT-0053 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00098 | 5447 | segment | EVT-0057 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00099 | 5449 | segment | EVT-0059 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00100 | 5468 | segment | EVT-0054 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00101 | 5472 | segment | EVT-0058 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00102 | 5474 | segment | EVT-0060 | 24 | 48 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00103 | 5493 | segment | EVT-0055 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00104 | 5497 | segment | EVT-0059 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00105 | 5518 | segment | EVT-0056 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00106 | 5522 | segment | EVT-0060 | 48 | 96 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00107 | 5543 | segment | EVT-0057 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00108 | 5560 | segment | EVT-0050 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00109 | 5568 | segment | EVT-0058 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00110 | 5585 | segment | EVT-0051 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00111 | 5593 | segment | EVT-0059 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00112 | 5610 | segment | EVT-0052 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00113 | 5618 | segment | EVT-0060 | 96 | 192 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00114 | 5635 | segment | EVT-0053 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00115 | 5660 | segment | EVT-0054 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00116 | 5685 | segment | EVT-0055 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00117 | 5710 | segment | EVT-0056 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00118 | 5735 | segment | EVT-0057 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00119 | 5760 | segment | EVT-0058 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00120 | 5785 | segment | EVT-0059 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |
| RTO-00121 | 5810 | segment | EVT-0060 | 192 | 384 | timeout_backoff | timeout_exponential_backoff |  |  |  |

## 接收端还原与异常清单

- 唯一还原交付序列：`reports/restored_sequence.csv`，共 48 条。
- 逐条比对：`reports/sequence_comparison.csv`。
- 重复交付清单：`reports/duplicate_delivery_list.csv`，共 5 条。
- 越界记录：`reports/out_of_window_records.csv`，共 1 条。

| 重复ID | 事件 | 设备/序号 | 到达时刻 | 尝试 | 类型 | 接收端下一序号 | 处置 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DUP-00001 | EVT-0001 | DEV-RTO#1 | 34 | 0 | already_delivered | 2 | 去重抑制，台账只写一次 |
| DUP-00002 | EVT-0002 | DEV-ACK#1 | 1032 | 1 | already_delivered | 2 | 去重抑制，台账只写一次 |
| DUP-00003 | EVT-0026 | DEV-REORD#1 | 3030 | 0 | already_delivered | 5 | 去重抑制，台账只写一次 |
| DUP-00004 | EVT-0031 | DEV-REORD#6 | 3047 | 1 | already_delivered | 7 | 去重抑制，台账只写一次 |
| DUP-00005 | EVT-0032 | DEV-LOSS#2 | 3233 | 1 | already_delivered | 3 | 去重抑制，台账只写一次 |

| 越界ID | 事件 | 设备/序号 | 到达时刻 | 窗口[起,止] | 下一序号 | 处置 |
| --- | --- | --- | --- | --- | --- | --- |
| OOW-00001 | EVT-0030 | DEV-REORD#5 | 3019 | [1,4] | 1 | discard_out_of_window |

## 吞吐与有效载荷占比

### 分设备

| 设备 | 事件 | 首传字节 | 重传字节 | 总发送字节 | 交付字节 | 发送吞吐 B/s | 接收交付吞吐 B/s | 有效率 | 重传开销% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DEV-ACK | 12 | 3546 | 152 | 3698 | 3546 | 2550.34 | 2445.52 | 0.9589 | 4.29 |
| DEV-DEAD | 12 | 4022 | 16088 | 20110 | 0 | 11110.5 | 0.0 | 0.0000 | 400.00 |
| DEV-LOSS | 12 | 3752 | 1297 | 5049 | 3752 | 3368.25 | 2808.38 | 0.7431 | 34.57 |
| DEV-REORD | 12 | 4529 | 1489 | 6018 | 4529 | 4541.89 | 3415.54 | 0.7526 | 32.88 |
| DEV-RTO | 12 | 3249 | 71 | 3320 | 3249 | 2289.66 | 2246.89 | 0.9786 | 2.19 |

### 分链路段

| 链路段 | 事件 | 首传字节 | 重传字节 | 总发送字节 | 交付字节 | 发送吞吐 B/s | 接收交付吞吐 B/s | 有效率 | 重传开销% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SEG-LOOP-A | 36 | 10817 | 16311 | 27128 | 6795 | 4669.19 | 2799.75 | 0.2505 | 150.79 |
| SEG-LOOP-B | 24 | 8281 | 2786 | 11067 | 8281 | 4760.0 | 3814.37 | 0.7483 | 33.64 |

- 丢包/重传额外字节：重传载荷 `19097` B；丢失尝试载荷 `21148` B；重复到达载荷 `1553` B；越界丢弃载荷 `418` B。

完整逐行账目见同目录 CSV 与 `verdict.db`；归因结论运行 `attribute` 子命令生成。

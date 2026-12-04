# 链路丢包成因归因与参数建议

- 种子：`20261205`；核心真值核对：**全部通过**；默认分支覆盖：**全部命中**
- 结论：核对结论通过：真实链路丢包相关重传 53 次、缺失 12 个，需要报修链路；RTO 过短伪重传 2 次；确认丢失伪超时 1 次；窗内乱序快重传 1 次、超窗丢弃 1 条。建议先把 RTO 初值从 24ms 上调到归因报告给出的对照值；同时必须按真值清单报修链路，不能只靠调整 RTO。并增大重组窗口以覆盖乱序深度。

## 按原因汇总

| 原因代码 | 中文归因 | 重传触发 | 缺失事件 | 重复到达 | 越界记录 | 影响事件 | 建议 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `true_link_loss` | 链路真丢包 | 53 | 12 | 0 | 0 | EVT-0014, EVT-0042, EVT-0043, EVT-0046, EVT-0050, EVT-0051, EVT-0052, EVT-0053, EVT-0054, EVT-0055, EVT-0056, EVT-0057… | 报修/检查本地回环链路与采集侧发送队列，RTO 调整不能消除真实丢包。 |
| `rto_too_short_pseudo_retransmit` | RTO 过短导致伪重传 | 2 | 0 | 2 | 0 | EVT-0001, EVT-0032 | 上调 RTO 初值或最小 RTO，并以非重传 RTT 样本校准估计。 |
| `ack_loss_pseudo_timeout` | 确认丢失导致伪超时 | 1 | 0 | 1 | 0 | EVT-0002 | 排查 ACK 回环丢失率；可保留退避，不应仅凭该现象盲目缩短 RTO。 |
| `reorder_within_window_fast_retrans` | 窗内乱序触发快速重传 | 1 | 0 | 1 | 0 | EVT-0026 | 保持快速重传阈值；若乱序跨度增大，同步增大重组窗口。 |
| `reorder_out_of_window` | 乱序超窗丢弃 | 2 | 0 | 1 | 1 | EVT-0030, EVT-0031 | 按确定性乱序深度增大 reorder_window，覆盖最大序号跨度。 |

## 参数调整建议

- **[P1] RTO 初值**：将 rto_initial_ms 从 24 提高到 80 ms 后重新生成/裁决对照（建议补丁：`rto_initial_ms=80`）
  - 证据：DEV-RTO:1: RTO=24ms < 计划往返=44ms；DEV-LOSS:2: RTO=24ms < 计划往返=26ms
- **[P1] ACK 回环链路**：排查确认报文丢失；真实环境应监测 ACK 丢失率，参数对照可降低 ack_loss_rate 后重跑（建议补丁：`ack_loss_rate=0.02`）
  - 证据：存在数据已交付但 ACK 注入丢失导致的超时重传
- **[P0] 物理/回环链路**：按真丢包清单报修链路并检查设备发送队列；RTO 调参只能加快发现，不能恢复被丢弃事件（建议补丁：无配置修改）
  - 证据：真丢包相关重传 53 次，缺失事件 12 个
- **[P2] 接收端重组窗口**：将 reorder_window 从 4 增大到 8，覆盖观测到的最大乱序跨度（建议补丁：`reorder_window=8`）
  - 证据：越界记录要求窗口至少覆盖序号跨度 5
- **[P3] 快速重传阈值**：保持 fast_retransmit_threshold=3；默认样本中它在 RTO 前成功触发（建议补丁：无配置修改）
  - 证据：DEV-REORD:1 收到 3 个窗内乱序重复确认后执行快速重传

## 逐条归因明细

| 发现ID | 异常类型 | 事件 | 设备/序号 | 记录 | 归因 | 证据摘要 |
| --- | --- | --- | --- | --- | --- | --- |
| FND-00001 | retransmission_trigger | EVT-0001 | DEV-RTO#1 | RET-00001 | RTO 过短导致伪重传 | timeout_retransmit; expired=0; truth=delivered/delivered |
| FND-00002 | retransmission_trigger | EVT-0002 | DEV-ACK#1 | RET-00002 | 确认丢失导致伪超时 | timeout_retransmit; expired=0; truth=delivered/lost |
| FND-00003 | retransmission_trigger | EVT-0014 | DEV-LOSS#1 | RET-00003 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00004 | retransmission_trigger | EVT-0014 | DEV-LOSS#1 | RET-00004 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00005 | retransmission_trigger | EVT-0014 | DEV-LOSS#1 | RET-00005 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00006 | retransmission_trigger | EVT-0026 | DEV-REORD#1 | RET-00006 | 窗内乱序触发快速重传 | fast_retransmit; expired=0; truth=delivered/delivered |
| FND-00007 | retransmission_trigger | EVT-0030 | DEV-REORD#5 | RET-00007 | 乱序超窗丢弃 | timeout_retransmit; expired=0; truth=delivered/delivered |
| FND-00008 | retransmission_trigger | EVT-0031 | DEV-REORD#6 | RET-00008 | 乱序超窗丢弃 | timeout_retransmit; expired=0; truth=delivered/delivered |
| FND-00009 | retransmission_trigger | EVT-0032 | DEV-LOSS#2 | RET-00009 | RTO 过短导致伪重传 | timeout_retransmit; expired=0; truth=delivered/delivered |
| FND-00010 | retransmission_trigger | EVT-0042 | DEV-LOSS#12 | RET-00010 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00011 | retransmission_trigger | EVT-0043 | DEV-DEAD#1 | RET-00011 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00012 | retransmission_trigger | EVT-0043 | DEV-DEAD#1 | RET-00012 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00013 | retransmission_trigger | EVT-0043 | DEV-DEAD#1 | RET-00013 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00014 | retransmission_trigger | EVT-0046 | DEV-REORD#9 | RET-00014 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00015 | retransmission_trigger | EVT-0043 | DEV-DEAD#1 | RET-00015 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00016 | retransmission_trigger | EVT-0050 | DEV-DEAD#2 | RET-00016 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00017 | retransmission_trigger | EVT-0051 | DEV-DEAD#3 | RET-00017 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00018 | retransmission_trigger | EVT-0050 | DEV-DEAD#2 | RET-00018 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00019 | retransmission_trigger | EVT-0052 | DEV-DEAD#4 | RET-00019 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00020 | retransmission_trigger | EVT-0051 | DEV-DEAD#3 | RET-00020 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00021 | retransmission_trigger | EVT-0053 | DEV-DEAD#5 | RET-00021 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00022 | retransmission_trigger | EVT-0052 | DEV-DEAD#4 | RET-00022 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00023 | retransmission_trigger | EVT-0054 | DEV-DEAD#6 | RET-00023 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00024 | retransmission_trigger | EVT-0053 | DEV-DEAD#5 | RET-00024 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00025 | retransmission_trigger | EVT-0055 | DEV-DEAD#7 | RET-00025 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00026 | retransmission_trigger | EVT-0050 | DEV-DEAD#2 | RET-00026 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00027 | retransmission_trigger | EVT-0054 | DEV-DEAD#6 | RET-00027 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00028 | retransmission_trigger | EVT-0056 | DEV-DEAD#8 | RET-00028 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00029 | retransmission_trigger | EVT-0051 | DEV-DEAD#3 | RET-00029 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00030 | retransmission_trigger | EVT-0055 | DEV-DEAD#7 | RET-00030 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00031 | retransmission_trigger | EVT-0057 | DEV-DEAD#9 | RET-00031 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00032 | retransmission_trigger | EVT-0052 | DEV-DEAD#4 | RET-00032 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00033 | retransmission_trigger | EVT-0056 | DEV-DEAD#8 | RET-00033 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00034 | retransmission_trigger | EVT-0058 | DEV-DEAD#10 | RET-00034 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00035 | retransmission_trigger | EVT-0053 | DEV-DEAD#5 | RET-00035 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00036 | retransmission_trigger | EVT-0057 | DEV-DEAD#9 | RET-00036 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00037 | retransmission_trigger | EVT-0059 | DEV-DEAD#11 | RET-00037 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00038 | retransmission_trigger | EVT-0054 | DEV-DEAD#6 | RET-00038 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00039 | retransmission_trigger | EVT-0058 | DEV-DEAD#10 | RET-00039 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00040 | retransmission_trigger | EVT-0060 | DEV-DEAD#12 | RET-00040 | 链路真丢包 | timeout_retransmit; expired=0; truth=lost/not_generated |
| FND-00041 | retransmission_trigger | EVT-0055 | DEV-DEAD#7 | RET-00041 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00042 | retransmission_trigger | EVT-0059 | DEV-DEAD#11 | RET-00042 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00043 | retransmission_trigger | EVT-0056 | DEV-DEAD#8 | RET-00043 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00044 | retransmission_trigger | EVT-0060 | DEV-DEAD#12 | RET-00044 | 链路真丢包 | timeout_retransmit; expired=1; truth=lost/not_generated |
| FND-00045 | retransmission_trigger | EVT-0057 | DEV-DEAD#9 | RET-00045 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00046 | retransmission_trigger | EVT-0050 | DEV-DEAD#2 | RET-00046 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00047 | retransmission_trigger | EVT-0058 | DEV-DEAD#10 | RET-00047 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00048 | retransmission_trigger | EVT-0051 | DEV-DEAD#3 | RET-00048 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00049 | retransmission_trigger | EVT-0059 | DEV-DEAD#11 | RET-00049 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00050 | retransmission_trigger | EVT-0052 | DEV-DEAD#4 | RET-00050 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00051 | retransmission_trigger | EVT-0060 | DEV-DEAD#12 | RET-00051 | 链路真丢包 | timeout_retransmit; expired=2; truth=lost/not_generated |
| FND-00052 | retransmission_trigger | EVT-0053 | DEV-DEAD#5 | RET-00052 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00053 | retransmission_trigger | EVT-0054 | DEV-DEAD#6 | RET-00053 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00054 | retransmission_trigger | EVT-0055 | DEV-DEAD#7 | RET-00054 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00055 | retransmission_trigger | EVT-0056 | DEV-DEAD#8 | RET-00055 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00056 | retransmission_trigger | EVT-0057 | DEV-DEAD#9 | RET-00056 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00057 | retransmission_trigger | EVT-0058 | DEV-DEAD#10 | RET-00057 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00058 | retransmission_trigger | EVT-0059 | DEV-DEAD#11 | RET-00058 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00059 | retransmission_trigger | EVT-0060 | DEV-DEAD#12 | RET-00059 | 链路真丢包 | timeout_retransmit; expired=3; truth=lost/not_generated |
| FND-00060 | missing_event | EVT-0043 | DEV-DEAD#1 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00061 | missing_event | EVT-0050 | DEV-DEAD#2 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00062 | missing_event | EVT-0051 | DEV-DEAD#3 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00063 | missing_event | EVT-0052 | DEV-DEAD#4 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00064 | missing_event | EVT-0053 | DEV-DEAD#5 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00065 | missing_event | EVT-0054 | DEV-DEAD#6 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00066 | missing_event | EVT-0055 | DEV-DEAD#7 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00067 | missing_event | EVT-0056 | DEV-DEAD#8 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00068 | missing_event | EVT-0057 | DEV-DEAD#9 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00069 | missing_event | EVT-0058 | DEV-DEAD#10 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00070 | missing_event | EVT-0059 | DEV-DEAD#11 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00071 | missing_event | EVT-0060 | DEV-DEAD#12 | 已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 | 链路真丢包 | 状态=abandoned；原因=已完成 4 次重传，达到 max_retransmissions=4；最后一次 RTO 到期仍无有效确认，段标记为已放弃 |
| FND-00072 | duplicate_delivery | EVT-0001 | DEV-RTO#1 | DUP-00001 | RTO 过短导致伪重传 | 重复到达 attempt=0，台账写入=0 |
| FND-00073 | duplicate_delivery | EVT-0002 | DEV-ACK#1 | DUP-00002 | 确认丢失导致伪超时 | 重复到达 attempt=1，台账写入=0 |
| FND-00074 | duplicate_delivery | EVT-0026 | DEV-REORD#1 | DUP-00003 | 窗内乱序触发快速重传 | 重复到达 attempt=0，台账写入=0 |
| FND-00075 | duplicate_delivery | EVT-0031 | DEV-REORD#6 | DUP-00004 | 乱序超窗丢弃 | 重复到达 attempt=1，台账写入=0 |
| FND-00076 | duplicate_delivery | EVT-0032 | DEV-LOSS#2 | DUP-00005 | RTO 过短导致伪重传 | 重复到达 attempt=1，台账写入=0 |
| FND-00077 | out_of_window | EVT-0030 | DEV-REORD#5 | OOW-00001 | 乱序超窗丢弃 | 窗口[1,4] |

## 验收核对

| 检查项 | 结果 | 详情 |
| --- | --- | --- |
| `generation_manifest_hash` | PASS | 三个生成文件哈希均与清单一致 |
| `ledger_dedup_unique` | PASS | 接收交付 48 条，按事件唯一；重复到达 5 条均被抑制 |
| `send_restore_pairwise` | PASS | 发送清单 60 条，比对表 60 条；缺失集合与 abandoned 段一致 |
| `retrans_truth_alignment` | PASS | 59 条重传均能在真值脚本中定位对应尝试；未归因 0 条 |
| `branch_rto_too_short_pseudo_retransmit` | PASS | DEV-RTO:1 伪 RTO 超时重传已由真值确认 |
| `branch_ack_loss_pseudo_timeout` | PASS | DEV-ACK:1 确认丢失伪超时已核对 |
| `branch_consecutive_data_loss_recovery` | PASS | DEV-LOSS:1 连续丢包后恢复，重传 3 次 |
| `branch_fast_retransmit_and_reorder_out_of_window` | PASS | DEV-REORD:1 快速重传；DEV-REORD:5 越界 1 条并超时恢复 |
| `branch_persistent_loss_abandoned` | PASS | DEV-DEAD:1 达到上限后放弃，重传 4 次 |
| `sqlite_traceability` | PASS | send_events、retransmissions、receiver_deliveries、sequence_comparison 等表均可按设备/序号查询 |

完整结构化结果见 `attribution.json`，归因表已写入同一 SQLite 数据库的 `attribution_*` 表。

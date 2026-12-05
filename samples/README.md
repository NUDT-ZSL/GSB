# 固定样本说明

本目录是内核自带、可反复运行的固定样本，全部为 UTF-8 JSONL / JSON 文本，
无需外部服务或第三方包。

## 文件

| 文件 | 作用 |
| --- | --- |
| `config.json` | 保留窗口（2026-12-01 08:00–10:00 +08:00）、三个分区的位点域 `[0,12]`、条码/消息ID墓碑、退出码 |
| `messages/partition_0.jsonl` | 分区0扫描消息流（10 条合法 + 4 条违规行） |
| `messages/partition_1.jsonl` | 分区1扫描消息流（11 条合法 + 3 条违规行） |
| `messages/partition_2.jsonl` | 分区2扫描消息流（11 条合法 + 3 条违规行） |
| `events.jsonl` | 消费者事件 51 条：`fetch` / `confirm_success` / `confirm_lost` / `rebalance` / `consumed`，`event_seq` 即文件行序 |
| `resend_receipts.jsonl` | 补发结果回执 4 条：成功、失败、超时、未知计划各一 |
| `query_examples.sh` | 按包裹条码查询的命令行调用示例（`bash samples/query_examples.sh`） |

消息字段：`partition, offset, msg_id, barcode, version, scan_ts, logical_time`。
其中 `logical_time` 是消息到达的逻辑时钟（分区内定序），`scan_ts` 是业务扫描时刻，
用于保留窗口与归档。事件字段：`event_seq, logical_time, partition, kind, consumer,
batch_id, start_offset, end_offset[, reason, note]`。

## 样本剧情（用于人工核对）

- **分区0（dev-A/dev-B）**：B001/B002 连续成功推进到位点4；B003 `[5,7]` 确认丢失；
  dev-B 的 B004 `[5,6]` 成功把位点推到6并让 `PKG-1001 v3/M006` 首次可见；
  dev-A 因重启重平衡，按其最后成功位点4回退 `6→4`（事件9）；B005 `[5,7]` 重投成功，
  M005/M006 同版本再次裁决为 `duplicate_version`，M007 首次可见；B007 `[3,5]`
  起点落在已确认位点9之前、B008 `[10,12]` 终点超出消息末尾9，均判 `E_FETCH_RANGE`
  拒收且其后的成功回执不推进位点。
- **分区1（dev-C）**：F100/F101 成功；`PKG-2003` 命中条码墓碑（M103 抑制）；
  迟到的 `PKG-2001 v1/M104` 低于当前 v2/M102，判 `old_version`，旧状态未覆盖新状态；
  F102 `[5,6]` 确认丢失（PKG-2004 最终 v2/M106 未确认 → 补发计划，回执 failed →
  撤销标记）；F103 `[7]` 丢失后 F104 重拉成功（M107 接纳2次，归因 confirm_lost）；
  F106 `[9]` 越过未拉取的位点8直接推进到9，M108 零接纳进入丢失清单并生成补发计划
  （回执 success → 已补发）；事件31 对 `[5,6]` 标记 consumed 但无成功投递记录，
  产生 2 条 `E_CONSUMED_WITHOUT_SUCCESS` 语义违规；M110（PKG-2008，位点10）
  从未被拉取，进入丢失清单与待补发计划。
- **分区2（dev-E/dev-F）**：F200 让 `PKG-3001` 推进到 v3；F201 `[4,5]` 丢失；
  F202 `[5]` 成功但 M205 命中消息ID墓碑；dev-F 的 F203 `[6,7]` 推进到7并让
  `PKG-3002 v2/M206` 可见；dev-E 重平衡按其最后成功位点5回退 `7→5`（事件41）；
  事件42/43 同为逻辑时刻109，文件顺序为先 fetch 后 confirm，稳定归并必须保持该序，
  F204 重投使 M206/M207 判 `duplicate_version` 并形成 rebalance 归因；
  F205 确认窗口前扫描 M208（归档）；F207 让 `PKG-4001 v1/M209` 可见，
  F208 `[10]` 确认丢失使 `PKG-4001 v2/M210` 成为带待补发条目的高版本；
  F206 `[4]` 越界拒收（位点4 对应 PKG-3003 最终状态 M204，转补发且回执 timeout
  → 撤销标记）。
- 窗口外扫描 M008（2026-11-30）、M009（12-01 10:20）、M109（11:00）、
  M208（07:50）进入归档清单。

## 期望账目（验收脚本已逐条断言）

- 合法消息 32；`E_STREAM_FORMAT` 拒收 10（每分区含坏 JSON/越域/非递增/重复ID/分区不符）；
  `E_FETCH_RANGE` 拒收 3（事件 14、16、50）。
- 位点推进 15 条：分区0 `(-1→2),(2→4),(4→6),(4→7),(7→9)`；
  分区1 `(-1→2),(2→4),(4→7),(7→9)`；
  分区2 `(-1→3),(3→5),(5→7),(5→7),(7→8),(8→9)`（括号内为 `from→to`，
  其中分区0 的 `4→7` 与分区2 的 `5→7` 发生在回退之后）。
- 回退 2 条：`p0 ev9 dev-A 6→4`、`p2 ev41 dev-E 7→5`。
- 抑制 7 条：`old_version` 1（M104）、`duplicate_version` 4（M005/M006/M206/M207）、
  `tombstone_hit` 2（M103/M205）。
- 可见包裹 16 个；补发计划 5 条（1 已补发、2 置撤销标记、2 待处理）；归档 4 条；
  重复投递 7 条（M005/M006 双来源，M007/M107/M205 归因 confirm_lost，
  M206/M207 归因 rebalance）；丢失消息 2 条（M108、M110）；
  语义违规 2 条 + 未知回执警告 1 条。

运行 `python3 tests/acceptance.py` 可重新核对以上全部数字，并对 83 个时间线中断点
逐一验证“中断→续算”快照与一次跑完完全一致。

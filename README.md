# 标记点轨迹链路离线裁决台

面向运动生物力学多设备同步采集场景的本机裁决工具：用固定种子生成标记点轨迹事件、链路注入配置和逐尝试真值，按毫秒时间推进发送端/接收端状态，输出 RTO 估计、超时与快速重传依据、接收端去重重组、吞吐开销、SQLite 台账和成因归因。

全部实现仅使用 Python 标准库（`argparse`、`random`、`sqlite3`、`json`、`csv`、`unittest` 等），不需要安装第三方包，不访问网络。

## 环境准备

WSL Ubuntu 通常已自带 Python 3。若 `python3 --version` 不可用，可执行：

```bash
sudo apt-get update
sudo apt-get install -y python3
```

本项目只使用 Python 标准库，不需要 `pip install`、虚拟环境、数据库服务或网络访问。当前开发验证环境为 Python 3.14.4；代码使用 Python 3.10+ 语法。

## 三条命令快速运行

在仓库根目录执行：

```bash
python3 run.py generate --output-dir data/demo
python3 run.py adjudicate --case-dir data/demo --db data/demo/verdict.db
python3 run.py attribute --case-dir data/demo --db data/demo/verdict.db
```

也可以一键执行：

```bash
bash tools/run_demo.sh
```

三条命令分别对应：

1. `generate`：生成 `events.jsonl`、`injection_config.json`、`link_truth.jsonl` 和 `generation_manifest.json`。
2. `adjudicate`：解析案例并运行事件驱动裁决，写出 16 个 CSV、Markdown 报告、完整 JSON 结果和 SQLite 数据库。
3. `attribute`：用 `link_truth.jsonl` 逐条核对裁决，写归因报告、`attribution.json`，并把 `attribution_*`、`verification_checks`、`recommendations` 写入同一个 SQLite。

默认种子为 `20261205`，默认生成 5 台设备、每台 12 个事件，共 60 个事件。同一种子和同一组参数重复生成时，四个输入文件逐字节一致；清单中的 SHA-256 用于校验。

## 自定义实验参数

```bash
python3 run.py generate \
  --output-dir data/case-seed-42 \
  --seed 42 \
  --devices 6 \
  --events-per-device 16 \
  --loss-rate 0.20 \
  --reorder-depth 6 \
  --ack-loss-rate 0.15 \
  --reorder-window 4 \
  --rto-initial-ms 40 \
  --rto-min-ms 20 \
  --rto-max-ms 2000 \
  --backoff-factor 2.0 \
  --fast-retransmit-threshold 3 \
  --max-retransmissions 4

python3 run.py adjudicate \
  --case-dir data/case-seed-42 \
  --db data/case-seed-42/verdict.db

python3 run.py attribute \
  --case-dir data/case-seed-42 \
  --db data/case-seed-42/verdict.db
```

`adjudicate` 默认把 CSV 和 Markdown 写到 `<case-dir>/reports/`，可用 `--report-dir` 覆盖；`attribute` 的 Markdown/JSON 可用 `--report` 和 `--json-output` 指定。

`attribute` 的核心一致性检查（哈希、去重、逐条比对、重传真值定位、SQLite 可追溯）失败时返回 `E_VERIFY`/退出码 4。`branch_*` 检查用于确认默认案例的五个验收分支；若用户故意把重组窗口、RTO 等参数调到使锚点行为变化，这些分支检查可能显示 `FAIL`，但不影响核心账目一致性，报告会明确区分 `verification_passed` 与 `branch_coverage_passed`。

## 默认案例覆盖的验收分支

默认生成器在固定种子之外保留可重复的确定性分支锚点；背景事件再由种子和丢包率、确认丢失率生成。

| 设备/序号 | 链路段 | 设计分支 | 裁决结果核对 |
| --- | --- | --- | --- |
| `DEV-RTO:1` | `SEG-LOOP-A` | RTO 初值 24ms 小于计划往返 44ms，数据和 ACK 均未丢 | 首次超时后伪重传 1 次，原始副本稍后到达并被去重 |
| `DEV-ACK:1` | `SEG-LOOP-A` | 首数据到达，首个 ACK 被注入丢失 | 超时重传；重传副本到达后产生累计确认，重复副本记入清单 |
| `DEV-LOSS:1` | `SEG-LOOP-B` | 原始尝试和前两次重传连续丢包，第三次重传成功 | 3 次超时重传后交付，段状态为 `acked` |
| `DEV-REORD:1..6` | `SEG-LOOP-B` | `1` 号段延迟，`2/3/4` 号段窗内先到并产生 3 个重复 ACK；`5` 号段超出窗口 | `1` 号段快速重传；`5` 号段越界丢弃并超时恢复；`6` 号段受缺口补全级联影响 |
| `DEV-DEAD:1..12` | `SEG-LOOP-A` | 整条设备确定性持续丢包 | 每段完成初始发送 + 4 次重传后标记 `abandoned`，共 12 个缺失事件 |

`attribute` 的 `verification_checks` 会自动核对这些分支；默认运行结果为全部 `PASS`，进程退出码为 0。若核心真值一致性检查失败，`attribute` 会输出 `E_VERIFY` 并以退出码 4 结束。

## 裁决模型

- 时间单位为毫秒，内部使用整数事件时间和最小堆事件队列；同刻顺序为原始发送、数据到达、ACK 到达、超时。
- 事件全局有按发送顺序分配的 `send_seq` 和 `EVT-XXXX`，每台设备另有连续的 `device_seq`；接收端按 `(segment_id, device_id, device_seq)` 维护独立重组流。
- 每个事件的每次发送尝试在 `link_truth.jsonl` 中都有确定性脚本：数据 `delivered/lost`、数据延迟、ACK `delivered/lost/not_generated`、ACK 延迟和成因提示。
- `adjudicate` 不读取真值文件，而是用同一 `build_link_script()` 根据配置和种子重建注入脚本；`attribute` 才读取真值逐条比对。

### RTO 与 Karn

每个设备流维护 `SRTT`、`RTTVAR` 和估计 RTO：

```text
RTTVAR = 0.75 * RTTVAR + 0.25 * |SRTT - RTT|
SRTT   = 0.875 * SRTT + 0.125 * RTT
RTO    = clamp(round(SRTT + 4 * RTTVAR), rto_min_ms, rto_max_ms)
```

- 覆盖重传段的 ACK 按 Karn 算法标记为 `retransmitted_segment_karn_skip`，不用其 RTT 更新估计。
- 只有从未重传的首次发送样本更新平滑 RTT/偏差，并在 `rto_events.csv` 记录前后值、ACK ID、样本事件和 RTT。
- 每个段保存最近一次发送时的 RTO 快照；超时后该段 RTO 按 `backoff_factor` 倍增并限制在 `[rto_min_ms, rto_max_ms]`。
- 有效累计确认到达后，段退避 RTO 回落到流级估计值；所有变化都写入 `rto_events` 表和 CSV。

### 重传与快速重传

- 段定时器到期且代次仍有效时触发超时；若已重传次数达到 `max_retransmissions`，段标记为 `abandoned`，并记录 `max_retransmissions_exceeded`。
- 接收端对缺口返回 `duplicate_gap`，对已交付事件的重复到达返回 `duplicate_after_delivery`；同一 `ack_seq` 的重复确认计数达到 `fast_retransmit_threshold` 时，在超时前执行快速重传。
- 快速重传记录 `duplicate_ack_reason=out_of_order_gap` 或 `reorder_out_of_window`；超时记录包含到期 RTO、退避后 RTO、重复确认数和链路线索。
- 每个段的最终 `trigger_basis` 为 `no_retransmission`、`fast_retransmit`、`timeout_retransmit` 或 `abandoned`；多次触发历史保留在 `trigger_history` 和 `retransmissions` 表。

### 接收端重组

窗口语义为：

```text
window_end = receiver_next_seq + reorder_window - 1
```

- 等于 `next_seq`：按序交付，并继续冲洗连续缓存。
- `next_seq < seq <= window_end`：进入有限乱序缓存，返回缺口重复 ACK。
- `seq > window_end`：丢弃并写入 `out_of_window_records`。
- `seq <= delivered_through` 或缓存中已有同序号：只记录重复到达，不重复写台账。

`receiver_deliveries` 中每个事件恰好一条交付记录；`duplicate_deliveries` 是被抑制的重复到达清单，`ledger_writes=0`。

### 吞吐统计

`throughput_by_device.csv` 和 `throughput_by_segment.csv` 输出：

- 首次发送载荷字节、重传载荷字节、总发送尝试载荷字节。
- 唯一交付载荷字节、重复到达字节、越界丢弃字节、丢失尝试字节。
- 发送活跃时间窗吞吐、按实际交付时刻计算的接收交付吞吐和端到端 goodput。
- `payload_efficiency = 唯一交付载荷 / 总发送载荷`。
- `retransmit_overhead_percent = 重传载荷 / 首次发送载荷 × 100%`。

## 归因结论代码

`attribute` 将每条重传、缺失、重复到达和越界记录映射到可追溯原因：

| 原因代码 | 含义 | 典型建议 |
| --- | --- | --- |
| `true_link_loss` | 注入真值明确丢弃数据，或持续丢包导致放弃 | 报修链路/检查设备队列，RTO 调参不能恢复事件 |
| `rto_too_short_pseudo_retransmit` | 数据/ACK 未丢，但计划往返超过触发时 RTO | 提高 `rto_initial_ms`，默认样本给出 `80ms` 对照值 |
| `ack_loss_pseudo_timeout` | 数据已交付，ACK 被确定性丢弃 | 排查 ACK 回环丢失率，不盲目缩短 RTO |
| `reorder_within_window_fast_retrans` | 窗内乱序产生阈值重复 ACK | 保持阈值，必要时增大窗口 |
| `reorder_out_of_window` | 序号超出窗口，或其缺口造成级联超时 | 将 `reorder_window` 从 4 调到 8 做对照 |

归因报告同时给出 P0–P3 建议、可直接用于下一轮 `generate` 的配置补丁和每条证据。默认案例的总结论是：**既有必须报修的真实持续丢包（`DEV-DEAD` 12 段放弃），也有 RTO 初值过短、ACK 丢失和重组窗口过小造成的伪重传/越窗；应先按真值清单修链路，再用报告建议的 RTO/窗口参数做重复对照。**

## SQLite 回溯查询

数据库默认路径为 `data/demo/verdict.db`。常用查询：

```sql
-- 每段最终裁决
SELECT device_id, device_seq, status, trigger_basis,
       retransmit_count, timeout_count, fast_retrans_count,
       duplicate_arrival_count, out_of_window_count
FROM segment_outcomes
ORDER BY send_seq;

-- 单个事件的全部重传依据
SELECT retrans_id, retransmit_time_ms, trigger_basis,
       trigger_reason, duplicate_ack_reason,
       rto_at_trigger_ms, rto_after_backoff_ms,
       previous_attempt_failure_reason
FROM retransmissions
WHERE event_id = 'EVT-0001'
ORDER BY retransmit_time_ms;

-- RTO 变化与 Karn 样本归属
SELECT time_ms, scope_type, scope_id, before_rto_ms, after_rto_ms,
       trigger_kind, sample_attribution, rtt_sample_ms
FROM rto_events
ORDER BY time_ms, rto_event_id;

-- 原始发送与还原序列逐条比对
SELECT send_seq, device_id, device_seq, delivered_to_ledger,
       restored_delivery_time_ms, comparison_result,
       duplicate_arrival_count, out_of_window_count
FROM sequence_comparison
ORDER BY send_seq;

-- 归因汇总与验收检查
SELECT cause_code, cause_zh, retrans_count, missing_count,
       duplicate_count, out_of_window_count
FROM attribution_summary;

SELECT check_name, passed, detail FROM verification_checks;
```

主要表：`send_events`、`send_attempts`、`rto_events`、`ack_events`、`timeout_events`、`retransmissions`、`link_events`、`receiver_deliveries`、`duplicate_deliveries`、`out_of_window_records`、`receiver_events`、`segment_outcomes`、`sequence_comparison`、`throughput_summary`、`attribution_findings`、`attribution_summary`、`verification_checks`、`recommendations`。

## 配置错误码

配置缺少必填项、类型错误、概率越界、RTO 最小/最大界限倒置或 RTO 初值超出界限时，CLI 输出：

```text
E_CONFIG: ...
```

并以退出码 `2` 结束。事件文件无法解析或找不到案例文件时使用 `E_INPUT`/`E_RUNTIME`；归因真值核对失败使用 `E_VERIFY` 和退出码 `4`。

## 测试与离线验证

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 相同参数两次生成的四个文件逐字节一致。
- 默认 60 事件端到端运行、SQLite 落库和归因验收全部通过。
- 伪 RTO、ACK 丢失、连续丢包恢复、快速重传、越窗和放弃分支。
- 接收端去重、窗口缓存、越界丢弃和重复 ACK。
- `E_CONFIG` 缺项与界限倒置及 CLI 退出码。

仓库内已保留一份默认运行产物：`data/demo/`。重新执行三条命令会重建 `verdict.db` 和 `reports/`，不依赖任何外部服务。原始任务说明保存在 `TASK_PROMPT.md`。

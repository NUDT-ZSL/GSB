# 庭审双语字幕批次内核契约（ttsub v1）

本工作区交付的是一个可由速记交换端在同一进程内高频调用的 C11 分组归属内核。由于题面只规定业务语义与验收阈值，本仓库把交换文件格式固定为下面的 UTF-8 JSONL 契约；`tools/generate_corpus.py` 按该契约生成确定性批次，`tools/reference.py` 是不调用 C 内核的独立整批参考。

## 1. 输入批次

每个 `.jsonl` 文件是一个批次，每行一个 JSON 事件，行顺序即批次内原位置。所有时间均为 Unix 毫秒整数。字段如下：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `batch_id` | string | 批次唯一标识，同时写入每条持久化依据 |
| `pos` | integer | 事件在本批次中的 0 基行位置；缺失时用行号 |
| `stream_seq` | integer | 跨批切分仍保持不变的源事件序号；缺失时回退到 `pos` |
| `event_id` | string | 事件唯一标识 |
| `op` | string | `upsert`（默认）、`revision`、`cancel` |
| `batch_seq` | integer | 可选批次序号，仅用于报告 |
| `turn_id` | string | 说话轮次权威标识；内核只做首尾空白归一，不做大小写折叠 |
| `channel` | string | 物理语言通道，例如 `court-zh`、`court-en` |
| `language` | string | 语言码；内核将 `ZH-CN`、`en_US` 等归一为主语言标签 `zh`、`en` |
| `fragment_id` | string | 字幕片段标识；跨批次切断的同一片段在相邻批次中复用 |
| `seq` | integer | 交换端片段序号，仅保留与审计 |
| `start_ms` / `end_ms` | integer | 原始时码 |
| `text` | string | 转义后的连续文本；JSON 中按标准 JSON 字符串转义 |
| `boundary_role` | string | `none`、`head`、`middle`、`tail`、`whole` |
| `piece_index` / `piece_count` | integer | 跨批片段分片位置 |
| `revision_id` / `revision_seq` | string/integer | 修订条目标识与合并顺序 |
| `target_event_id` / `target_fragment_id` | string | 修订或取消指向的原片段 |
| `revision_text` | string | 修订后的完整文本；存在时覆盖原文 |
| `revision_start_ms` / `revision_end_ms` | integer | 可选修订时码 |
| `cancel_id` / `reason` | string | 取消条目标识与原因 |

生成器保证同一批次内的修订、取消目标可解析；跨批切断样本通过相邻两个批次中的相同 `fragment_id` 与 `boundary_role` 关联。

## 2. 归属与稳定次序

- 一级归属键是归一后的 `turn_id`，即输出中的 `group_id`。
- 每个轮次内按归一语言形成 lane（`lane_id = <turn_id>|<language>`），保留 `channel`。
- 逻辑片段由 `op="upsert"` 事件产生；`revision` 与 `cancel` 是参与合并的条目，不另造片段。
- 同一逻辑片段收到多个修订时，按 `(revision_seq, pos, revision_id)` 确定性应用；非空替换字段覆盖原值。
- 取消条目按 `(pos, cancel_id)` 合并到目标片段，片段保留在逐片段结果和审计账本中，但裁决为 `cancel`。
- 轮次内严格排序键为：
  1. 合并后的 `start_ms`；
  2. 合并后的 `end_ms`；
  3. 不可变 `stream_seq`；
  4. 批次内 `pos`；
  5. `event_id`。

因此时码完全相同的片段不会依赖 `qsort` 稳定性、哈希表遍历顺序或指针地址；换批切分后只要保留源事件相对顺序与 `stream_seq`，次序和归属不变。

- 轮次组按组内最小 `stream_seq`、再按 `turn_id` 排序，得到 `group_rank`。
- `group_order` 是片段在轮次完整序列中的 0 基位置；`lane_rank` 是其语言通道内的 0 基位置。

## 3. 复核裁决

- `canceled=true`：`decision="cancel"`。
- 有修订、跨批边界标记、或同一 lane 内出现完全相同时码的多个片段：`decision="review"`，并在 `review_reasons` 给出原因。
- 其余干净片段：`decision="accept"`。

所有片段无论裁决如何都输出归属与顺序，禁止跳过取消或修订条目。

## 4. 输出与持久化

- `ttsubtitle process` 写出 `ttsub.result/v1` JSON，包含 `groups`、`fragments` 与 `audit_events`。
- `--ledger PATH` 以 append-only JSONL 保存两类跨会话记录：
  - `record_type="fragment"`：逐片段原批次位置、最终轮次/lane 归属、顺序、合并后的文本、修订 ID 列表、取消 ID 列表与裁决；
  - `record_type="event"`：每个输入事件的原位置、操作类型、目标解析结果和归属。
- `ttsubtitle ledger-read` 可按账本类型、批次、片段或事件过滤；`tools/verify_ledger.py` 会在新进程中回读并与当轮结果逐片段比较。

## 5. 验收规模

默认性能语料包含至少 3000 个固定顺序批次；基准与内核使用同一清单和同一输入顺序。极端语料包括：

- `rev40`：修订/取消条目占全部事件约 40%；
- `maxrun64`：每个轮次-语言 lane 的片段数均达到 `SAME_ORDER_LIMIT=64`，且 64 个片段时码完全相同；
- `scale4`：单批/总规模相对基线扩大 4 倍，用于 `ru_maxrss` 与增幅测量。

所有阈值由 `tools/acceptance.py` 实际运行并写入 `reports/acceptance.json`。

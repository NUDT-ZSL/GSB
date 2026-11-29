# 连锁餐饮中央订单库本地归档内核

这是一个只依赖 Python 3 标准库的确定性本地内核，用来复算以下完整链路：

```text
固定种子样本
  -> 页内行布局与位置基线
  -> 可回收区间归档批次计划
  -> 旧页/槽位 -> 中转页 -> 归档页的两跳前向重定向
  -> 按提交序回放并发下单、加菜、退菜、厨房出单
  -> 直接落页与重定向落页双布局比对
  -> 批次事务 + 原子检查点 + 断点续作
  -> 归档后按主键全量重读、归档找回与逐批回收对账
```

运行时不需要外部数据库服务或网络。持久化全部使用本地 SQLite 文件，检查点使用原子替换的 JSON 文件；摘要与行哈希使用 `hashlib`；样本和写事件由 `threading` 并发构造。

## 快速开始

```bash
# 方式一：显式生成固定种子样本
python3 generate_samples.py --out-dir sample_data --seed 20261130 --force
python3 main.py run --data-dir sample_data --state-dir state \
  --archive-dir archive --reports-dir reports --fresh

# 方式二：空工作区直接运行；缺少 sample_data 时自动生成
python3 main.py --fresh

# 从检查点续作（状态目录已存在时也是默认行为）
python3 main.py run --data-dir sample_data --state-dir state \
  --archive-dir archive --reports-dir reports --resume

# 只读校验、读取已提交状态、运行完整验收自测
python3 main.py verify --data-dir sample_data --state-dir state \
  --archive-dir archive --reports-dir reports
python3 main.py inspect --data-dir sample_data --state-dir state \
  --archive-dir archive --reports-dir reports
python3 main.py self-test
```

`self-test` 会在临时目录内生成两套同样种子样本，执行一次从头运行、一次“暂停后续作”，再分别注入三类故障。成功时退出码为 0，摘要类似：

```json
{
  "status": "ok",
  "summary": {"checks": 25, "passed": 25, "failed": 0}
}
```

## 输入文件

`generate_samples.py` 在输出目录生成：

| 文件 | 内容 |
| --- | --- |
| `manifest.json` | 种子、页容量、截止批次、计数、文件哈希与输入摘要 |
| `order_headers.jsonl` | 订单头，主键 `order_headers:order_id` |
| `order_items.jsonl` | 菜品明细，主键 `order_items:item_id` |
| `payments.jsonl` | 支付流水，主键 `payments:payment_id` |
| `page_samples.json` | 完整页布局、槽位、页占用率、碎片率、可回收区间 |
| `write_events.jsonl` | 搬移期间按提交序排列的写事件 |
| `write_events_direct.jsonl` | 同一批事件直接指向最终页的对照流 |

样本固定为 8 个门店、12 个营业批次、截止批次 6。页容量为 10 行、页大小 4096 字节。历史页被确定性种子打散，因此可回收页通常形成多个不连续区间，而不是一整段连续页。

## 核心模型

### 1. 位置基线

内核先校验 `page_samples.json`：

- 每个记录恰好出现一次；
- 不重复页、不重复槽位；
- 页内记录哈希与 JSONL 内容一致；
- 可回收区间并集恰好等于所有 `batch_max <= cutoff` 的页。

`reports/baseline_layout.json` 是唯一物理位置基准，包含 `page_to_rows`、逐页行数、字节占用率、槽位占用率、死行字节、空闲字节和碎片率。原始逻辑内容与旧位置另存于 `reports/original_snapshot.jsonl`。

### 2. 归档计划

`reports/plan.json` 按页号升序把可回收区间拆成不重叠批次。每批固定提供：

```json
{
  "batch_id": 1,
  "page_start": 2,
  "page_end": 5,
  "page_numbers": [2, 3, 4, 5],
  "row_count": 32,
  "archive_set": ["..."],
  "expected_reclaim_pages": 4,
  "expected_reclaim_bytes": 16384
}
```

计划生成后立即校验：可回收页列表与逐批页号展开结果完全相同且均为升序；任何页不会出现两次。

### 3. 前向重定向

每个被归档的源行建立两条持久化重定向：

```text
旧页/旧槽位 -> 中转页/同槽位 -> 归档页/压实槽位
```

`redirects` 表保存 `chain_id`、`hop_no`、源/目标页槽、写入类型和终态标记。中转页用于复现“同一行多次重定向但仍保留中间轨迹”；解析时按源位置逐跳跟随，最终必须落在该行当前槽位。

每个实际写事件还会写入 `write_redirects`，记录：

- 源页、源槽位；
- 最终解析页、最终解析槽位；
- 事件写入类型（`place_order` / `add_item` / `void_item` / `kitchen_print`）；
- 完整跳转轨迹。

样本中退菜事件从旧页进入链，厨房出单事件从中转页进入链，二者都能追到最终归档槽位。

### 4. 提交序回放

内核按事件 `seq` 升序逐条处理：

- `commit_status = failed`：输出拒绝，绝不修改页内容；
- 已搬移旧位置：沿重定向链解析；
- 直接位置：直接落页；
- 每个事件同时维护一份“直接落页影子布局”和“重定向布局”，逐事件比较布局摘要。

`reports/replay_results.jsonl` 每行包含 `accepted`、`disposition`、源位置、解析后最终位置、跳转轨迹和两份布局摘要。最终还独立构造全量直接落页投影，与整理后实际布局比较。

### 5. 检查点与续作

检查点位于 `state/checkpoints/checkpoint.json`，每个批次边界原子覆盖，同时保留 `batch_NNN.json` 历史。核心字段：

```json
{
  "last_completed_batch": 5,
  "completed_batches": [1, 2, 3, 4, 5],
  "moved_pages": [2, 7, 9, 13, 15, 18, 21, 24, 27, 30, 33],
  "next_pending_page_no": 18,
  "last_replayed_seq": 13,
  "state_digest": "...",
  "checkpoint_digest": "..."
}
```

续作前会核对：

- 已完成批次必须是连续前缀；
- 检查点已搬移页集合必须等于页搬移账本；
- 下一待处理页号必须由计划剩余页独立推导一致；
- 已回放序号必须等于回放表最大序号；
- 状态摘要必须与已提交行位置和页状态一致。

页搬移和该批事件回放处于同一个 SQLite 事务。若当前批校验失败，仅当前未提交事务回滚，之前批次内容保持可读。

### 6. 归档、重读与对账

归档集合同时提供：

- `archive/archive.sqlite3` 的 `archive_rows` 表；
- `archive/archive_rows.jsonl`；
- `archive/archive_manifest.json`，含按 `门店|订单|明细` 的定位索引、摘要和校验结果。

整理后按门店、订单标识、明细标识全量重读订单头与明细。`reports/differences.json` 与独立期望快照逐键比较，正常情况下差异清单为空。期望快照由“基线内容 + 按提交序成功提交的写事件”独立构造，不使用页重定向代码。

由于并发退菜、加菜、下单会合法改变业务行，`reports/original_vs_final.json` 另外列出这些已提交写事件造成的业务差异，并单独报告“未被写事件触及的行”是否出现异常变化。验收关注的是：

- 未解释差异为零；
- 全量重读与期望快照内容、条数一致；
- 归档行均可找回；
- 活跃订单不在归档集合。

`reports/accounting.json` 逐批对账 `expected_reclaim_pages == actual_reclaim_pages`，并独立从页采样计算：

- 回收页数与回收字节数；
- 整理前后碎片率；
- 整理前后可回收空间。

## 故障诊断

以下情况会使当前批次拒绝推进，并写入 `reports/diagnostics.json` 与 `reports/failure_diagnostics.json`：

- 页号或槽位越界；
- 重定向链缺跳、断链、成环或未终止在当前行位置；
- 检查点已搬移集合、下一页号、回放序号或状态摘要不一致；
- 计划页重复搬移；
- 直接落页与重定向落页布局不同。

诊断包含 `batch_id`、`page_no`、`event_seq`、错误码、已提交检查点和可读行样本。`main.py inspect` 不推进批次，可直接确认已提交页仍可读。

```bash
python3 main.py run --fresh --fault-inject bounds --fault-batch 2
python3 main.py run --fresh --fault-inject chain --fault-batch 2
python3 main.py run --fresh --fault-inject checkpoint --fault-batch 2
```

## 输出目录

| 路径 | 用途 |
| --- | --- |
| `state/kernel.sqlite3` | 页、行、重定向、搬移账本、批次、回放结果 |
| `state/checkpoints/` | 当前检查点与历史检查点 |
| `archive/archive.sqlite3` | 归档集合 |
| `archive/archive_rows.jsonl` | 可直接检索的归档导出 |
| `reports/baseline_layout.json` | 页号到行标识、占用率、碎片率基线 |
| `reports/plan.json` | 不交叠的逐批归档计划 |
| `reports/replay_results.jsonl` | 逐事件接受/拒绝及最终位置 |
| `reports/direct_vs_redirect.json` | 直接落页与重定向的全局比对 |
| `reports/differences.json` | 重读差异清单 |
| `reports/archive_verification.json` | 归档找回与活跃订单排除结果 |
| `reports/accounting.json` | 逐批回收账目与碎片率前后对比 |
| `reports/verification.json` | 完整验收汇总 |
| `reports/run_summary.json` | 最近一次运行状态与路径 |

## 测试覆盖

`python3 main.py self-test` 当前包含 25 项检查，覆盖：

- 固定种子两次生成的输入摘要一致；
- 计划覆盖全部可回收页且不重复；
- 全量与续作均完成且校验成功；
- 续作搬移页集合、最终布局摘要、归档摘要与从头运行一致；
- 事件序号和页搬移账本无重复；
- 提交失败事件不改变布局；
- 直接落页与重定向布局一致；
- 归档记录找回、活跃订单排除、逐批回收对账；
- 页越界、断链、检查点不一致三类诊断均能定位批次/页/事件，并保留已提交页可读。

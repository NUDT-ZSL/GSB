# 色谱数据批次持久化队列

本项目仅使用 Python 3 标准库，实现一个本地、顺序、可恢复的色谱数据批次队列。入口为 `main.py`，默认命令会：

1. 用固定种子生成批次流、重复上报、摘要冲突、完成回执和中断点。
2. 在独立子进程中按入队顺序写入段文件，执行阈值刷写和满段轮转，然后以异常退出码模拟进程中断。
3. 在新的 Python 进程中完全从 `data/segments/`、`data/receipts/` 和 `data/catalog.json` 恢复。
4. 核对恢复后的未完成批次顺序、去重结果、摘要冲突和完成状态。
5. 对每个变更检查点比较“增量段队列”与“全量段文件重放”的结果。

## 快速运行

```bash
python3 main.py
```

等价于：

```bash
python3 main.py demo
```

重新从已有落盘数据检查：

```bash
python3 main.py verify
```

运行全部单元测试：

```bash
python3 -m unittest discover -s tests -v
```

## 输出位置

- `samples/generated_stream.json`：固定种子批次流与中断事件。
- `samples/generated_stream.repeat.json`：同一配置再次生成的结果，应与上一文件逐字节一致。
- `data/segments/segment-XXXXXX.chr`：顺序段文件。
- `data/catalog.json`：段大小、完成批次数、最终段摘要和封段状态。
- `data/receipts/*.json`：每批次一条原子写完成回执，保留批次摘要。
- `data/reports/phase1_events.jsonl`：中断前的入队、刷写、轮转、冲突和回执结果。
- `data/reports/phase2_events.jsonl`：重启后的恢复报告和继续处理结果。
- `data/reports/acceptance.json`：最终验收汇总，`all_checks_passed` 为总结果。

## 核心设计

### 段文件格式

每条批次记录使用如下二进制帧：

```text
+--------+--------------+----------+----------------------+
| magic  | payload size | CRC32    | canonical JSON body  |
| 4 B    | 4 B          | 4 B      | variable bytes       |
+--------+--------------+----------+----------------------+
```

JSON body 包含持久化入队序号 `sequence` 和批次字段。恢复时只接受魔数、长度和 CRC 都有效的完整帧；若进程在刷写中被中断，只截掉最后一个段文件的不完整尾部，之前已经落盘的完整批次不受影响。

### 顺序与位置

- 只有首次入队的批次消耗新的 `sequence`，重复上报不改变顺序。
- 每个批次的位置由 `(segment_id, offset, record_bytes)` 唯一表示。
- 刷写按缓冲区中的原顺序写入，段内偏移单调递增。
- 达到记录数阈值、字节阈值或段大小上限时自动刷写；满段刷写后立即封段并创建新段。

### 去重与冲突

- 相同 `batch_id` 且摘要一致：返回首次入队时的段编号与偏移，状态为 `deduplicated`。
- 相同 `batch_id` 但摘要不同：状态为 `digest_conflict`，输出首条摘要和冲突摘要，首条持久化记录不变。
- 完成回执同样幂等；重复完成返回 `duplicate_completion`，摘要不一致的完成回执不会覆盖首次状态。

### 恢复与完成状态

恢复以段文件和完成回执为唯一真源：

1. 扫描全部段文件并按 `sequence` 排序。
2. 读取每个完成回执，并与对应批次摘要逐条核对。
3. 只输出没有匹配完成回执的批次。
4. 用 `expected_enqueue_order` 过滤后逐元素比较，验证恢复队列与原入队顺序一致。
5. 同时生成已完成、未完成、回执缺失和孤立回执列表。

`receipt_missing` 与 `unfinished` 均表示已持久化但尚无有效完成回执的批次；前者提供纯批次标识列表，后者保留位置与摘要详情。

### 增量队列与全量重放

内存中每个段维护自己的未完成批次列表。新增已刷写批次只追加受影响段；完成回执只从对应段移除该批次。`verify_consistency()` 随后重新读取全部段文件并重放回执，逐段、逐批次比较：

- 各段的未完成批次列表。
- 全局待处理序列。
- 已完成批次集合。

默认演示在中断前显式刷写检查点，因此所有中断前已入队批次都已落盘；内存中尚未达到刷写阈值的缓冲区不会被伪装成已持久化数据。

## 可配置参数

```bash
python3 main.py demo \
  --seed 20261205 \
  --batches 18 \
  --instruments 2 \
  --segment-limit 4096 \
  --flush-records 3 \
  --flush-bytes 2048 \
  --data-dir data \
  --samples-dir samples
```

运行 `demo` 会重建 `data/segments/`、`data/receipts/` 和 `data/reports/`，但不会修改样本目录之外的其他文件。

## 主要 API

```python
from chromqueue import GeneratorConfig, PersistentQueue, generate_plan

plan = generate_plan(GeneratorConfig(seed=123, batch_count=20))
queue = PersistentQueue(
    "data",
    segment_size_limit=4096,
    flush_record_threshold=3,
    flush_byte_threshold=2048,
)

result = queue.enqueue(plan["events"][0]["batch"])
queue.record_completion("CHR-000001", digest, "2026-12-05T08:01:00+08:00")
queue.force_flush()

recovery = queue.recover_unfinished(
    expected_enqueue_order=plan["expected_original_batch_ids"]
)
```

# 塘口监测卷在线扩容内核

这是一个可反复运行、可中断续跑的 RAID5 式块卷扩容工具，针对“活跃追写 + 只读快照”共存的场景：

- 按逻辑偏移确定性地生成新条带布局，每个旧条带保序迁入一个更宽的新条带。
- 使用 XOR 校验；任意单块失效时可由同条带其余块重建。
- 只读快照覆盖的旧块始终保留；迁移和快照后写入均采用写时复制（COW）。
- 迁移批次、下一起点、已完成数据块和校验重算状态均写入 SQLite。
- 旧布局版本进程不能覆盖更高版本记录，也不会用不同输入覆盖同版本位点。
- 同一输入和相同批次顺序约束下，新布局、块哈希与快照保护结果可重复。

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 volume_expand.py \
  --layout examples/layout.json \
  --snapshots examples/snapshots.json \
  --writes examples/writes.json \
  --db volume_expansion.db \
  --out-dir reports \
  --batch-stripes 2 \
  --batch-bytes 12
```

也可以使用 `python3 main.py`、`python3 expand.py` 或 `python3 -m aqua_expand`。安装包后入口为
`volume-expand`。

首次只执行一个批次并留下续跑位点：

```bash
python3 volume_expand.py \
  --layout examples/layout.json \
  --snapshots examples/snapshots.json \
  --writes examples/writes.json \
  --db volume_expansion.db \
  --max-batches 1
```

去掉 `--max-batches` 再执行相同命令，会从 SQLite 中已完成的批次之后继续。续跑会优先采用数据库中
已保存的批次计划，因此即使本次命令行传入不同批次上限，也不会改变原有位点。

查询持久化批次：

```bash
python3 volume_expand.py --db volume_expansion.db --show-batches pond-vol-1
python3 volume_expand.py --db volume_expansion.db \
  --show-batches pond-vol-1 --layout-version 2
python3 volume_expand.py --db volume_expansion.db \
  --show-latest-batch pond-vol-1
```

## 输入格式

### 条带布局

`--layout` 文件示例见 `examples/layout.json`。关键字段：

- `volume_id`：卷标识。
- `layout_version`：当前源布局版本。
- `target_layout_version`：可选；默认 `layout_version + 1`。
- `disk_count`：现有磁盘数，从 0 开始编号。
- `added_disks`：新增磁盘数；也可用 `new_disk_count` 表示扩容后的总盘数。
- `chunk_size`：默认块长，单位字节。
- `stripes[]`：旧条带列表。
  - `stripe_id`：条带编号。
  - `disk_ids`、`width`：磁盘顺序与旧条带宽度。
  - `data_blocks[]`：按位序排列的数据块。
  - `parity_block`：校验块。
- 每个块包含 `block_id`、`position`、`disk_id`、`logical_offset`、`length` 和内容。

内容支持 `content_hex`/`data_hex`/`hex`、`content_b64`、`content`、`data`（整数数组）
或 `content_file`。可用顶层 `block_data` 映射按块 ID 集中提供内容。

校验块必须满足：

```text
parity = data[0] XOR data[1] XOR ... XOR data[n-1]
```

数据块不足 `chunk_size` 时按零字节补齐。缺失任意一个数据块时：

```text
missing_data = parity XOR all_other_data
```

缺失校验块时直接对所有数据块做 XOR。

若需要演示损坏与恢复，块可提供规范内容与物理内容：

```json
{
  "block_id": "s0-d1",
  "content_hex": "50483031",
  "stored_hex": "00000000"
}
```

`content_hex` 是期望内容，`stored_hex` 是迁移时读到的实际内容。工具会检测不一致，并尝试用同条带
其余块恢复；默认写回可恢复块，`--no-repair` 可只报告不修复。

### 快照区间

```json
{
  "snapshots": [
    {
      "snapshot_id": "snap-morning",
      "start": 2,
      "end": 10,
      "read_only": true
    }
  ]
}
```

区间为半开区间 `[start, end)`。只有 `read_only=true` 的区间进入保护清单。迁移产生的新块使用新块
ID，旧块保留，因此快照按旧布局标识读取的内容保持不变。

### 活跃写入位点

```json
{
  "writes": [
    {
      "write_id": "w-alarm-1",
      "sequence": 1,
      "logical_offset": 8,
      "length": 2,
      "content_hex": "ffff"
    }
  ]
}
```

写入按 `(sequence, logical_offset, write_id)` 确定性排序后应用。若写入落在尚未迁移的旧条带，
结果中标记 `handling=migrate_before_write`、所属 `batch_numbers` 和
`requires_migration_before_write=true`；对应批次完成后 `pending_migration=false`。

## 新布局规则

设旧总盘数为 `D`，新增盘数为 `A`，新总盘数为 `D+A`：

- 新数据宽度为 `D+A-1`，新条带宽为 `D+A`。
- 新条带数保持与旧条带数一致。
- 每个旧条带的数据块按旧位序连续放入新条带的数据槽，新增槽保持为空，供后续写入扩展。
- 新条带 `i` 的校验盘为 `(D+A-1-i) mod (D+A)`，数据盘从校验盘后一位开始轮转。
- 全部旧数据块只读一次，随后按新条带数据块 XOR 重算校验。

因此新增容量按“新增数据盘数 × 旧条带数 × 块长”增长，同时旧数据均保留逻辑偏移。

受影响原因包括：

- `width_change`：条带宽度变化。
- `position_reorder`：数据块位序或落盘变化。
- `parity_disk_change`：校验块更换磁盘。

## 输出报告

`--out-dir` 下生成：

- `affected_stripes.json`：受影响旧条带、原因和新条带映射。
- `migration_plan.json`：按条带数与字节上限切分的批次计划。
- `new_layout.json`：新条带映射、空数据槽和块哈希。
- `hash_report.json`：迁移前后哈希、四类状态及恢复结果。
- `snapshot_protection.json`：快照保护区间、保护块和前后内容哈希。
- `capacity_ledger.json`：容量、迁移量、重算校验数量与保护块数量账目。
- `recovery_report.json`：可恢复/不可恢复条带。
- `anomaly_ledger.json`：按原因、条带和块位归类的异常账目。
- `expansion_result.json`：完整汇总，包括活跃写入处理结果与异常清单。

哈希报告状态：

- `consistent`：目标块哈希与期望哈希一致。
- `inconsistent`：初始哈希不一致；`final_status` 表示恢复后的状态。
- `missing`：块缺失。
- `snapshot_only`：旧块仅为只读快照保留，不参与活跃映射。

报告同时给出 `before_hash`、`after_hash`、`expected_hash` 和条带级恢复结论。

## SQLite 持久化

默认数据库为 `volume_expansion.db`。主要表：

- `runs`：卷、源/目标布局版本、输入指纹和运行状态。
- `layouts`、`stripes`：源布局和目标布局。
- `batch_plans`、`batch_positions`：批次计划、已完成条带、已完成数据块、校验状态和下一起点。
- `block_hashes`：逐块哈希报告。
- `snapshot_protections`：快照保护清单。
- `capacity_ledgers`：容量账目。
- `recovery_results`、`parity_changes`、`anomaly_blocks`、`active_write_outcomes`：恢复、校验差异、
  异常和活跃写入处理账目。

`hash_report`、`snapshot_protection`、`batch_offsets`、`migration_batches` 是便于查询的视图。

同一卷如果已存在更高目标版本，旧版本运行会返回退出码 `3`，不会执行任何批次或覆盖新记录。同一目标
版本若输入指纹或源布局版本不同，也会拒绝覆盖原有位点。

退出码：`0` 成功（含仅完成部分批次），`1` 扩容错误，`2` 输入错误，`3` 布局版本/位点冲突。

## 测试

```bash
pytest -q
```

测试覆盖：

- 新映射、容量增长和逐块哈希。
- 快照 COW 与区间内容一致性。
- 单块恢复与多块不可恢复。
- 中断后从 SQLite 位点续跑。
- 不同批次计划下的最终映射和哈希确定性。
- 新旧布局版本冲突拒绝。

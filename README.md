# 听觉实验 WAL 恢复内核

这是一个只用 Python 3 标准库（`sqlite3`、`struct`、`hashlib`、`json` 等）实现的本地可运行恢复内核。它包含确定性实验事件生成器、页级自定义 WAL 解析与回放器、事务原子性处理、目标时刻基线核对、误删窗口清单、不可变恢复快照和诊断视图。

## 场景语义

生成器把误删操作建模为一个 `BEGIN ... DELETE FROM play_events ... COMMIT` 事务：

- `deletion_time`：误删事务开始时刻。
- `recovery_target_time`：恢复目标，位于误删事务开始之后、提交之前。
- 回放严格停在目标时刻；目标时刻内已提交的事务全部落地。
- 到目标时刻仍未提交的误删事务被整体丢弃，因此快照保留误删前的合法记录。
- 误删开始到目标之间已提交的播放事件单独列出，供研究员人工确认是否继续用于实验分析。
- 目标之后、提交时间为目标之后的记录均不会进入快照或误删清单。

生成器同时构造一个已回滚事务和一个在目标时刻仍未提交的普通事件事务，用于验证回滚和未提交页面不会产生任何部分写入。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-761
./lab-recovery demo
```

等价的模块入口：

```bash
python3 -m recovery_kernel demo --scenario artifacts/lab-scenario
```

`demo` 依次执行生成、恢复和诊断。默认输出：

```text
artifacts/lab-scenario/
├── base_backup.sqlite3          # 基础备份
├── wal/
│   ├── segment-0001.wal ...     # 页级 WAL 日志段
│   └── wal_timeline.json        # 仅含可用段的逻辑时刻索引
├── operation_log.json           # 误删时刻、目标时刻、误删提交时刻
├── expected_recovery.json       # 生成器真值基线
├── truth_target.sqlite3         # 独立真值库，供交叉验证
├── play_events.jsonl
├── audio_measurements.jsonl
├── terminal_dim.csv
├── manifest.json
├── diagnostics.json
├── diagnostics.txt
└── recoveries/
    ├── registry.jsonl           # 每次恢复的审计记录
    ├── latest.json
    └── run-0001/
        ├── snapshot.sqlite3     # 独立恢复快照
        └── recovery_report.json
```

再次执行 `recover --target 18000` 会创建 `run-0002`，不会覆盖 `run-0001` 的快照。

## 独立命令

```bash
# 确定性生成；同一 seed 的产物逐字节一致
python3 -m recovery_kernel generate --seed 20261203 --force

# 恢复；target 可为 auto、逻辑毫秒 tick 或 ISO-8601 时间
python3 -m recovery_kernel recover --target auto
python3 -m recovery_kernel recover --target 2026-12-03T08:00:18.000Z

# 诊断最近一次恢复，或指定 run
python3 -m recovery_kernel diagnose
python3 -m recovery_kernel diagnose --run-id run-0002

# JSON 输出
python3 -m recovery_kernel recover --json
python3 -m recovery_kernel diagnose --json
```

## WAL 格式与校验

每个 `segment-NNNN.wal` 由 88 字节段头和连续记录组成：

```text
segment header:
  magic(8) version(2) header_size(2) segment_id(4) record_count(4)
  payload_length(8) created_epoch(8) reserved(20) sha256(32)

record:
  magic(4) record_length(4) payload_length(4) type(1) flags(1)
  txn_id(8) logical_time(8) page_no(4) page_size(4) sha256(32) payload
```

解析器会拒绝并在时间线索引中排除以下日志段：

- 段头校验和不匹配、版本或 magic 错误。
- 文件长度小于或大于段头声明的 payload 长度。
- 记录 magic、记录长度、payload 长度、事务 ID 或逻辑时刻字段损坏。
- 记录校验和不匹配。
- 页号不在 `1..page_limit`，页大小不等于基础备份页大小。
- 页面记录 payload 长度与页大小不一致。
- 实际记录数、实际 payload 与段头声明不一致。

生成器会故意构造一个校验和损坏段和一个截断段。它们出现在恢复目标之后，因此诊断会列出它们，但不会污染目标时刻之前的时间线。

## 事务回放规则

1. `BEGIN` 创建事务缓冲区，不写快照。
2. `PAGE` 只写入缓冲区；重复页或没有活动事务的页记录会中止恢复。
3. `COMMIT` 才把该事务的全部页面原子写入快照。
4. `ROLLBACK` 立即丢弃该事务缓冲区。
5. 到达目标时刻后，所有仍未提交的事务缓冲区全部丢弃。
6. 时间线按 `(logical_time, segment_id, record_index)` 排序；目标时刻内的记录全部处理，首个 `logical_time > target` 的记录不处理。

恢复报告记录实际终点逻辑时刻、终点段编号、首个越界记录、已提交事务、已回滚事务和停止时被丢弃的活动事务。

## 校验和与验收

`play_events`、`audio_measurements`、`terminals` 三张表分别按主键排序，对规范化 JSON 行进行长度前缀 SHA-256，得到内容校验和。恢复报告和诊断视图同时展示：

- 实际记录数、目标基线记录数、差值。
- 实际内容校验和、目标基线校验和。
- 逐表一致/偏差结论。
- 误删窗口事件条数及逐条终端号、逻辑时刻、事件摘要。
- 不可用 WAL 段及具体错误。
- 快照 SQLite `quick_check` 结果。

默认样本验收结果为三表全部一致、误删窗口 6 条合法已提交事件、2 个不可用日志段、恢复判定可继续实验分析。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖确定性复现、目标边界截断、事务未提交/回滚隔离、坏段拒绝、逐表基线核对、误删清单、诊断视图以及重复恢复不覆盖旧快照。

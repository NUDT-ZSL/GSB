# 种质保存库精简卷准入核算

本项目从本地 JSON 读取池、卷、快照/克隆事件和资料副本写入请求，按统一规则
重放时间线，输出超额承诺、逐事件保留量与水位、逐请求准入裁决、耗尽记录、
扩容建议、独立参考准入器比对和新增快照后的增量重算审计。全部实现仅使用
Python 标准库（`sqlite3`、`json`、`dataclasses`，以及 `argparse`、`random`、
`unittest` 等标准模块），无需安装第三方包。

## 快速开始

```bash
# 生成固定种子样本（默认 20261208）
python3 -m germplasm_pool generate --seed 20261208 \
  --out configs/sample_scenario.json

# 主流程 + 独立参考准入器 + 增量审计
python3 -m germplasm_pool run --config configs/sample_scenario.json --summary

# 只运行独立参考准入器并比对
python3 -m germplasm_pool reference --config configs/sample_scenario.json --strict

# 只运行新增快照后的增量重算审计
python3 -m germplasm_pool incremental --config configs/sample_scenario.json --strict

# 持久化到 SQLite
python3 -m germplasm_pool persist --config configs/sample_scenario.json \
  --db data/ledger.sqlite3 --run-id demo-run

# 回读整次运行、某批次或某请求的账目
python3 -m germplasm_pool recall --db data/ledger.sqlite3 --run-id demo-run --batch B1
python3 -m germplasm_pool recall --db data/ledger.sqlite3 --run-id demo-run --request-seq 5
python3 -m germplasm_pool list-runs --db data/ledger.sqlite3

# 全量测试
python3 -m unittest discover -s tests -v
```

`run` 默认输出完整 JSON，加 `--summary` 输出精简结论，`--no-incremental` 跳过
增量审计。`run`、`reference`、`incremental` 的 `--strict` 在发现不一致时返回
退出码 2，适合验收脚本使用。

## 核算模型

为避免“声明容量”“保留量”“物理余量”混用，项目固定以下语义：

- `P`：池物理容量 `pool.physical_capacity_bytes`。
- `C_i`：卷 `i` 的声明容量；`D = sum(C_i)` 为池级声明占用。
- `overcommit_ratio = D / P`，用 `Decimal` 输出六位小数，例如 `1.875000`。
- `R_t`：截至时刻 `t`，快照与克隆事件累计保留的旧块字节；该部分不能用于新写入。
- `W_t = P - R_t`：容量水位，即未被保留事件占用、可承载新写入的物理容量。
- `A_t`：截至时刻 `t` 已准入写入累计字节。
- `M_t = W_t - A_t = P - R_t - A_t`：当前预留余量（新写入还能使用的字节）。

因此任一时刻都有：

```text
R_t + W_t == P
R_t + A_t + M_t == P
```

事件时间线按 `(batch_seq, event_seq)` 排序；同一批次先应用保留事件，再处理
该批写入请求。写入请求先按 `batch_seq` 升序，再按卷优先级降序，同优先级按
`request_seq` 升序稳定排序。

### 裁决状态

- `ADMIT`：`M_before >= request.bytes`，写入占用余量。
- `REJECT`：余量不足，但当前余量仍高于耗尽阈值；记录回退，不占用余量。
- `NEEDS_EXPANSION`：余量不足，且 `M_before <= exhaustion_threshold_bytes`；
  标记必须扩容，记录回退与受影响卷。

每条非 `ADMIT` 裁决还带有 `requires_expansion = true`，并进入扩容建议与
回退记录；`NEEDS_EXPANSION` 另带 `needs_expansion = true`，表示裁决时已处于
耗尽边界。

耗尽时刻是第一次满足 `M_after <= exhaustion_threshold_bytes` 的事件或请求。
阈值为 `0` 时，把余量恰好写到 `0` 的写入也算作“恰好耗尽”。`run` 输出中的
`exhaustion` 包含触发类型、触发序号、批次、卷、余量、保留量、水位、受影响卷、
后续被拒请求和全部回退记录。

### 扩容建议

若存在未准入请求，先计算“全部请求均可准入”所需的最小物理池：

```text
peak_required = max_t (R_t + 累计请求字节_t)
extra = max(0, peak_required - P, 被拒请求字节总和)
```

再用同一排序规则和扩容后的池重放，验证此前所有未准入请求都变为 `ADMIT`。
各卷建议扩容量先覆盖该卷自己的被拒字节，剩余部分按
`declared_capacity_bytes × 优先级名次` 加权分配（最大余数法取整），所以各卷
建议量之和严格等于总扩容量。

## JSON 配置格式

配置示例（完整文件见 `configs/sample_scenario.json`）：

```json
{
  "seed": 20261208,
  "description": "...",
  "pool": {
    "physical_capacity_bytes": 268435456,
    "exhaustion_threshold_bytes": 0
  },
  "volumes": [
    {
      "volume_id": "VOL-A",
      "declared_capacity_bytes": 201326592,
      "priority": 3
    }
  ],
  "retention_events": [
    {
      "event_seq": 1,
      "batch_seq": 0,
      "volume": "VOL-A",
      "kind": "snapshot",
      "retained_bytes": 16777216
    }
  ],
  "write_requests": [
    {
      "request_seq": 3,
      "batch_seq": 1,
      "batch": "B1",
      "volume": "VOL-A",
      "bytes": 75497472,
      "write_type": "cold_backup"
    }
  ],
  "incremental_snapshot": {
    "event_seq": 99,
    "batch_seq": 3,
    "volume": "VOL-C",
    "kind": "clone",
    "retained_bytes": 6291456
  }
}
```

字段别名：卷可用 `id`，事件/请求可用 `volume` 或 `volume_id`，请求可用
`batch` 或 `batch_label`，事件可用 `seq` 代替 `event_seq`。`incremental_snapshot`
是待审计的“新增事件”，不放入基线 `retention_events`；增量审计会把它插入
指定批次，仅重算该批次及之后的请求。

若请求只提供字符串 `batch` 而没有 `batch_seq`，加载器会按批次标签首次出现
顺序分配稳定的批次序号；数值型 `batch` 可直接作为批次序号。

## 独立参考准入器与差异分类

`germplasm_pool/reference.py` 不调用主流程的状态推进函数。它在每个请求处
从事件列表重新求和保留量、从已裁决列表重新求和已准入字节，再独立计算
水位与余量。`comparison.py` 逐请求比较：

- 裁决状态；
- 余量前后、缺口；
- 保留量、水位、已准入字节前后；
- 卷保留字节与请求序号。

首个不一致会输出两侧账目依据，并分类：

- `retention_accounting`：全局保留量或水位不一致；
- `priority_ordering`：请求顺序或卷不一致；
- `admission_arithmetic`：排序与保留账目一致，但准入算术不一致；
- `sequence_length`：两侧请求数量不同。

## 增量重算

新增事件落在批次 `X` 时，前缀为所有 `batch_seq < X` 的请求，直接复用基线
裁决；从批次 `X` 起重新应用事件和请求，重新计算保留量、水位、余量和裁决。
随后与包含新增事件的完整重算逐请求比较，输出：

- `reused_request_seqs` / `recomputed_request_seqs`；
- `reused_count` / `recomputed_count`；
- `consistent`、`mismatch_request_seqs`、`first_mismatch`；
- `affected_batch_state_after_events`（新事件应用后的保留量、水位、余量）；
- 基线、增量、全量三者的最终余量/水位；
- `recomputed_decisions`（受影响请求的实际增量账目）。

## SQLite 持久化与回读

`persist` 创建以下表：

| 表 | 内容 |
| --- | --- |
| `runs` | 运行摘要、比率、最终余量、耗尽触发、完整报告 JSON |
| `pool_volumes` | 卷声明容量、优先级、保留/准入/实际占用与声明余量 |
| `retention_events` | 每事件保留清单、水位前后、余量前后 |
| `write_decisions` | 逐请求裁决、余量、保留量、水位、卷账目、完整依据 JSON |
| `waterline_snapshots` | 每个事件和每个请求后的水位/余量快照 |
| `rejections` | 全部未准入请求的回退记录 |
| `exhaustion` | 耗尽时刻、受影响卷、后续被拒请求、回退记录 |
| `expansion_summary` / `expansion_plan` | 扩容总量、验证结果、逐卷建议 |
| `incremental_audit` | 新增事件、复用/重算覆盖、全量核对结果 |

`recall --batch B1` 会复述该批事件、逐条裁决、拒绝原因、是否在该批耗尽以及
扩容计划；`recall --request-seq N` 会返回该请求裁决、水位快照、耗尽和扩容
信息；`recall` 不带筛选参数时返回整次运行（含新增快照覆盖范围）。

## 固定种子样本

默认种子 `20261208` 生成：

- 池物理容量 256 MiB；四个卷声明 192/128/96/64 MiB，总声明 480 MiB；
- 超额承诺率 `1.875000`；
- 批次 0 保留 16 MiB + 4 MiB；批次 4 保留突增 40 MiB；
- 批次 1 集中写入按优先级抢占，低优先级 `VOL-D` 被 `REJECT`；
- 批次 2 的请求 5 写入恰好把余量耗到 `0`，耗尽触发序号为 5；
- 批次 3/5 共 3 条请求被标记 `NEEDS_EXPANSION`；
- 共 4 条回退记录，扩容 136 MiB 后全部未准入请求可准入；
- 新增快照 6 MiB 落在批次 3，复用 5 条请求、仅重算 3 条请求，增量与全量
  一致。

种子只改变可复现的保留字节、事件类型、写入类型和首批请求序号排布；事件顺序、
恰好耗尽边界、优先级抢占和扩容验证保持不变。`configs/sample_scenario.json`
保存了该种子对应的完整配置。

## 项目结构

```text
germplasm_pool/
  models.py       不可变事件/请求/卷模型与校验
  config.py       JSON 读取、规范化和写出
  admission.py    保留时间线、水位、逐请求裁决、耗尽与扩容
  reference.py    独立参考准入器
  comparison.py   逐请求比对与差异分类
  incremental.py  新增快照后的前缀复用与局部重算
  generator.py    固定种子可复现场景生成
  storage.py      SQLite 持久化与批次/请求回读
  analysis.py     主流程编排
  cli.py          命令行入口
tests/            29 个标准库 unittest 分支测试
configs/          本地 JSON 配置
```

## 测试覆盖

测试包括：六位超额承诺率、逐事件恒等式、恰好耗尽、保留突增、优先级抢占、
回退与受影响卷、扩容后全部未准入请求可准入、独立参考一致性与三类差异定位、
增量仅覆盖受影响请求、固定种子复现、同优先级按请求序号稳定排序、SQLite
逐表回读与重复持久化幂等。

# 交换站场头部动态表离线内核

面向车列编组与到发事件分发场景的确定性离线分析工具。工具只使用 Python
标准库，在本机按固定种子生成消息序列，推进编码端/解码端动态表，逐字段判断
头部引用是否可解析，并把阻塞归因到被逐出的表项。适合在站场终端报
`头部字段无法解析`、`到发事件迟到` 后，用同一输入回查当时的表状态与逐出顺序。

## 快速开始

要求 Python 3.10+，不需要安装第三方包。

```bash
# 1. 生成固定种子消息序列（默认 32 条、seed=20261207）
python3 generate_messages.py

# 2. 校验并分析，写出全部回查记录
python3 run_analysis.py \
  --input data/scenario_seed_20261207.json \
  --out artifacts/analysis_seed_20261207

# 或者生成并分析一步完成
python3 main.py demo --out artifacts/demo
```

常用命令：

```bash
python3 main.py generate --seed 20261207 --messages 32 --out data/scenario.json
python3 main.py validate --input data/scenario.json
python3 main.py analyze --input data/scenario.json --out artifacts/replay
python3 -m railcodec analyze --input data/scenario.json --out artifacts/replay

# 手工推算基准：三个 20 字节条目、编码 60 字节/解码 40 字节
python3 main.py analyze --input examples/manual_baseline.json --out artifacts/manual_baseline
```

生成器在省略容量时会把编码端容量设为**首条消息全部动态插入的精确字节数**，
因此首条消息后 `used_bytes == capacity`，第二条消息的首次插入必然触发最旧条目
逐出。默认解码端容量比编码端少 24 字节，用于稳定复现终端容量声明不一致导致的
阻塞。整个生成、推进、归因和配置重算过程均不使用系统时间或未播种随机数。

## 输入格式

最小场景示例：

```json
{
  "schema_version": "railcodec-v1",
  "seed": 7,
  "defaults": {
    "encoder_dynamic_table_capacity": 60,
    "decoder_dynamic_table_capacity": 40,
    "max_table_capacity": 60,
    "insertion_policy": "insert_absent",
    "eviction_policy": "fifo",
    "hot_field_names": ["station-code", "train-id", "job-type"],
    "entry_overhead_bytes": 0,
    "late_threshold_seconds": 90
  },
  "station_configs": [
    {
      "station_code": "BJ-SW-01",
      "encoder_dynamic_table_capacity": 60,
      "decoder_dynamic_table_capacity": 40,
      "max_table_capacity": 60
    }
  ],
  "messages": [
    {
      "message_id": "M1",
      "station_code": "BJ-SW-01",
      "train_id": "G1701",
      "job_type": "formation_change",
      "payload_kind": "load_list",
      "event_time": "2026-12-07T08:00:00Z",
      "received_at": "2026-12-07T08:00:08Z",
      "header_fields": [
        {"name": "station-code", "value": "BJ-SW-01"},
        {"name": "train-id", "value": "G1701"},
        {"name": "job-type", "value": "formation_change"}
      ]
    }
  ]
}
```

配置从 `defaults` 继承到 `station_configs[station_code]`，消息内的
`capacity_declaration` 可再覆盖：

```json
"capacity_declaration": {
  "encoder_dynamic_table_capacity": 60,
  "decoder_dynamic_table_capacity": 40,
  "max_table_capacity": 60
}
```

消息也可以显式给出引用类型，便于手工构造基准：

```json
{"name": "station-code", "value": "BJ-SW-01", "representation": "dynamic", "relative_index": 2}
{"name": "x-yard-protocol", "value": "rail-event-v1", "representation": "static", "static_index": 6}
{"name": "free-text", "value": "manual", "representation": "literal"}
```

未显式指定时，编码器按“静态表精确匹配优先，其次动态表精确匹配，再按插
入策略决定动态插入或字面量”的规则自动选择表示。

## 动态表口径

- 条目字节数：UTF-8 字段名长度 + UTF-8 字段值长度 + `entry_overhead_bytes`。
- 容量：逐出策略固定为 FIFO；容量超限时逐出最旧条目。容量声明可以低于
  `max_table_capacity`，这是合法配置，但会产生一条容量余量警告；容量高于最大
  表容量才是装载错误。
- 插入计数：从 1 开始单调递增。解码端会处理编码端发出的每一条插入指令；
  条目大于解码容量时记录拒绝事件并保留插入序号空洞，以便判定相对索引指向的
  条目“未插入”而不是简单错位。
- 相对索引：`0` 表示最新插入条目，索引越大表示越旧。每次新插入所有旧条目
  相对索引加一；逐出后每张表重新输出当前存活条目的 `relative_index_map` 和
  `entries_oldest_to_newest`，后者同时带 `list_index` /
  `relative_index_from_oldest`；`compact_index_map_from_oldest` 给出逐出后从最旧
  条目开始的紧凑位置表，便于两种索引口径对照。

插入策略：

| 策略 | 行为 |
|---|---|
| `insert_absent` | 动态表无精确匹配时插入；重复热点字段直接引用。 |
| `always_insert` | 非静态字段每次出现都重新插入，用于复现极端抖动/逐出竞争。 |
| `protect_hot` | 只插入 `hot_field_names` 中的热点字段；长尾字段使用字面量。 |
| `literal_only` | 不使用动态表；用于建立零阻塞、零复用下限。 |

## 校验与错误路径

`validate` 检查站场编码、车次编号、作业类型、消息 ID、头部字段、静态索引、
相对索引非负、时间戳、容量整数及 `capacity <= max_table_capacity`。错误和
警告都带消息内字段路径，例如：

- `messages[3].station_code`
- `messages[5].capacity_declaration.encoder_dynamic_table_capacity`
- `messages[6].header_fields[2].relative_index`

运行时动态引用超出当前插入计数、条目已被逐出、解码端拒绝插入、索引指向不同
条目等，会进入 `blocks.jsonl`，并保留字段路径、原相对索引、编码端目标条目、
解码端事件和归因类别。

## 输出记录

`analyze`/`demo` 在输出目录写出：

| 文件 | 内容 |
|---|---|
| `scenario.json` | 规范化输入场景，便于完全重放。 |
| `load_findings.json` | 全部装载错误与警告。 |
| `load_errors.json` / `load_warnings.json` | 按严重级别拆分。 |
| `messages_by_station.json` | 按站场归总的消息清单、容量和头部字段。 |
| `timeline.jsonl` | 每条消息后的编码端/解码端表内容、相对索引表、逐字段解析结果、当条逐出和拒绝。 |
| `evictions.jsonl` | 双端逐出事件：条目名值、字节数、条目插入计数、逐出消息/字段、触发新条目、容量和归因。 |
| `rejections.jsonl` / `decoder_rejections.jsonl` | 条目不满足容量而无法插入的事件。 |
| `blocks.jsonl` | 阻塞字段清单与不可解析原因。 |
| `blocked_messages.json` | 按消息聚合的阻塞清单及当时双端表快照。 |
| `attribution.json` | 按字段名、头部字段集、被逐表项汇总的阻塞次数和归因。 |
| `config_comparison.json` / `.csv` | 各站场容量 × 插入策略的阻塞重算结果。 |
| `recommendations.json` / `.csv` | 每站场推荐参数、相对基线变化和中文依据。 |
| `summary.md` | 人读摘要。 |
| `manifest.json` | 输入指纹、计数和各输出文件 SHA-256。 |

归因类别：

- `insertion_pressure`：热点字段被新的长尾插入挤出，随后又被引用。
- `capacity_shortage`：声明容量无法同时保留所需热点集合，或条目大于容量。
- `state_desynchronization`：相对索引越界或索引指向不同条目。

配置推荐排序依次为：阻塞消息数最少、阻塞字段数最少、双端逐出次数最少、
动态引用复用数最多、容量成本最低、策略偏好。这样不会简单地把“全部字面量”
或“无节制重插”误判为最佳配置。

## 复现与验收

```bash
python3 -m unittest discover -v
```

测试包含手工推算基准：

- 三个 20 字节条目恰好填满 60 字节容量；下一次插入逐出最旧条目，剩余条目的
  相对索引重排为 `{最新:0, 次新:1, 最旧:2}`。
- 解码端容量更小时，热点条目在后续被引用前已逐出，阻塞原因和
  `insertion_pressure` 归因可被逐项核对。
- 同一 seed 重跑生成结果、逐消息表状态、逐出事件和归因表完全一致。

## 代码结构

```text
railcodec/
  model.py         数据模型、静态表、配置与校验发现
  loader.py        输入解析、容量继承与字段路径校验
  generator.py     固定种子消息序列生成器
  dynamic_table.py FIFO 动态表、插入计数、相对索引、逐出/拒绝事件
  engine.py        编解码两侧推进、逐字段解析与阻塞判定
  attribution.py   头部字段集和被逐表项归因
  compare.py       配置网格、指标和推荐
  reporting.py     JSON/JSONL/CSV/Markdown 持久化
  cli.py           命令行
tests/
  test_dynamic_table.py
  test_engine.py
examples/
  manual_baseline.json
```

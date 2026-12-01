# 深海观测网络容量分摊与续传内核

本仓库实现一个可重复运行的多站点中继仿真服务。它把海底站点、岸基节点和中继链路装载为统一有向拓扑，按逻辑时刻推进链路中断/恢复事件，对观测分组做整组容量分配，并在链路故障时只重建受影响的分段。容量账目、逐事件快照和重建结论持久化在 SQLite 中。

## 快速启动

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

python scripts/generate_fixed_seed_data.py
uvicorn app:app --host 127.0.0.1 --port 8000
```

默认数据库为 `data/capacity_ledger.sqlite3`。可以覆盖：

```bash
GSB_DB_PATH=/tmp/deepsea-ledger.sqlite3 uvicorn app:app --port 8000
```

固定种子样本已经提交在 `data/`：

- `data/project.json`：完整工程
- `data/stations.json`、`data/links.json`、`data/groups.json`、`data/events.json`：分项清单

相同种子重新生成会得到逐字节相同的 JSON：

```bash
python scripts/generate_fixed_seed_data.py --seed 20261202
# 等价入口：python generate_data.py --seed 20261202
```

## 数据契约

站点：

```json
{"id": "R1", "relay_limit": 320}
```

链路：

```json
{
  "id": "L05",
  "source": "R1",
  "target": "H1",
  "capacity": 170,
  "delay": 2,
  "health_threshold": 0.55,
  "bidirectional": false
}
```

链路默认按 `source -> target` 有向使用。顶层设置 `"directed": false` 或给单条链路设置 `"bidirectional": true` 可双向使用。链路容量按两个方向共享。

观测分组：

```json
{
  "id": "G001",
  "source": "S1",
  "destination": "DC",
  "length": 60,
  "priority": 9,
  "arrival_time": 0,
  "station_sequence": ["S1", "R1", "H1", "DC"]
}
```

`station_sequence` 是必须经过的站点次序，相邻站点构成一个“分段”。每个分段可以在当前健康拓扑中展开成多跳。未给站序时，整条需求视为一个 `source -> destination` 分段，由确定性最短路展开。

事件：

```json
{"id": "E001", "time": 5, "type": "interrupt", "link_id": "L05"}
{"id": "E002", "time": 8, "type": "restore", "link_id": "L05"}
```

装载器也兼容常见别名，例如 `station_id`、`link_id`、`from`/`to`、`latency`、`bytes`、`arrival` 等。所有必填字段缺失、重复标识、未知端点、非正链路容量都会导致整份工程拒载。

## 分配与续传规则

- 一个观测分组只有在其路径的每个链路段都能完整容纳 `length` 时才提交分配；不做部分分配。
- 同一到达时刻的分组按 `priority` 降序、`group_id` 升序处理。
- 每条链路已占用容量等于当前活动分组在该链路上的分配量之和。
- 每个站点按“每个分组经过一次”计入一次 `length`，站点总占用不得超过 `relay_limit`。
- 选路代价依次为总时延、跳数、站点/链路标识序列，因此结果不依赖 Python 哈希顺序。
- 中断事件只改变目标链路的健康和可用容量，并反推活动分组中经过该链路的分段；只替换这些分段，未受影响的分段原样保留。
- 重建分段不允许重复站点或链路，首尾必须等于该分段原始终点；整组路径必须首尾等于分组原始终点且无环。
- 恢复事件重置链路健康状态，并从声明容量重新扣除当前活动占用后继续。
- 无法完成的分组只保留一个 `primary_cause`：
  - `CAPACITY_INSUFFICIENT`
  - `PATH_UNREACHABLE`
  - `LINK_HEALTH_UNQUALIFIED`

原因同时携带 `segment_index` 和首个不满足条件的 `link_id` 或 `station_id`。

## HTTP 接口

### 装载

```bash
curl -s -X POST http://127.0.0.1:8000/api/projects/load \
  -H 'Content-Type: application/json' \
  -d '{"project_path":"data/project.json","project_id":"demo","reset":true}'
```

也可以直接提交 `{"stations": [...], "links": [...], "groups": [...], "events": [...]}`，或用 `source_dir` 指向一个包含 `project.json` 的目录。重复提交同一 `project_id` 和同一内容会返回已装载状态；内容不同返回 `PROJECT_ID_CONFLICT`。`"reset": true` 会清空该工程旧账目后重新装载。

装载完成后，`arrival_time <= 0` 的分组会立即按竞争规则分配；后续分组在 `advance` 推进到其到达时刻（或最终结算）时分配。

### 推进事件

推进全部剩余事件并完成最终重建：

```bash
curl -s -X POST http://127.0.0.1:8000/api/projects/demo/advance \
  -H 'Content-Type: application/json' -d '{}'
```

每次只推进一个事件：

```bash
curl -s -X POST http://127.0.0.1:8000/api/projects/demo/advance \
  -H 'Content-Type: application/json' -d '{"count":1}'
```

也可在请求体里直接给出事件：

```json
{
  "events": [
    {"id": "X1", "time": 50, "type": "interrupt", "link_id": "L05"}
  ],
  "finalize": false
}
```

同一 `event_id` 和同一内容重复提交会被幂等跳过；同一 `event_id` 被赋予不同内容会返回 `EVENT_ID_REUSED`。

推进响应包含：

- `steps`：每个事件的受影响分组、受影响分段索引、旧占用、局部重建结果、重试结果。
- `deferred`：当前被推迟的分组与对应链路段/站点原因。
- `unreachable`：最终无法回传的分组，每个只有一个主因。
- `ledger`：推进后的完整容量账目。
- `ledger_digest`：规范 JSON 的 SHA-256。

### 查询容量账目

```bash
curl -s http://127.0.0.1:8000/api/projects/demo/ledger
curl -s 'http://127.0.0.1:8000/api/projects/demo/ledger?step=5'
```

`step` 是已推进事件数。逐事件快照保存于 SQLite 的 `snapshots` 和 `event_results` 表。

账目中每个活动分段的每个 hop 都有：

- `link_id`、`from_station`、`to_station`
- `allocation`
- `link_capacity`
- `link_remaining_after`
- 两端站点剩余中继容量

顶层 `links` 和 `stations` 分别给出最终已占用及剩余容量。

### 全量重建比对

```bash
curl -s -X POST http://127.0.0.1:8000/api/projects/demo/rebuild/compare
```

全量重建从原始拓扑开始，独立重放已提交事件序列，不读取局部续传账目。完成后逐分组、逐分段、逐 hop 比对。一致时：

```json
{
  "consistent": true,
  "first_divergence": null
}
```

不一致时 `first_divergence` 给出首个分歧的 `group_id`、`segment_index`、`hop_index`、`link_id`、`incremental_allocation` 和 `full_rebuild_allocation`。报告持久化在 `rebuild_reports` 表。

### 其他查询

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/api/projects
curl -s http://127.0.0.1:8000/api/projects/demo/events
curl -s http://127.0.0.1:8000/api/projects/demo/deferred
curl -s http://127.0.0.1:8000/api/projects/demo/unreachable
```

## 统一错误结构

装载或推进错误统一返回：

```json
{
  "error": {
    "code": "LINK_ENDPOINT_NOT_FOUND",
    "message": "link L references unknown target station MISSING",
    "field": "links[0].target",
    "location": "links[0].target",
    "details": {"link_id": "L", "station_id": "MISSING"},
    "errors": []
  },
  "code": "LINK_ENDPOINT_NOT_FOUND",
  "error_code": "LINK_ENDPOINT_NOT_FOUND",
  "field": "links[0].target",
  "location": "links[0].target"
}
```

顶层 `code`/`field` 与 `error.code`/`error.field` 同时存在；`errors` 保存同一次校验发现的全部字段错误。只要存在一个错误，工程不会被写入数据库。

## SQLite 持久化

核心表：

- `projects`：工程、已提交事件、规范账目 JSON、摘要。
- `snapshots`：每个事件步及最终状态的账目快照。
- `event_results`：逐事件局部重建和推迟明细。
- `link_ledger`、`station_ledger`、`allocation_ledger`：可直接 SQL 核对的逐链路/站点/分组分段占用。
- `deferred_ledger`、`unreachable_ledger`：唯一主因清单。
- `rebuild_reports`：全量重建比对结论。

账目写库前统一按 JSON 键排序并去除空白，因此同一工程、同一事件序列的 `ledger_json` 和 `ledger_digest` 可逐字节复现。

## 验收测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖：

- 每个事件后链路和站点分配不超过上限。
- 中断受影响分段与按链路从事件前账目反推的集合一致。
- 整组分配、路径无环、首尾端点保持一致。
- 不可达分组只有一个主因。
- 重复推进和重复查询账目一致。
- 批量推进与分段推进的最终账目一致。
- 恢复续传后与独立全量重建逐段一致。
- 装载错误使用统一结构并拒绝整份工程。

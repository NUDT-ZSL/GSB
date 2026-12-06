# 桌游会话事件聚簇与回放工具

本工具把多桌同步试玩的会话与状态事件归一为统一聚簇键
`(session_id, logical_time, event_seq)`，按会话时间连续性重排并装入固定容量页，
同时提供范围回放、页访问局部性报告、增量局部重排、sqlite3 追溯索引和确定性样本。

实现只依赖 Python 3 标准库：`sqlite3`、`argparse`、`json`、`random`、`os`。

## 快速开始

```bash
python3 boardgame_cluster.py generate --out-dir sample_output --seed 20261207 --page-capacity 8
python3 boardgame_cluster.py build --data-dir sample_output --out-dir sample_output
python3 boardgame_cluster.py replay --data-dir sample_output --out-dir sample_output --session S01
python3 boardgame_cluster.py replay --data-dir sample_output --out-dir sample_output --session S02
python3 boardgame_cluster.py replay --data-dir sample_output --out-dir sample_output --session S03 --from-time 205 --to-time 218
python3 boardgame_cluster.py report --data-dir sample_output --out-dir sample_output
python3 boardgame_cluster.py repack --data-dir sample_output --out-dir sample_output
python3 boardgame_cluster.py trace --out-dir sample_output --event-seq 13 --event-type resolve_rule --session S03
python3 boardgame_cluster.py verify --out-dir sample_output
```

`verify` 的汇总写入 `sample_output/acceptance_report.json`。当前固定种子样本的
初始布局为 52 条事件、7 个容量为 8 的页；增量批次新增 16 条事件，只重建第 7 至
9 页，第 1 至 6 页保持原顺序与页内位置。

## 输入数据

`generate` 产出以下样本：

- `sessions.json`：会话表，包含两桌交替会话 S01/S02 与单桌连续会话 S03。
- `events.json`：初始状态事件流，按 `arrival_seq` 追加，S01/S02 交错到达。
- `generation_manifest.json`：固定种子、每个会话真实逻辑时刻顺序、事件序号集合、
  聚簇页基准、到达顺序页数与页数下降基准。
- `append_bundle.json`：新增同步试玩批次，包含 S03 后续事件与新会话 S04。
- `events_append.json`、`sessions_append.json`：增量批次的可读拆分副本。

事件核心字段：

```json
{
  "arrival_seq": 1,
  "session_id": "S01",
  "logical_time": 100,
  "event_seq": 1,
  "event_type": "draw_card",
  "action_result": "success",
  "player": "P2"
}
```

## 校验规则

`build` 在任何聚簇之前执行以下校验，错误记录不会进入布局：

- `missing_session_reference`：事件会话编号不在会话表。
- `duplicate_event_seq`：同一会话内事件序号重复。
- `logical_time_regression`：同一会话按到达顺序比较，逻辑时刻倒退。
- 额外校验重复会话编号、重复到达序号和事件字段结构。

每条错误均含 `record_position`、`original_position`、原始记录快照、
`excluded_from_clusters: true`，完整清单写入 `validation_report.json`。

可通过参数主动注入错误并检查清单：

```bash
python3 boardgame_cluster.py build \
  --data-dir sample_output \
  --out-dir sample_output/error_case \
  --inject-missing-session \
  --inject-duplicate-event \
  --inject-time-regression
```

## 主要产物

- `layout.json`：当前聚簇布局、事件到页号/页内位置映射、每页会话集合与事件序号区间。
- `layout_initial.json`：初始全量布局快照。
- `field_provenance.json`：每个事件字段及其值、原始来源位置和聚簇角色。
- `field_provenance_after_repack.json`：增量重排后覆盖当前全部事件的合并来源清单。
- `replay_<会话>.json`：时间范围回放视图、读取页、页跨度与顺序核对。
- `locality_report.json`：每会话聚簇页数/跨度、原始到达页数/跨度、下降量及热点页。
- `layout_before_repack.json`、`layout_after_repack.json`、`layout_full_repack.json`：
  增量前、增量后与同事件集全量重排快照。
- `repack_result.json`：受影响页、未受影响页保持性、受影响事件映射与追加批次基准。
- `repack_page_comparison.json`：增量布局与全量布局的逐页结论和逐页事件 UID 列表。
- `trace_index.sqlite3`：跨场次持久化追溯索引。
- `acceptance_report.json`：最终 10 项验收结果。

每个聚簇页都包含 `capacity`、`event_count`、`session_ids`、`event_seq_range`、
`session_event_seq_ranges` 与连续唯一页内槽位 `slots`。

## 回放与局部性

回放命令只读取命中请求逻辑时刻范围的页，并严格按页号、页内槽位顺序过滤目标会话。
输出的 `events` 包含事件序号、事件类型、行动结果、产生玩家、逻辑时刻、页号和槽位。

局部性报告用相同容量对原始 `arrival_seq` 流做独立分页，比较同一会话在聚簇布局与
原始布局中需要读取的去重页数。固定种子样本中：

| 会话 | 构成 | 聚簇页 | 到达页 | 下降 |
| --- | --- | ---: | ---: | ---: |
| S01 | 两桌交替 | 3 | 5 | 2 |
| S02 | 两桌交替 | 3 | 5 | 2 |
| S03 | 单桌连续 | 2 | 2 | 0 |

第 3 页同时驻留 S01/S02，报告会将其列为跨会话热点页。

## 增量重排与索引

`repack` 从 `append_bundle.json` 追加事件，仅重建发生变化的首尾页区间，复用稳定前缀
（必要时也复用稳定后缀）。未受影响页直接沿用原页对象，并逐页核对事件顺序和槽位
保持不变。同一完整事件集会再生成一次全量布局，逐页比较状态写入
`repack_page_comparison.json`，不只给出总体布尔值。

追溯索引按 `event_seq + event_type` 查询，并可用 `--session`、`--logical-time` 收窄：
返回 `page_no`、`slot`、`arrival_seq`、逻辑时刻和当前布局修订号。局部重排后索引行
按新页号/槽位同步更新，`verify` 会逐事件核对 sqlite3 行与当前布局映射一致。

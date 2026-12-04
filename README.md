# 风场载荷分片归档查询

本项目仅使用 Python 3 标准库，实现一个可重复复核的本地分片归档实验：

- 按叶片编号、测点和采集时刻组成有序索引键；
- 每个分片按索引键有序存放候选记录；
- 对全部分片执行 `heapq` 多路归并；
- 用版本向量偏序裁决同一索引键的后继版本或并发版本；
- 处理有效与非有效墓碑；
- 对超时或不可用分片给出部分结果、精确散列区间和缺失账目；
- 提供逐键诊断、独立线性基准和自动守恒核验。

不需要安装第三方包，也不需要外部数据库或服务。

## 快速开始

仓库已包含固定种子 `20261205` 生成的样例：

```bash
python3 generate.py
python3 query.py \
  --image data/sample/shards.json \
  --query data/sample/query.json \
  --output data/sample/result.json
python3 diagnose.py \
  --image data/sample/shards.json \
  --query data/sample/query.json \
  --blade-id 3 --point P03 \
  --output data/sample/diagnostics.json
python3 baseline.py \
  --image data/sample/shards.json \
  --query data/sample/query.json \
  --output data/sample/baseline.json
python3 verify.py \
  --image data/sample/shards.json \
  --query data/sample/query.json \
  --output data/sample/verification.json
```

也可以直接运行：

```bash
make demo
```

`verify.py` 在失败时返回非零退出码。标准库测试：

```bash
python3 -m unittest discover -s tests -v
```

## 目录

```text
generate.py                 确定性映像和请求生成入口
query.py                    查询入口
diagnose.py                 指定叶片编号和测点的逐键裁决诊断
baseline.py                 不使用多路归并的独立线性基准
verify.py                   查询结果、键序、裁决和账目核验
wind_archive/
  generator.py              固定种子生成器
  layout.py                 sha256 散列分区
  model.py                  格式解析、索引键和查询过滤
  versioning.py             版本向量偏序、墓碑和胜出规则
  query_engine.py           多路归并、缺失分片和贡献账目
  baseline.py               逐分片顺序全读的人工合并基准
  diagnostics.py            逐键诊断视图
  verification.py           自动核验器
data/sample/
  shards.json               固定种子分片映像
  query.json                配套查询请求
  result.json               查询结果
  baseline.json             独立基准
  diagnostics.json          叶片 3、测点 P03 诊断
  verification.json         核验报告
tests/test_wind_archive.py  标准库单元测试
```

## 固定种子生成器

默认参数如下：

```bash
python3 generate.py \
  --seed 20261205 \
  --blade-range 1:12 \
  --point-range P01:P06 \
  --start-time 2026-01-01T00:00:00Z \
  --end-time 2026-01-03T00:00:00Z \
  --versions 3 \
  --tombstone-ratio 0.25 \
  --shards 5 \
  --unavailable-shards shard-03 \
  --unavailable-status timeout \
  --output-dir data/sample
```

生成器只使用 `random.Random(seed)`、固定顺序的键槽、稳定的散列函数和排序后的 JSON，输出不含当前时间或随机运行标识，因此同一组参数重复运行会逐字节一致。参数 `--unavailable-shards ""` 可生成全部分片可用的映像。

当前样例共有 288 条物理记录、96 个查询索引键；`shard-03` 模拟超时后可见 236 条候选记录，得到 86 条可见结果和 10 条有效墓碑过滤键。裁决分支同时包含 83 个版本后继裁决、13 个并发冲突裁决、10 个有效墓碑和 10 个未生效墓碑。

生成器会主动把同一索引键的不同版本或历史副本放到不同分片，用于覆盖平台迁移与版本散落场景。分片的规范归属仍由叶片编号加测点散列决定，缺失分片的责任区间也按该规范分区报告。

## 映像格式

顶层：

```json
{
  "format": "wind-archive-shards/v1",
  "shard_count": 5,
  "metadata": {"seed": 20261205},
  "shards": []
}
```

每个分片：

```json
{
  "shard_id": "shard-00",
  "priority": 0,
  "hash_partition": {
    "algorithm": "sha256",
    "domain": "blade_id:point",
    "separator": "U+001F",
    "space": 4096,
    "start": 0,
    "end": 819,
    "end_inclusive": false
  },
  "records": []
}
```

散列桶计算：

```text
bucket = int(sha256(str(blade_id) + "\x1f" + point).hexdigest()[:8], 16) % 4096
```

分片的 `[start, end)` 区间覆盖完整 `0..4096` 桶空间，不重叠、不留空。`priority` 数字越小优先级越高。

记录：

```json
{
  "blade_id": 3,
  "point": "P03",
  "collected_at": "2026-01-01T01:53:28Z",
  "load_value": 377.159,
  "version_vector": {"writer-2": 3},
  "tombstone": false,
  "logical_time": 1206
}
```

所有采集时刻会规范化为 UTC 的 ISO-8601 字符串。索引键及字典序为：

```text
(blade_id 升序, point 字典序, collected_at UTC 升序)
```

装载时会逐分片验证记录确实按该键序存放；乱序映像会直接报错，不会被静默排序或跳过。

## 查询请求

```json
{
  "format": "wind-archive-query/v1",
  "blade_id_range": {"start": 1, "end": 12},
  "time_range": {
    "start": "2026-01-01T00:00:00Z",
    "end": "2026-01-03T00:00:00Z"
  },
  "points": ["P01", "P02", "P03", "P04", "P05", "P06"],
  "unavailable_shards": [
    {
      "shard_id": "shard-03",
      "status": "timeout",
      "reason": "simulated shard timeout"
    }
  ]
}
```

叶片编号和时刻区间均包含端点，测点集合精确匹配。也可在命令行追加或覆盖不可用分片：

```bash
python3 query.py ... \
  --unavailable-shard shard-02 \
  --unavailable-status timeout \
  --unavailable-reason "query path timeout"
```

## 裁决规则

### 版本向量

缺失节点分量按 `0` 处理。若 `A` 的所有分量均不小于 `B`，且至少一个分量严格大于 `B`，则 `A` 是 `B` 的后继版本，`B` 被淘汰。若没有任何一方的分量满足该条件，则为并发冲突；两个完全相同的版本向量也按并发冲突处理。

### 并发冲突

所有未被其他候选支配的候选构成最大版本集合。胜出排序为：

```text
(分片 priority 升序, logical_time 降序, shard_id 升序,
 规范化记录内容作为最终稳定兜底)
```

因此同一键的胜出者不依赖分片遍历顺序或堆内的偶然顺序。

### 墓碑

- 若最终胜出记录是非墓碑记录，该键输出为可见结果；被淘汰的墓碑记录会标记为未生效。
- 若墓碑支配全部非墓碑版本，则整个键被过滤；账目将胜出墓碑记为 `tombstone_filtered_rows`。
- 若同一键存在版本向量更高、支配墓碑的非墓碑记录，则非墓碑记录胜出，墓碑原因记录为 `tombstone_ineffective_superseded_by_newer_live_version`。
- 若并发墓碑在优先级或逻辑时刻裁决中输给非墓碑记录，原因记录为 `tombstone_ineffective_concurrent_resolution_lost`。
- 单个墓碑记录也会触发墓碑过滤。

## 查询输出

`result.json` 的主要字段：

- `results`：逐键唯一的可见胜出记录，严格按索引键升序；
- `merged_keys`：归并后的全部索引键，包括被墓碑过滤的键，严格升序且无重复；
- `version_resolutions`：所有同键多版本的候选比较矩阵、胜出者、被淘汰版本、来源分片和淘汰原因；
- `tombstone_filters`：被过滤的键、有效墓碑来源及被覆盖的可见版本；
- `tombstone_resolutions`：所有含墓碑键的有效或未生效结论；
- `shard_contributions`：逐分片候选、最终结果、版本淘汰、墓碑过滤和合计账目；
- `missing_shards`：缺失分片、状态、原因、责任散列分区和受影响查询键范围；
- `accounting`：全局账目守恒结果；
- `summary`：部分结果标记、行数、键数、胜负行数及守恒状态。

所有分片都会出现在 `shard_contributions` 中。不可用分片不是零贡献的成功空结果，而是：

```json
{
  "shard_id": "shard-03",
  "status": "unavailable",
  "candidate_rows": null,
  "result_rows": null,
  "version_eliminated_rows": null,
  "tombstone_filtered_rows": null,
  "conserved": null,
  "missing_status": "timeout"
}
```

此时 `partial=true`，且全局守恒只对可用分片的实际读取结果计算。

### 缺失范围

缺失分片报告包含映像中真实的半开散列区间，例如 `[2457, 3276)`，并列出查询叶片范围与测点集合中真正散列到该区间的叶片编号连续段：

```json
{
  "shard_id": "shard-03",
  "hash_partition": {"start": 2457, "end": 3276},
  "affected_query_keys": {
    "blade_id_bounds": {"start": 2, "end": 12},
    "point_keys": ["P01", "P02"],
    "key_ranges": [
      {"point": "P01", "blade_id_ranges": [[2, 3], [8, 9]]}
    ]
  }
}
```

这保证缺失范围既与查询条件一致，也与该分片负责的散列桶一致。

## 独立基准与核验

`baseline.py` 不做堆归并：它按分片列表顺序读取全部分片，逐条过滤后按键放入字典，再按键排序并线性执行版本比较。查询结果与基准检查以下内容：

- `results` 逐条、逐字段完全一致；
- `merged_keys` 序列完全一致；
- 键序无重复、无漂移；
- 查询账目与基准逐分片一致；
- 候选行数等于可见结果、版本淘汰、墓碑过滤三类行数之和；
- 每个被淘汰版本都带有来源分片；
- 缺失分片、部分结果标记与空贡献处理正确；
- 两次执行查询后序列化字节完全一致。

当前报告包含 22 项检查，全部通过。

## 逐键诊断

```bash
python3 diagnose.py \
  --image data/sample/shards.json \
  --query data/sample/query.json \
  --blade-id 3 --point P03 \
  --output data/sample/diagnostics.json
```

诊断按完整索引键分组，列出：

- 该键物理出现在哪些分片、各分片本次查询是否可用；
- 所有候选版本及其版本向量、逻辑时刻、载荷值和墓碑标记；
- 任意两个候选版本向量比较结果；
- 最大版本集合、胜出者、淘汰原因；
- 本地映像裁决结论与部分查询实际返回结论的差异；
- 查询贡献账目与缺失分片视图。

`local_image_decision` 基于本地映像的全部物理版本；`query_outcome` 只反映本次可用分片的部分查询，二者分开表示，避免把缺失分片的本地数据误当成在线查询已返回数据。

## 账目不变量

对每个可用分片：

```text
candidate_rows
  = result_rows
  + version_eliminated_rows
  + tombstone_filtered_rows
```

对全部可用分片：

```text
sum(candidate_rows) = sum(result_rows)
                    + sum(version_eliminated_rows)
                    + sum(tombstone_filtered_rows)
```

且：

```text
len(results) = sum(result_rows) = visible_winner_rows
len(tombstone_filters) = sum(tombstone_filtered_rows)
winning_rows = visible_winner_rows + filtered_tombstone_rows
```


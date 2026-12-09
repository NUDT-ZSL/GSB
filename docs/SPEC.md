# 数据契约与归属口径（SPEC v1）

本文件定义 `wasteassign` 内核、本地语料与独立参考共享的唯一口径。所有输入输出均为本地文件，不访问网络。

## 1. 数据包布局

每个剖面目录包含：

| 文件 | 说明 |
| --- | --- |
| `geometry.json` | 区域、片区多边形、外环与内洞 |
| `config.json` | 生成参数与归属规则说明 |
| `manifest.json` | 几何文件、批次清单、事件总数 |
| `batches/*.jsonl` | 每行一个称重事件 |
| `reference/decisions.jsonl` | 独立 Python 参考逐事件结果 |
| `reference/evidence.jsonl` | 独立参考逐事件依据 |
| `reference/{region,area,unassigned}_summary.json` | 独立参考汇总 |

固定语料：

- `data/base`：32,000 事件，512 片区，8 区域，边界事件 6%。
- `data/boundary25`：32,000 事件，同几何，边界事件 31%。

## 2. 坐标与几何

- 坐标单位为整数 `int64` 网格单位，不是浮点数。
- 每个顶点为 `[x, y]` 二元素整数数组。
- 多边形环隐含闭合，不重复末顶点；至少 3 个顶点。
- `outer` 为外环，`holes` 为内洞列表。内洞可为 `{"hole_id":"H...", "ring":[...]}` 或裸环数组。
- 环的方向不要求统一；C++ 使用整数交叉积与绕数，Python 参考独立使用同一数学定义。
- 所有边界比较为精确整数比较，不使用 epsilon。

`geometry.json`：

```json
{
  "schema": "waste-geometry-v1",
  "coordinate_system": "local_integer_grid",
  "min_x": 0, "min_y": 0, "max_x": 8192, "max_y": 8192,
  "regions": [{"region_id": "R00", "name": "服务区域00"}],
  "areas": [{
    "area_id": "A00000",
    "region_id": "R00",
    "outer": [[0,0],[256,0],[256,512],[0,512]],
    "holes": [{"hole_id":"H00000","ring":[[48,96],[208,96],[208,416],[48,416]]}]
  }]
}
```

每个 `area_id`、`region_id` 唯一，`area.region_id` 必须引用已声明区域。

## 3. 事件 schema

`batches/*.jsonl` 每行一个扁平 JSON 对象：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `event_id` | string | 是 | 全日唯一事件号 |
| `container_id` | string | 否 | 容器号；同名同净重可跨班次重复 |
| `shift_id` | string | 否 | 班次号 |
| `x`, `y` | int64 | 是 | 容器位置网格坐标 |
| `net_weight_g` | int64 | 是 | 净重，单位克，必须非负 |

所有事件都进入逐事件输出与总量账目，不因未归属而丢弃。

`manifest.json`：

```json
{
  "schema": "waste-manifest-v1",
  "geometry": "geometry.json",
  "event_count": 32000,
  "batches": [{"batch_id":"B00000","path":"batches/B00000.jsonl","event_count":2000}]
}
```

## 4. 唯一归属规则

对点 `p` 与每个片区执行以下精确分类：

1. 点在环的顶点上 -> 顶点边界；
2. 点在环的边上 -> 边边界；
3. 否则用整数绕数判定严格内部或外部。

片区判定：

- 外环外部 -> 该片区不命中；
- 外环边界/顶点 -> 加入边界候选；
- 外环内部时逐个检查内洞；
  - 内洞边界/顶点 -> 加入该片区的边界候选，`boundary_kind` 为 `hole_edge`/`hole_vertex`；
  - 内洞内部 -> 该片区被排除，记录 `inside_hole`；
  - 所有内洞外部 -> 严格内部候选。

裁决优先级：

1. 存在一个或多个边界候选 -> 所有候选 `area_id` 字典序排序，取最小者；`boundary_flag=true`，候选数大于 1 时 `boundary_rule=min_area_id`，否则 `sole_boundary_candidate`。
2. 无边界候选且恰有一个严格内部片区 -> `interior`。
3. 无边界候选且有多个严格内部片区 -> `overlap`，仍取最小 `area_id`，但 `boundary_flag=true`，`boundary_rule=min_area_id`。固定几何不存在重叠；该规则只防崩溃并保持唯一。
4. 无候选但点在某个内洞内部 -> 不归属，`evidence_category=inside_hole`，带内洞号；不计入洞主片区。
5. 其他 -> 不归属，`evidence_category=outside_all`。

因此：

- 任意点最多输出一个 `area_id` 与一个 `region_id`；
- 共享边、共享顶点、内洞边均有显式边界标记和候选清单；
- 内洞内部有明确的不归属理由，不会被洞主片区统计；
- 空批输出零事件与零汇总，不崩溃。

## 5. 逐事件输出

`decisions.jsonl`：

```json
{"event_id":"E...","container_id":"C...","shift_id":"S00",
 "x":512,"y":100,"net_weight_g":12345,
 "assigned":true,"region_id":"R00","area_id":"A00001",
 "evidence_category":"boundary_shared_edge",
 "boundary_flag":true,"boundary_kind":"shared_edge","boundary_rule":"min_area_id",
 "boundary_candidates":["A00000","A00001"],"hole_id":"",
 "geometry_fingerprint":"..."}
```

`evidence.jsonl` 与逐事件结果一一对应，额外包含 `decision_id`、`detail`。两个文件以 `event_id`/`decision_id` 对齐；验收会检查缺失、孤立和字段指向。

`evidence_category` 取值：

- `interior`
- `boundary_outer_edge` / `boundary_outer_vertex`
- `boundary_shared_edge` / `boundary_shared_vertex`
- `boundary_hole_edge` / `boundary_hole_vertex`
- `overlap`
- `inside_hole`
- `outside_all`

## 6. 汇总

`region_summary.json` 按区域汇总，并嵌套列出该区域各片区账目；`area_summary.json` 按片区平铺；两者均包含：

- `service_count`：已归属该区域/片区的称重事件数；
- `net_weight_g`：这些事件的净重之和；
- `totals`：全日事件数/重量、已归属数/重量、未归属数/重量。

`unassigned_summary.json` 按 `inside_hole`、`outside_all` 等原因列出未归属事件数/重量。恒等式：

```text
assigned_count + unassigned_count = event_count
assigned_weight + unassigned_weight = total_weight
region.service_count = sum(region.areas[].service_count)
region.net_weight_g = sum(region.areas[].net_weight_g)
```

零事件片区仍以 0 出现在汇总中，避免“缺项对齐”。

## 7. 状态复用

`--state-out` 写出版本化点缓存：几何指纹 + `(x,y)` 对应归属与依据。`--state-in` 仅在几何指纹完全一致时加载：

状态文件为紧凑 JSONL：首行是 `waste-assignment-cache-v2` 元数据（几何指纹与条目数），后续每行只存点坐标、片区/内洞索引、依据类别码、边界类型码、规则码与候选索引。文本字段由同指纹几何还原，避免复用路径把整份状态解析成常驻 JSON DOM；状态条目上限 200,000。

- 几何指纹不一致 -> 清空缓存，指标 `state_invalidated=true`，全量重算；
- 同几何、同 `(x,y)` -> 复用纯归属结果；当前事件的事件号、容器、班次、净重仍从本批读取并重新汇总；
- 新点 -> 重新判定并加入有上限的缓存；
- 复用不改变 `decisions.jsonl`/`evidence.jsonl` 字段，因此与全量重算逐事件一致；
- 常规吞吐/内存路径不启用状态缓存，按行流式处理，不保留全批事件。

## 8. 性能口径

- `--mode fast`：整数网格候选索引，只精确判定点所在网格的候选片区。
- `--mode naive`：逐事件扫描全部片区，不建空间索引，作为逐事件重算基线。
- 两种模式共享 JSON 行解析、事件累加、输出格式与构建参数。
- `bench` 在同一进程连续处理清单；写 `timings.jsonl`，每行一个批次调用耗时。
- 吞吐取测量轮总事件数/总耗时；尾耗时取最近秩 P95；基线中位取 naive 批次耗时中位数。
- 峰值内存取 `/proc/self/status` 的 `VmHWM`。
- 4 倍事件剖面使用更多固定大小批次，生产路径仍逐行流式处理。

## 9. 差异清单

`tools/validate.py` 以事件号对齐 C++ 与独立 Python 结果，逐字段比较：

```text
assigned, region_id, area_id, evidence_category, boundary_flag,
boundary_kind, boundary_rule, boundary_candidates, hole_id,
geometry_fingerprint, net_weight_g, x, y
```

同时：

- 由逐事件明细反算区域/片区/未归属汇总，再与内核和参考比较；
- 检查每条事件恰好一条依据记录；
- 检查边界事件的唯一归属、候选非空、归属在候选内；
- 输出 `reports/diff-list.json`。本机固定语料差异数为 0。

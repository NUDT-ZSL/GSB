# 航道测点管制归属复核 — 数据格式与判定规约（v1）

本规约是 `gsb-channel` 复核内核、独立参考实现 `tools/channel_reference.py` 与
验收脚本 `tools/acceptance.py` 共同遵守的唯一语义合同。C++ 内核与 Python 参考
采用互不共享代码的两条实现路径，但对同一份输入必须给出逐点完全一致的
`region_id`、`review`、`reasons` 与 `boundary_edges`。

## 1. 坐标与整数几何

- 所有坐标为整数，单位为万分之一度（`1e-4 degree`）。例如 `1200000` 表示
  东经 `120.0000°`。
- 全部几何谓词使用精确整数运算：方向叉积用 `__int128`（C++）/ `int64`
  （Python 参考，生成器保证坐标差与叉积落在 `int64` 范围内），不使用浮点。
- 多边形顶点按输入顺序组成闭合环；第 `e` 条边（0 基）为
  `v[e] -> v[(e+1) mod n]`，边序号在产物中同时给出 0 基 `edge_index` 与
  面向审核员的 1 基 `edge_no`（`edge_no = edge_index + 1`）。
- 允许零长度退化边（相邻重复顶点）、完全重复顶点、共线冗余顶点，以及
  自相接触（同一坐标被环上不相邻位置重复访问、或非相邻边接触/相交）。
  这些结构不做任何“清洗后再判定”，边序号始终对应输入原始边，保证可追溯。

## 2. 数据集包格式（bundle）

目录 `data/corpora/<name>/` 下包含：

| 文件 | 格式 | 说明 |
| --- | --- | --- |
| `regions.tsv` | TSV，首行 `#` 开头为列名 | `region_id<TAB>zone_type<TAB>name`；`zone_type` 取 `禁航区`/`限速区`/`锚地` |
| `polygon_region.tsv` | TSV，首行 `#` | `polygon_id<TAB>region_id`；一个多边形对应恰好一个区域，一个区域可含多个多边形 |
| `polygons.tsv` | TSV，首行 `#` | `polygon_id<TAB>vertex_count<TAB>vertices`；`vertices` 形如 `x1,y1;x2,y2;...`，顶点数 3..4000 |
| `points.tsv` | TSV，首行 `#` | `point_id<TAB>x<TAB>y`，查询点子集，`point_id` 为唯一整数 |
| `cuts.json` | JSON | `{"cuts":[{"cut_id":"...","sheets":[{"sheet_id":"S0","bounds":[xmin,ymin,xmax,ymax]}]}]}`；图幅切分配置，图幅为覆盖同一坐标域的轴对齐矩形，同一批数据提供至少两种不同切分 |
| `revisions.json` | JSON（可选） | 修订批次清单，见第 6 节 |
| `manifest.json` | JSON | 数据集版本标识、种子、规模、各文件 sha256 |

输出 `decisions.jsonl` 每行一个 JSON 对象，字段顺序固定：

```json
{"point_id": 10023, "region_id": 107, "review": 1,
 "reasons": ["boundary", "self_contact"],
 "boundary_edges": [
   {"polygon_id": 203, "edge_index": 12, "edge_no": 13, "role": "contact"}
 ]}
```

- `region_id = 0` 表示该点不属于任何管制区域（域外）。
- `review` 为 `0/1`；`reasons` 为有序字符串数组，取值
  `boundary` / `self_contact` / `multi_region`。
- `boundary_edges` 中每个元素都能回指 `polygons.tsv` 中的具体边；
  `role="contact"` 表示查询点精确落在该闭线段上（含退化边收缩成的点）；
  `role="ray_cross"` 表示该边是水平射线奇偶判定实际跨过的边（仅用于
  无接触边的多区域冲突点作为判定依据证据）。

## 3. 逐点判定语义（唯一真值规则）

对每个查询点 `P` 与每个多边形 `Q`，独立计算：

1. **接触边集合 `C(Q,P)`**：所有满足
   `orient(A,B,P)==0` 且 `P` 落在边 `AB` 包围盒内的边（含零长度边）。
   命中即 `P` 在多边形边界上。
2. **内部奇偶 `inside(Q,P)`**：向 `+x` 方向发射水平射线，采用半开顶点规则
   `(y1 > py) != (y2 > py)` 筛选候选边（水平边不参与），交点在 `P` 右侧
   当且仅当 `orient(A,B,P) * (y2-y1) > 0`（用符号比较实现，避免溢出）。
   交叉边数为奇数则 `inside=true`。该规则对自交/自接触环给出确定的奇偶
   归属；自接触点同时由接触边规则显式捕获。
3. **候选区域集合**：对所有满足 `C(Q,P)` 非空或 `inside(Q,P)` 的多边形，
   取其 `region_id` 构成集合 `R(P)`（去重）。

逐点结论：

- `R(P)` 为空：`region_id=0`，`review=0`，`reasons=[]`，
  `boundary_edges=[]`。
- `R(P)` 恰含一个区域 `r`：
  - 若 `C` 对任一候选多边形非空（点在边界上）：`region_id=r`，
    `review=1`，`reasons` 含 `boundary`；若该点还是某多边形的重复顶点/
    非相邻边接触点，再加 `self_contact`。`boundary_edges` 为全部接触边。
  - 否则 `region_id=r`，`review=0`，无边界证据。
- `R(P)` 含至少两个不同区域：`review=1`，`reasons` 含 `multi_region`；
  `region_id` 取 `min(R(P))`（确定性主归属，禁止随机/依赖遍历顺序）。
  若存在接触边，`boundary_edges` 取全部接触边（这些边即相邻/重叠管制区
  共用或相邻的边界依据），并按 `(polygon_id, edge_index)` 排序；
  若不存在任何接触边（区域面积真正重叠的内部点），`boundary_edges` 取
  各候选多边形射线奇偶判定的全部交叉边，`role="ray_cross"`。

`self_contact` 的判定：对某多边形，若 `P` 与该多边形某个重复顶点坐标相同，
或 `P` 的接触边集合中存在一对不相邻边（环上 `e` 与 `f` 满足
`f != (e+1) mod n` 且 `e != (f+1) mod n`），或同一坐标接触边数不少于 3，
则置 `self_contact`。

上述规则是确定性的、与图幅切分无关的：切分配置只用于图幅归属统计与
修订影响清单，绝不参与点-多边形几何判定。

## 4. 图幅切分不变性

每种 `cuts.json` 切分把坐标域划分为若干轴对齐矩形图幅。点的图幅归属按
半开区间 `[xmin,xmax) × [ymin,ymax)` 判定（上边界归入相邻图幅的规则由
切分定义保证无缝覆盖）；多边形与图幅的关联按多边形包围盒与图幅矩形相交
计算。更换切分只改变图幅维度的记录，`decisions.jsonl` 必须逐点逐字段
完全一致（差异点数为 0）。

## 5. 运行留痕

每次 `review` 运行写出 `run_manifest.json`，成对记录：

- `dataset_version_id` 与数据集文件 sha256（由验收登记器计算）；
- `cut_config_id` 与切分内容哈希；
- 内核版本、输入规模、线程数、开始时间与命令行。

验收运行把每轮记录追加到 `reports/run-registry.jsonl`；修订批次与受影响
图幅/区域的对应写入 `reports/revision-ledger.json`，可用
`python3 tools/query_ledger.py <batch_id>` 按批次回查。

## 6. 修订批次与影响范围

`revisions.json`：

```json
{"batches":[{"batch_id":"RB-001","cut_config_id":"cut-grid-coarse",
 "ops":[
   {"op":"add_polygon","polygon_id":9001,"region_id":701,"zone_type":"禁航区",
    "vertices":[[..],[..]]},
   {"op":"delete_polygon","polygon_id":107},
   {"op":"modify_vertices","polygon_id":203,"vertices":[[..],...]}
 ]}]}
```

影响清单由 `gsb-channel impact` 生成：

- `affected_regions`：本批次全部操作涉及的区域（add 取操作携带的
  `region_id`；delete/modify 取修订前 `polygon_region.tsv` 中该多边形的
  区域，并与操作携带值校验），去重排序。
- `affected_polygons`：操作涉及的多边形 id 与操作类型。
- `affected_sheets`：按批次指定切分，与“变更后几何（add/modify 用新顶点；
  delete 用旧顶点；modify 取新旧包围盒并集）”包围盒相交的全部图幅。

不变量（验收逐点校验）：相邻版本之间，任何 `(region_id,review,reasons,
boundary_edges)` 发生变化的点，其候选区域必须与 `affected_regions` 相交，
且其图幅必须属于 `affected_sheets`；清单以外区域与图幅内的点差异数为 0。

## 7. 性能与内存档位（验收测量口径）

`gsb-channel bench` 在同一进程内一次性加载多边形与点集并建立索引，随后
连续提交 `--batches` 个复核批次；每批次计时覆盖并行判定与 JSONL 序列化到
可复用缓冲及校验和，不含一次性加载。输出每批纳秒样本、p50/p95/p99/max、
批/秒吞吐与进程峰值常驻内存（`getrusage(RUSAGE_SELF).ru_maxrss`）。

- 基线档：百万点、数百多边形，连续 500 批；吞吐 ≥ 6 批/秒，p95 ≤ 120 ms，
  max ≤ 900 ms，峰值 RSS ≤ 320 MiB。放宽档：p95 ≤ 180 ms 且吞吐 ≥ 3.5 批/秒。
- 4 倍点档（400 万）：峰值内存相对基线增幅 `(RSS4x-RSSbase)/RSSbase ≤ 1.6`。
- 恶劣档：顶点上限 4000、退化/自接触边占比 30%，百万点；相对常规档吞吐
  降幅 ≤ 45%，峰值 RSS ≤ 320 MiB。

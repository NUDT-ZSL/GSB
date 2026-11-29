# GSB 规则工程复核工具

用于在定稿前复核固定种子生成的桌游规则工程：逐回合裁决走位、处理规则卡片优先级与冲突、重建异形棋子的球体融合等值面、检查不规则格位上的重叠/悬空，并在局部修改后只重算受影响回合、与全量结果逐回合对齐。

项目只依赖 Python 3 和 NumPy，不访问网络、数据库或任何外部数据。

## 快速开始

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# 生成固定种子工程，并验证重复生成完全一致
python -m gsb generate --seed 42 --out project.json --verify-repeat

# 载入工程及工程内的两条修改，输出完整 JSON 复核报告
python -m gsb review --project project.json --out report.json

# 一条命令验证生成、裁决、网格、摆放与增量一致性
python -m gsb selfcheck --seed 42

# 回归测试
python -m unittest discover -s tests -v
```

安装后也可直接使用 `gsb` 命令：

```bash
pip install -e .
gsb generate --seed 42 --out project.json
gsb review --project project.json --out report.json
```

也可用根目录包装入口：`python main.py review --project project.json`。

## 命令

### `generate`

```bash
python -m gsb generate --seed 42 --out project.json
python -m gsb generate --seed 42 --out - --compact
python -m gsb generate --seed 42 --expect-summary sha256:... --out project.json
```

固定种子工程包含：

- 6×6 不规则四边形格位、格位多边形、质心与对称邻接关系；
- 3 枚由球体链组成的异形棋子，以及每枚棋子的网格采样步长；
- 10 回合的初始局面与逐回合走位指令；
- 12 张规则卡片，含优先级重叠、显式冲突与循环压制样本；
- 2 条只修改 `R_T4`、`R_T8` 优先级的局部修改条目；
- 优先级重叠（第 2 回合）、格位重叠（第 3 回合）、悬空边界（第 4 回合）、规则禁止（第 5 回合）、未知规则编号（第 6 回合）和触发冲突未决（第 7 回合）样本；
- 工程摘要 `sha256:...`。

同一 `seed` 重复生成得到逐字节相同的内容。摘要对工程所有字段（除去 `summary` 自身）做规范 JSON 的 SHA-256。

### `review` / `run`

```bash
python -m gsb review --project project.json
python -m gsb review --project project.json --out - --compact
python -m gsb review --project project.json --modifications changes.json --out report.json
python -m gsb review --project project.json --ignore-embedded-modifications --no-mesh-geometry
```

`review` 默认应用工程内的 `modifications`。外部修改文件会替代工程内修改，格式为数组，或 `{"modifications": [...]}`。

报告顶层字段：

- `project`：工程摘要、源内容哈希、修改后内容哈希；
- `rules`：生效工程的规则卡片（已应用修改）；
- `turns`：生效工程的逐回合裁决，每回合含 `legal`、走位、实际落点、触发序列（`triggered`/`trigger_sequence`）、被压制卡片（`suppressed`/`suppressed_cards`）、冲突与摆放标记；
- `conflicts`：所有异常走位的汇总清单；
- `placements` / `placement_summary`：逐走位摆放结果及重叠/悬空统计；
- `meshes`：每枚棋子的顶点、三角面片、AABB、体积、并集体积与容差；
- `mesh_stats`：网格统计的紧凑版本；
- `incremental`：受影响回合闭包、增量重算/复用回合、逐回合全量对齐结果；
- `baseline`：存在修改时附带修改前的逐回合结果，便于人工比对。

`--no-mesh-geometry` 省略体积较大的 `vertices`/`faces` 数组，但保留顶点数、面片数、AABB 和体积统计。

### `selfcheck`

生成种子工程、应用内置两条修改、运行全量与增量复核，并检查：

- 同种子重复生成一致；
- 摘要自校验；
- 10 个回合的合法/非法真值；
- 优先级重叠裁决与被压制卡片；
- 网格体积在显式容差内；
- 第 3 回合格位重叠、第 4 回合悬空；
- 增量只重算第 4、8 回合；
- 两条修改实际只改变第 4、8 回合；
- 增量与全量逐回合一致。

成功退出码为 0，任一检查失败为 1。

## 工程结构

最小结构如下：

```json
{
  "schema_version": "1.0",
  "seed": 42,
  "max_turns": 10,
  "board": {
    "plane": "xz",
    "cells": [
      {"id": "C0101", "polygon": [[2.4, 2.2], [4.8, 2.2], [4.8, 4.4], [2.4, 4.4]], "centroid": [3.6, 3.3]}
    ],
    "adjacency": {"C0101": ["C0102", "C0201"]}
  },
  "pieces": [
    {
      "id": "P1",
      "mesh_step": 0.14,
      "spheres": [
        {"center": [0.0, 0.75, 0.0], "radius": 0.7},
        {"center": [0.95, 0.75, 0.0], "radius": 0.55}
      ]
    }
  ],
  "rules": [
    {
      "id": "R_BASE",
      "priority": 90,
      "trigger": {"all": []},
      "effects": {"allow": true},
      "conflicts": [],
      "suppresses": [],
      "depends_on": []
    }
  ],
  "initial_state": {
    "P1": {"cell_id": "C0101", "point": [3.6, 3.3]}
  },
  "moves": [
    {
      "turn": 1,
      "index": 0,
      "piece": "P1",
      "from_cell": "C0101",
      "to_cell": "C0102",
      "landing": [6.0, 3.3],
      "rule": "R_BASE",
      "kind": "move"
    }
  ],
  "placement": {"overlap_threshold": 0.10, "minimum_support_area": 1e-9},
  "modifications": [],
  "summary": "sha256:..."
}
```

棋盘平面为 `xz`。格位多边形顶点按固定顺序给出；邻接关系必须对称且引用已知格位。走位可以给 `landing`，也可以在只给已知 `to_cell` 时取格位质心。未知的走位 `rule` 引用是合法输入，会被保留并标记为 `unknown_rule`；不存在的 `to_cell` 字符串会被标记为 `out_of_bounds`。结构损坏、指向不存在的对象、非法多边形等属于工程错误，直接以非零退出码终止。

## 规则触发与裁决

触发条件支持布尔组合：

```json
{"all": [
  {"field": "turn", "op": "eq", "value": 4},
  {"field": "piece", "op": "in", "value": ["P1", "P2"]}
]}
```

可用字段包括 `turn`、`move_index`、`piece`、`piece_id`、`from_cell`、`to_cell`、`landing`、`kind`、`rule`/`rule_ref`、`state`。可用操作包括 `eq`、`ne`、`in`、`not_in`、`gt`、`gte`、`lt`、`lte`、`mod_eq`、`between`、`contains`、`truthy`，并支持 `all`、`any`、`not`。

裁决顺序：

1. 找出同一走位上下文中触发条件成立的全部卡片；
2. `conflicts` 是显式冲突声明：不同优先级时高优先级压制低优先级；同优先级冲突判为未决；
3. `suppresses` 是有向显式压制声明，可与优先级共同构成压制图；
4. 压制图存在有向环时，整个走位判为 `trigger_conflict`，不产生生效集合；
5. 无环时，入度为 0 的卡片为生效集合，按 `priority` 降序、卡片编号升序输出；
6. 每张生效卡片附直接与传递被压制卡片编号；
7. 生效卡片中任一张 `effects.allow == false`，该走位判为 `rule_disallowed`。

非法走位不改变局面，但会写入冲突清单。分类优先级为：

1. `out_of_bounds`：落点不在任何格位，或目标格位不存在；
2. `rule_disallowed`：声明的前序格位与当前局面不符，或规则禁止；
3. `unknown_rule`：走位引用的规则编号不存在，原始引用保留在 `rule_ref` / `unknown_rule_ref`；
4. `trigger_conflict`：卡片冲突或循环压制未决。

每个异常条目都含 `turn`、`move_index`、`category`、`code`、`attribution`（首条归因）和 `detail`。

## 球体融合网格

每枚棋子的标量场为：

```text
f(x) = min_i(||x - c_i|| - r_i)
```

零等值面即球体并集的边界。实现使用规则网格上的 marching tetrahedra，写出闭合三角网格、顶点与 AABB。体积由有向四面体体积和计算。

参考并集体积优先使用球体两两相交的容斥公式；若检测到三球以上公共交叠，则退回确定性的细网格体素估计，并在 `union_volume_method` 中说明。

容差显式输出并在半径、采样步长变化时自动变化：

```text
tolerance = 0.04 * V_union + 0.75 * A_spheres * h^2
```

其中 `V_union` 是并集体积，`A_spheres` 是各球表面积之和，`h` 是 `mesh_step`。报告同时输出 `radius_min`、`radius_max`、`radius_mean`、`sampling_step`、`relative_term`、`spatial_term` 和最终 `value`。若首次采样超差，会自动将步长减半重试。

## 格位摆放

棋子网格 AABB 投影到棋盘 `xz` 平面得到足迹矩形。对足迹与格位多边形的交集：

```text
intersection_area = area(clip(cell_polygon, footprint_rectangle))
overlap_ratio     = intersection_area / footprint_area
```

以落点所在格位为锚点，检查锚点及其相邻格位：

- 非锚点格位 `overlap_ratio > overlap_threshold` 时给 `overlap` 标记，并列入 `overlap_cells`；
- `cell_coverage_ratio = intersection_area / cell_area` 同时输出，便于检查棋子对该格位的覆盖程度；
- 锚点加相邻格位（闭邻域）的支撑面积为 0 时给 `floating` 标记；
- 另输出 `adjacent_intersection_area` / `adjacent_intersection_zero`，供检查“与全部相邻格位交集为零”的边界情况。

## 增量重算

修改先按规范 JSON 比较原工程与修改后工程，得到：

- 发生变化的规则卡片编号；
- 发生变化的走位 `(turn, index)`；
- 卡片 `depends_on`、`conflicts`、`suppresses` 的依赖闭包；
- 走位对规则编号的引用回合。

受影响回合由“改动卡片在新旧触发集合中的出现回合 + 走位引用回合 + 改动走位所在回合”圈定。重放时，如果某回合重算后的局面与基线局面不同，则后续回合自动进入状态闭包并重算。

报告输出：

- `affected_turns` / `consistent` / `first_divergence`：便于机器读取的摘要别名；
- `plan.seed_turns`：依赖/引用闭包圈定的初始受影响回合；
- `replay.recomputed_turns` / `reused_turns`：实际重算与复用的回合；
- `replay.state_closure_turns`：因局面变化追加的回合；
- `comparisons`：每个回合增量结果与全量结果的字段级比较；
- `full_comparison.first_divergence`：首个分歧的回合、JSON 字段路径、两侧值和原因；
- 无分歧时 `full_comparison.consistent == true`，并给出明确消息。

固定工程的两条内置修改只改 `R_T4`/`R_T8` 的相对优先级，因此应只圈定并重算第 4、8 回合，其余 8 个回合复用基线结果，最终与全量重算完全一致。

## 修改条目格式

```json
[
  {"type": "rule", "id": "R_T4", "changes": {"priority": 13}},
  {"type": "move", "turn": 8, "index": 0, "changes": {"landing": [5.0, 7.0]}},
  {"type": "replace", "path": "/rules/0/priority", "value": 80},
  {"type": "delete_rule", "id": "R_T8_PEER"},
  {"type": "delete_move", "turn": 10, "index": 0}
]
```

`changes` 对对象做递归合并。`replace` 使用以 `/` 开头的 JSON Pointer。修改目标不存在时以业务错误码终止。

## 错误码

CLI 在 stderr 输出：

```text
GSB-E113 at /board/cells/3/polygon: polygon needs at least three vertices
```

退出码：

- `0`：成功；
- `2`：工程、修改或输入 JSON 业务错误；
- `3`：未预期的内部错误（设置 `GSB_DEBUG=1` 可输出堆栈）。

主要业务码：

- `GSB-E001`：JSON 解析错误，位置含文件行列；
- `GSB-E002` / `GSB-E003`：文件不存在 / 不可读；
- `GSB-E100`–`GSB-E102`：工程根、模式版本、回合上限；
- `GSB-E110`–`GSB-E120`：格位、邻接、边界；
- `GSB-E121`–`GSB-E124`：棋子、球体、半径、网格步长；
- `GSB-E130`–`GSB-E133`：规则卡片结构、编号、优先级、效果；
- `GSB-E140`–`GSB-E148`：初始局面、走位、落点、修改列表；
- `GSB-E150`：修改条目错误；
- `GSB-E160`：工程摘要不匹配；
- `GSB-E161` / `GSB-E162`：重复生成不一致 / 生成摘要不符合预期；
- `GSB-E200`：不支持或非法的触发条件；
- `GSB-E320`：等值面重建未产生顶点。

## 固定种子验收结果（seed = 42）

| 回合 | 状态 | 说明 |
|---|---|---|
| 1 | legal | 基础走位 |
| 2 | legal | 优先级重叠，`R_PRIO_B`/`R_PRIO_C` 被 `R_PRIO_HIGH` 压制 |
| 3 | legal | 棋子在 `C0304` 落点，AABB 与 `C0303` 重叠 |
| 4 | out_of_bounds | 落点在棋盘外，摆放标记为悬空 |
| 5 | rule_disallowed | `R_DENY` 生效并禁止 `P2` |
| 6 | unknown_rule | 保留原始引用 `R_UNKNOWN_42` |
| 7 | trigger_conflict | `R_CYC_A → R_CYC_B → R_CYC_C → R_CYC_A` 循环压制 |
| 8 | legal | 修改卡片优先级，触发顺序改变 |
| 9 | legal | 正常推进 |
| 10 | legal | 正常推进 |

两条修改的增量圈定结果为 `[4, 8]`；实际重算 `[4, 8]`，复用 `[1, 2, 3, 5, 6, 7, 9, 10]`，与全量重算一致。

# 地质剖面勘探内核

纯 Python 3 标准库实现的确定性地质剖面计算器。它从固定种子钻孔集出发，完成地层柱标准化、层位匹配、剖面多边形缝合、连通单元、断裂诊断、增量重算与本地诊断视图。

## 快速开始

环境仅需 Python 3.10+：

```bash
cd /home/liang/feedback/uid42a8691e-default-549
python3 --version
python3 -m unittest discover -s tests -v
python3 main.py demo
python3 main.py verify
```

`demo` 会刷新 `artifacts/demo/`，`verify` 会写出 `artifacts/smoke/verification.json`。默认固定种子为 `20240517`。

也可以使用模块入口：

```bash
python3 -m geo_section generate --seed 20240517 -o artifacts/demo/sample_dataset.json
python3 -m geo_section analyze \
  --dataset artifacts/demo/sample_dataset.json \
  --out artifacts/demo/full_report.json \
  --state-out artifacts/demo/baseline_state.json \
  --view-dir artifacts/demo \
  --prefix baseline
```

## CLI

```text
python3 main.py generate   生成固定种子数据
python3 main.py analyze    全量标准化、匹配、缝合、连通与诊断
python3 main.py incremental 从基线状态增量重算并做全量比对
python3 main.py demo       一键生成完整演示和三种视图
python3 main.py verify     运行 11 项验收不变量
```

增量编辑示例：

```bash
python3 main.py incremental \
  --baseline-state artifacts/demo/baseline_state.json \
  --edit '{"type":"edit_litho","hole_id":"BH04","raw_index":5,"litho":"SH"}' \
  --out artifacts/demo/incremental_report.json \
  --view-dir artifacts/demo \
  --prefix incremental

python3 main.py incremental \
  --baseline-state artifacts/demo/baseline_state.json \
  --edit '{"type":"move_hole","hole_id":"BH08","x":720.0,"y":12.0}' \
  --out artifacts/demo/move_report.json
```

支持 `edit_litho`、`move_hole`、`edit_depth`、`set_parameter`，`--edit` 可重复传入。若已把编辑落到完整数据文件，可用 `--dataset edited.json` 替代 `--edit`；受影响孔对仍由前后数据指纹确定。

## 规则与裁决

### 标准化

- 层顶大于层底的钻孔以 `E1001_DEPTH_INVERTED` 整孔隔离。
- 未登记岩性层以 `E1002_LITHO_UNREGISTERED` 逐层剔除，钻孔其余层保留。
- 零厚度层以 `W2001_ZERO_THICKNESS` 剔除并保留原始层号。
- 过滤后按 `(层顶, 原始层号)` 排序；同岩性相邻层合并，层顶取首层、层底取最大底深，`source_raw_indices` 保留原始编号链。
- 坐标完全重合时保留输入中先出现的孔，后续孔以 `E1003_DUPLICATE_COORDS` 整孔隔离。
- 邻接半径内无邻居的有效孔标记为孤立孔，仅输出地层柱。

### 层位匹配

对每个相邻孔对：

1. 相交厚度：`intersection = max(0, min(bottomA, bottomB) - max(topA, topB))`
2. 重叠比例：`overlap = intersection / max(thicknessA, thicknessB)`
3. 岩性相似度：同岩性 `1.0`，连通表允许过渡 `0.6`，不连通 `0.0`
4. 有效候选：`相似度 > 0` 且 `重叠比例 >= overlap_threshold`
5. 分数：`score_litho_weight * 相似度 + score_overlap_weight * 重叠比例`

裁决顺序固定为：

1. 源孔层按深度自上而下处理，先到先得。
2. 目标层必须保持层序单调，不能回跳到更浅的已越层位。
3. 同一源层的候选中按分数、重叠比例、岩性相似度、目标层深浅依次决胜。
4. 同一目标层只能被一个源层占用；被拒候选逐条保留分数与原因。

因此它不是全局分数最大匹配，而是可解释、稳定且不会产生层序交叉的业务唯一裁决。

### 剖面多边形

- 匹配层对生成四边形，四个顶点严格落在两孔对应层的顶/底界面上。
- 每个四边形做顶点重复、面积和自相交检查；退化多边形记录 `W4004_POLYGON_DEGENERATE`，不参与图像填充。
- 未匹配层生成尖灭楔形：尖端深度取该层中点，并夹到邻孔有效深度范围内。
- 楔形面积按鞋带公式计算；面积大于 `wedge_area_eps` 记为 `KEPT`，否则 `DISCARDED`，两种状态都写出面积与原因。

### 连通单元

- 多边形和保留楔形都是图节点。
- 两个节点共享同一标准化层界面时连边；楔形通过其 `full_layer_id` 接到该层另一侧的多边形或其他楔形。
- 岩性连通表在层位匹配阶段限制跨孔连边；同一钻孔内上下相邻地层不会仅因共享边界而自动合并。
- 每个单元输出成员多边形、成员楔形、岩性组合，以及从规范根节点出发的 BFS 多跳路径。

### 断裂与错位

- `W4001_BREAK_LITHO`：共同深度段内两侧未匹配层岩性不连通。
- `W4002_BREAK_DEPTH`：匹配层顶或层底深度差超过 `depth_tolerance`。
- `W4003_BREAK_PINCHOUT`：层位在邻孔尖灭。
- 所有深度差均直接取对应钻孔界面深度，`top_delta`、`bottom_delta`、`offset` 不作插值估计。
- `pair_validations` 逐孔对列出匹配层数、最大绝对界面差和全部断裂明细。

## 增量重算

`incremental` 读取基线状态中的孔对分析缓存，只重算：

- 含被移动或被改岩性钻孔的孔对；
- 因移动导致新增加或删除的邻接孔对；
- 前后数据指纹发生变化的孔对。

其余孔对的匹配、多边形、楔形和校验结果直接复用，全局连通图重新组装。随后引擎在编辑后数据上做一次全量重算，以成员集合、岩性组合和多跳路径逐单元比较，结果写入：

```json
{
  "incremental": {
    "edit": {},
    "affected_pairs": [],
    "reused_pairs": [],
    "recomputed_pairs": [],
    "consistent": true,
    "differences": [],
    "incremental_units": [],
    "full_units": []
  }
}
```

验收场景中，修改 `BH04` 岩性只重算 `BH03-BH04`、`BH04-BH05`，复用 5 对；移动 `BH08` 只重算 `BH07-BH08`，复用 6 对；两次结果均与全量逐单元完全一致。

## 诊断视图

每个报告可同时输出 `column`、`section`、`unit` 三种视图：

- `.txt`：等深字符断面，支持在钻孔柱、缝合多边形和连通单元之间切换。
- `.png`：`geo_section/raster.py` 直接写入 RGB 像素与 PNG 分块，不依赖 Pillow/matplotlib。
- 断裂点以 `X` 或红色叉号高亮；尖灭楔形在剖面视图中以 `T` 表示。
- 增量报告使用编辑后的数据重新渲染，因此视图和报告同步。

## 输出报告

`full_report.json` / `incremental_*_report.json` 主要字段：

| 字段 | 内容 |
| --- | --- |
| `summary` | 孔数、活动/隔离/孤立孔、孔对、多边形、楔形、连通单元、问题计数 |
| `parameters` | 重叠阈值、深度容差、邻接半径、楔形面积阈值、评分权重 |
| `standardized_columns` | 标准化地层柱与原始层号修正链 |
| `layer_matches` | 匹配层对、相似度、重叠比、分数、全部被拒候选及原因 |
| `polygons` | 四边形顶点、面积、自相交标记 |
| `wedges` | 尖灭楔形顶点、面积、`KEPT`/`DISCARDED` 判定与原因 |
| `connected_units` | 成员多边形/楔形、连通岩性组合、多跳路径 |
| `pair_validations` | 逐孔对匹配数、最大界面差、断裂点与精确错位量 |
| `diagnostic_issues` | 可定位的异常、业务码、恢复策略及上下文 |

## 异常码

| 业务码 | 级别 | 恢复策略 |
| --- | --- | --- |
| `E1001_DEPTH_INVERTED` | ERROR | 整孔隔离，修正层顶/层底后重算 |
| `E1002_LITHO_UNREGISTERED` | WARN | 剔除未知层；登记岩性或重新解释 |
| `E1003_DUPLICATE_COORDS` | ERROR | 保留先出现的孔，重复坐标孔整孔隔离 |
| `E1004_INVALID_INPUT` | ERROR | 隔离损坏记录，修正字段后重算 |
| `W2001_ZERO_THICKNESS` | WARN | 自动剔除并保留原始层号 |
| `I2002_LAYER_MERGED` | INFO | 自动合并同岩性相邻层并保留编号链 |
| `W2003_ISOLATED_HOLE` | WARN | 仅输出地层柱，不参与匹配 |
| `W3001_MATCH_REJECTED` | WARN | 保留每个被拒候选及原因 |
| `W3002_LAYER_UNMATCHED` | WARN | 按尖灭处理 |
| `W4001_BREAK_LITHO` | WARN | 标记岩性断裂并保留两侧层位 |
| `W4002_BREAK_DEPTH` | WARN | 标记错位，记录精确界面深度差 |
| `W4003_BREAK_PINCHOUT` | WARN | 标记尖灭断裂，连通在此终止 |
| `W4004_POLYGON_DEGENERATE` | WARN | 记录退化/自交多边形或楔形面积 |

隔离孔不会进入匹配、缝合和连通计算，也不会影响其余孔对；测试中包含“新增污染异常孔后原有孔对匹配数不变”的回归用例。

## 代码结构

```text
geo_section/scenario.py  固定种子场景与确定性生成
geo_section/engine.py    标准化、匹配、缝合、连通、诊断、增量
geo_section/geometry.py  自相交、面积、点面关系
geo_section/render.py    文本与 PNG 诊断视图
geo_section/raster.py    标准库光栅与 PNG 编码
geo_section/cli.py       CLI、编辑脚本、演示与验收
tests/test_core.py       12 项标准库单元测试
```

重新生成全部产物：

```bash
python3 main.py demo
python3 main.py verify
```

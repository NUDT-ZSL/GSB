# 皮影戏数字彩排路径内核

本项目是一个只用 Python 3 标准库实现的本地舞台路径内核。它读取固定种子生成的舞台样本，同时构建细粒度格图与粗粒度区域图，按逻辑时刻处理机关开合和配角站位，输出带时间戳的分层路径、视线平滑结果、局部重规划差异以及可定位到具体来源编号的阻挡归因。

## 快速开始

环境要求：Linux / WSL Ubuntu，Python 3.10+，不安装任何第三方包。

```bash
# 生成两份确定性样本
python main.py generate --all

# 运行样本，记录文件写入 records/
python main.py run --sample samples/sample_a.json

# 交互式彩排视图
python main.py demo --sample samples/sample_a.json

# 非交互快照或脚本演示
python main.py demo --sample samples/sample_a.json --time 7 --once --task T_GATE_DETOUR
python main.py demo --sample samples/sample_a.json \
  --script "time 7; path T_GATE_DETOUR; attr T_GATE_DETOUR"

# 对比另一份样本（不修改当前加载对象）
python main.py demo --sample samples/sample_a.json \
  --script "load samples/sample_b.json; compare samples/sample_a.json"
```

也可以使用模块入口：

```bash
python -m shadow_stage generate --all
python -m shadow_stage run --sample samples/sample_a.json
```

## 目录

```text
main.py                     CLI 入口
shadow_stage/
  geometry.py               包围体、栅格直线、超覆盖视线检查
  model.py                  节点、障碍、路径、差异、归因数据模型
  level.py                  关卡解析与双层图索引构建
  obstacles.py              动态事件按区域拆分及时间查询
  pathfinding.py            粗区域 A*、逐段细格时间感知 A*
  smoothing.py              时间语义视线平滑
  diagnosis.py              静态参考路径与阻挡归因
  engine.py                 规划、局部重规划与差异编排
  generator.py              固定种子样本生成器
  runner.py                 多任务、多时刻彩排记录器
  demo.py                   交互式时间推进/换样本/对比
  cli.py                    argparse 命令行
samples/                    内置生成样本
records/                    本地彩排记录
tests/                      unittest 验收测试
```

## 关卡格式

生成器输出 `shadow-stage/v1` JSON。核心字段如下：

```json
{
  "width": 30,
  "height": 16,
  "walkable": ["....", ".##."],
  "regions": ["0011", "0011"],
  "walls": [
    {"id": "W_GATE_TOP", "bbox": [12, 1, 12, 5]}
  ],
  "mechanisms": [
    {
      "id": "M_GATE",
      "bbox": [11, 6, 13, 7],
      "blocked_intervals": [[7, 30]],
      "state": "open"
    }
  ],
  "actors": [
    {
      "id": "A_STATION",
      "bbox": [3, 12, 4, 12],
      "station_intervals": [[0, 13]]
    }
  ],
  "tasks": [
    {
      "id": "T_GATE_DETOUR",
      "start": [2, 7],
      "goal": [20, 7],
      "start_time": 0,
      "withhold_sources": ["M_GATE"]
    }
  ],
  "timeline_end": 100
}
```

- `walkable` 支持字符串行或布尔/整数矩阵，`#`/`X` 表示不可通行。
- `regions` 支持数字字符串行或多维整数矩阵，每个格子必须带区域编号。
- `walls` 的 `bbox` 使用闭区间 `[min_x, min_y, max_x, max_y]`。
- 动态障碍的生效区间为闭区间 `[start, end]`。一个机关可提供 `blocked_intervals`、`open_intervals`、`intervals`、`events`、`open_at/close_at` 或 `state_changes`；配角使用 `station_intervals`。
- `withhold_sources` 只用于生成局部插入演示：先忽略这些来源规划基线，再把它们插入并触发重规划。正式时间是全量时间线。
- `timeline_end` 是演示允许推进到的最后一个逻辑时刻。

## 分层图与时间语义

`level.index` 是规划、平滑和归因共享的唯一索引：

- `fine_nodes[cell]` 包含 `cell`、静态可通行标志 `passable`、`region_id` 和四邻接关系。
- `region_nodes[region_id]` 包含区域号、区域是否有可通行格的 `passable` 标志和区域邻接关系。
- 粗图只使用静态拓扑。粗图完全无路时立即返回不可达，细图展开计数保持为 0。
- 粗图有路但最短区域序列被动态障碍截断时，会按确定性顺序尝试后续简单区域路径，再对每条序列逐段执行细格搜索。这既保留粗图短路语义，也避免最短区域序列的动态死路造成误判。

路径点格式为：

```json
{"x": 2, "y": 7, "time": 0, "region_id": 0}
```

每次上下左右移动耗时 1 个逻辑时刻。细格 A* 的状态是 `(cell, time)`，因此路径可以在机关生效前经过、在生效后绕行。动态格在任何时刻满足 `start <= time <= end` 时都不可进入。

细格搜索限定为不重复格点的简单路径，禁止用环路“原地等待”到机关关闭后再穿过；因此同一时刻得到的绕行或截断结论不会依赖未声明的等待策略。

## 平滑与局部重规划

细格路径拼接后，平滑器从当前点向最远可见点贪心合并。候选直线使用保守栅格覆盖，对角线过角时同时检查两个正交邻格，避免穿墙角。候选段上的每个格点按路径首尾时间插值得到到达时刻，再查询静态墙和该时刻的活跃动态障碍。

新障碍插入时执行以下步骤：

1. 只在旧路径的平滑点/线段上查找与新障碍 `[时刻, 格子]` 相交的部分。
2. 以首尾仍可通行的相邻点为锚点，在受挡窗口外扩 4 格的局部范围内重规划。
3. 只对新生成段重新平滑。
4. 前缀路径点保持完全一致；后缀的格子坐标逐点保持，若绕行耗时变化，后缀检查点时刻整体平移并在新时间线下重新验碰撞。
5. `ReplanDiff` 输出旧受影响序号、未变前缀/后缀点数量、删除点、新局部段点和触发来源/障碍编号。

若局部窗口失败，重规划返回 `failed`，并保留原路径用于对比，同时输出触发障碍的完整归因。

## 阻挡归因

每个动态障碍按实际区域交集拆成多个障碍片段。片段拥有独立的 `obstacle_id`、`region_id` 和裁剪后的 `bbox`，但共享原始 `source_id`。例如跨 R1/R2 的机关会拆成两条记录，最终归因中的来源仍指向同一个机关编号。

归因结论区分：

- `target_unwalkable`：目标越界或被静态墙体占据。
- `path_fully_truncated`：粗图静态断路、细图时间路径完全截断，或局部修复失败。
- `local_detour`：存在阻挡，但通过绕行仍然可达；也用于成功局部修复。
- `clear`：当前时间线下没有动态阻挡迫使绕行。

归因条目包含 `source_id`、`obstacle_id`、`kind`、`region_id`、`active_interval`、`segment`、`bbox`、`classification` 和 `triggers_replan`，可直接定位“哪件阻挡体、在哪个区域、哪个时刻挡住了旧路径的哪一段”。

## 记录文件

`python main.py run --sample ...` 默认写 `records/<sample>.record.json`，内容包括：

- 样本名称、种子、规范 JSON 的 SHA-256 摘要；
- 双层节点数和粗图边数；
- 动态来源摘要与按区域拆分后的片段数量；
- 每个任务的初始路径、局部插入基线与重规划差异；
- 所有逻辑事件边界时刻的推进视图；
- 汇总统计。

记录不含时间戳、随机数、绝对路径或集合迭代顺序。相同样本重复运行会生成字节完全相同的 JSON。

## 交互演示命令

```text
help                    命令帮助
level                   当前样本摘要
tasks                   任务列表
events                  当前活跃动态片段和下一个事件边界
time <t>                设置逻辑时刻
next [ticks]            跳到下一事件边界或前进指定时刻
path <task_id> [time]   当前路径
attr <task_id>          当前阻挡归因
load <sample.json>      原子加载另一份样本
compare <sample.json>   与另一份样本做只读对比
quit                    退出
```

`load` 会先完整解析新样本，解析成功后才替换当前会话；`time` 和 `path` 只重新计算视图，不修改关卡、事件时间线或已完成加载结果。

## 内置验收样本

`samples/sample_a.json` 与 `samples/sample_b.json` 由固定种子生成，模板植入：

- 跨两个区域的 `M_GATE`，插入后迫使角色从上层门道改走下层门道；
- 永久生效且跨区域的 `M_DOOR`，完整截断通往远侧的区域；
- `A_STATION` 站位直接压在短走廊上，插入后产生局部绕行；
- `T_TARGET_WALL` 的目标格本身位于静态墙内；
- 同一走廊在配角离开前/后的对比任务。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖：生成器字节确定性、双层索引字段、跨区来源拆分、闭区间时刻查询、路径动态避障、粗图无解时零细图展开、目标不可通行、完整截断、平滑前后时刻语义、机关/配角局部修复、修复失败归因、记录文件重复运行一致，以及演示推进不修改已加载关卡。


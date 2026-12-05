# 夜间巡查巡视线索推演内核

这是一个无随机外部依赖、逐步骤确定性的展厅巡视线索推演工具。它把巡逻者与玩家的配对输入、格点视线、警觉累积/衰减、已探索记忆抑制、提示预算状态机和局部改单增量重算串成一条可核对的时间线。

仓库内置固定种子样本 `levels/seed_42/`，同时提供可重复生成的关卡配置、遮挡格、参考视线与警觉真值，以及基于 `http.server` 的本地时间线诊断页。

## 环境与安装

- Python 3.10+
- NumPy（格网遮挡掩码与参考序列核对）

```bash
python3 -m pip install numpy
python3 -m pip install -e .
```

也可以不安装项目包，直接在仓库根目录执行本文中的模块命令。

## 快速运行

```bash
# 1. 用固定整数种子生成关卡、输入序列和真值
python3 generate_sample.py --seed 42 --output levels/seed_42

# 2. 对照 truth.json 核对当前内核
python3 verify_reference.py levels/seed_42

# 3. 启动本地诊断视图（0 端口会自动选择空闲端口）
python3 diagnostic_server.py --config-dir levels/seed_42 --host 127.0.0.1 --port 8000
```

诊断页地址为 `http://127.0.0.1:8000/`。命令行等价入口：

```bash
python3 -m patrol_hint.generator --seed 42 --output levels/seed_42
python3 -m patrol_hint.cli verify-reference levels/seed_42
python3 -m patrol_hint.server --config-dir levels/seed_42 --port 8000
```

## 配置目录

`level.json` 是完整输入，加载器优先读取它。若目录中没有 `level.json`，加载器会尝试合并以下拆分文件：

```text
grid.json              格网宽高与格子
obstacles.json         视线遮挡格
channels.json          已登记通道及其格点
targets.json           展柜/通道提示目标
patrol.json            巡逻者逐步骤位置、朝向、可选时刻
player_sequence.json   玩家逐步骤位置、时刻、交互事件
explored.json          初始已探索区域
hint_budget.json       提示预算与阈值
```

生成器另外写出 `truth.json` 与 `manifest.json`。`truth.json` 内嵌逐步视线/遮挡真值、警觉参考序列、提示度、提示触发和推迟候选；`manifest.json` 记录每个输出文件的 SHA-256。

格网坐标原点在左上角，`x` 向右、`y` 向下。格子值 `0`/`false`/`"."` 为可通视格，`1`/`true`/`"#"` 等为遮挡格。`grid.cells` 可为行字符串、二维数组或按行展开的一维数组。

`player` 与 `patrol` 各步骤数量必须一致。缺省 `step` 时按数组序归一为 `0..N-1`；若显式给出 `step`，必须与该序位相同，否则样本以业务码 `STEP_GAP` 拒绝。方向支持 `N/NE/E/SE/S/SW/W/NW`、中文方位、角度、`[dx, dy]`。

## 业务拒绝码

所有拒绝都是稳定的 JSON 业务错误，HTTP/CLI 均返回 `ok: false`、`code`、`error_code`、`message` 和可能的 `step`/`field`。

| 业务码 | 条件 |
| --- | --- |
| `STEP_GAP` | 玩家或巡逻步序缺号、重复、非连续、非从 0 开始 |
| `OUT_OF_BOUNDS` | 玩家、巡逻者、目标、探索区域或遮挡格越出格网 |
| `UNKNOWN_CHANNEL` | 步骤事件/通道引用未登记 |
| `PAIRING_MISMATCH` | 巡逻与玩家步骤或朝向序列长度不配对 |
| `INVALID_INPUT` | JSON/字段类型/时间值等无法解析 |
| `DUPLICATE_TARGET` | 提示目标 ID 重复 |

```bash
python3 -m patrol_hint.cli analyze levels/seed_42
python3 -m patrol_hint.cli analyze levels/seed_42 --step 11
```

## 视线判定

每一步从巡逻者格心到玩家格心生成闭合格子超覆盖射线（NumPy `bool` 掩码执行遮挡查询）。

- 巡逻者与玩家同格：直接可见，`reason = SAME_CELL`，`degenerate = same_cell`。
- 射线经过遮挡格内部：不可见，返回首个导致中断的 `blocker` 坐标。
- 射线仅贴遮挡格角点或边：默认仍阻断，`degenerate` 分别为 `corner_touch` / `edge_touch`。可通过 `vision.corner_touch_blocks`、`vision.edge_touch_blocks` 关闭对应策略。
- 多个遮挡格在同一位参接触射线时，按“进入参数、y、x”稳定排序，结果不依赖浮点遍历顺序。
- 超出 `vision.range_cells` 返回 `OUT_OF_RANGE`；超出巡逻朝向 `half_angle_degrees` 返回 `OUT_OF_FOV`。
- 玩家所在格本身是遮挡格：返回 `TARGET_BLOCKED`。
- 输出 `visibility.ray` 记录射线经过的格子、接触类型、是否遮挡及是否真正阻断。

## 警觉模型

警觉值在每一步更新并始终 clamp 到 `[0, alert.maximum]`：

```text
可见:      alert += gain_per_visible_step
同格可见:  gain 再乘 same_cell_gain_multiplier
不可见:    alert -= 停留步衰减 或 非停留步衰减
连续脱战:  在 unseen_streak >= disengaged_after_steps 时再加脱战衰减
最后:      round(clamp(alert, 0, maximum), round_digits)
```

输出同时包含 `alert_value`、`alert_state`（`none/light/focus/converge`）、`visible_streak`、`unseen_streak`、`stationary`、`disengaged`、`decay_applied` 和 `bounded`。零值固定为 `0.0`，长序列不会递推出负值或漂移。

## 记忆抑制与提示度

已探索集合从 `explored` 初始化，并默认随玩家当前位置增长；进入通道事件可把该通道登记为已探索。每个目标若有一个格点落在已探索集合中，即进入 `memory_hits`。

提示度计算：

```text
before = clamp(base_score + urgency_per_step * age, base_score, max_score)
prompt_score = before * (1 - suppression)    # 仅 memory_hit 时
```

未探索目标不参与抑制。输出每一步的目标 `prompt_score`、`score_before_suppression`、`memory_hit`、`introduced` 和 `suppression_gain`。

提示状态机按 `light < focus < converge` 阈值分级。候选必须未完成、达到阈值、且该级别尚未发送；同一步先按 `(-prompt_score, -importance, target_id)` 稳定排序，再按 `max_per_step` 与总预算裁决。

被推迟候选给出稳定原因：

| 原因 | 含义 |
| --- | --- |
| `same_step_priority` | 同一步优先级较低，被更高分候选占用名额 |
| `budget_exhausted` | 总提示预算已耗尽 |
| `cooldown` | 仍处于提示冷却 |
| `level_already_delivered` | 该目标该级别及更高级别已发送 |

`hint_timeline` 记录触发步、时刻、目标位置、级别、中英文标签、提示度、重要性和预算前后值。预算为 0 后不会产生新触发。

## 增量重算

```bash
python3 -m patrol_hint.cli increment levels/seed_42 \
  --step 11 \
  --changes '{"position":[6,1],"event":{"type":"pause"}}'
```

内核从第 11 步之前的检查点重放。依赖闭包覆盖警觉、记忆集合、已介绍/已完成目标、各级已发送提示和剩余预算；当新状态与原快照首次完全一致时停止重放并复用原后缀。改动步之前的前缀，以及收敛后的后缀，均按规范 JSON 字节校验。

输出 `incremental` 元数据包含：

- `affected_steps` / `recomputed_steps` / `recomputed_count`
- `converged` / `convergence_step`
- `prefix_byte_identical` / `prefix_sha256`
- `suffix_byte_identical` / `preserved_suffix_steps`
- `comparison.equal`
- `first_divergence_step` / `first_divergence_field`

默认同时执行一次全量重算，因此 `full_equivalent` 可直接判定增量结果是否与全量逐步一致；正常结果的分歧字段为 `null`。

## HTTP 诊断接口

服务启动时固定加载并推演一次配置，响应体使用排序键、UTF-8、无时间戳的规范 JSON，因此同一配置的重复查询逐字节一致。

```text
GET /                           HTML 时间线诊断页
GET /api/health                 配置摘要哈希
GET /api/meta                  关卡、预算与汇总
GET /api/timeline              全部步骤
GET /api/timeline?step=11      单个步骤
GET /api/step/11               单个步骤（路径形式）
GET /api/timeline/11           单个步骤（路径形式别名）
GET /api/hints                 提示触发列表
```

每个步骤包含 `visibility`、`visible`、`blocker`、`degenerate`、`alert_value`、`alert_state`、`memory_hits`、`prompt_scores`、`hint_level`、`delayed_candidates` 和预算状态。

## 测试与确定性

```bash
python3 -m pytest
python3 verify_reference.py levels/seed_42
```

测试覆盖：

- 三类业务码拒绝与统一步序
- 同格、普通遮挡、贴角退化、FOV/距离、目标格遮挡
- 警觉上界、衰减到精确零、NumPy 参考核对
- 已探索/未探索目标的记忆抑制
- 多候选稳定排序、预算耗尽与推迟理由
- 增量重算与全量一致、前缀逐字节不变
- 同种子生成器两次输出逐字节一致
- HTTP 同配置重复查询一致、按步骤寻址

公开可复用 Python 入口：

```python
from patrol_hint import analyze, incremental_analyze, load_level

level = load_level("levels/seed_42")
full = analyze(level)
incremental = incremental_analyze(level, 11, {"position": [6, 1]})
```

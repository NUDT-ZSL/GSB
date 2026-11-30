# MCTS Review Lab

面向棋类复盘分析的本地、可交互、可复核 MCTS 工作台。项目只依赖 Python 3 与 NumPy；搜索、分析、报告和网页都运行在本机，不访问外部服务，也不使用真实棋谱。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-678
python3 -m pip install -r requirements.txt

# 校验样本
python3 -m mcts_workbench validate samples/mini_tactics.json

# 命令行搜索，输出完整节点级证据
python3 -m mcts_workbench search samples/mini_tactics.json \
  --budget 256 --max-children 4 --seed 20261201 \
  --out artifacts/search-result.json

# 生成重复性、预算阈值与评估报告
python3 -m mcts_workbench report samples/mini_tactics.json \
  --budget 256 --max-children 4 --seed 20261201 \
  --budgets 8,16,24,32,48,64,96,128,192,256 \
  --repeats 3 --report-out artifacts/search-report.json

# 启动离线工作台
python3 -m mcts_workbench serve --port 8765
```

浏览器打开 <http://127.0.0.1:8765>。工作台默认载入 `samples/mini_tactics.json`，也可以直接编辑左侧 JSON 并应用。

## 工作台功能

- 推荐着法排序：访问次数、胜率、先验、综合评分、状态。
- 推荐证据：领先幅度、根层选择来源、平局次数、最佳子着法。
- 主要变例：沿根节点访问最多的安全路径提取，遇到终局、零访问、未展开前沿或扩展上限即停止并说明原因。
- 关键分支：搜索放弃、胜率波动、访问集中三类标注都直接引用节点访问统计。
- 可点击子树：选择任意候选或 PV 节点，查看其子树节点、选择依据和分项预算。
- 预算账目：每个根候选的分配、完成、截断、省略子着法与先验期望份额。
- 稳定性：固定种子多次搜索逐位核对；不同预算下绘制候选访问曲线并列出排序阈值区间。
- 搜索证据：节点快照、选择事件、扩展事件、回传记录四类表格，可按当前子树筛选。
- 报告导出：浏览器可直接下载当前搜索的完整评估报告。

网页上的点击、切换和筛选只重绘本地已有结果；只有“运行确定性搜索”会调用同一套 Python 内核重新计算。

## 输入契约

棋局是人工构造的有限博弈树。根节点的每个候选必须提供 `prior`；更深节点的 `prior` 可省略，此时按同层 `prior` 或叶子评估值归一化。`evaluation` 位于 `[0, 1]`，统一表示根方胜率。

```json
{
  "game_id": "mini-tactics-01",
  "title": "人工构造：六候选战术小棋局",
  "description": "可选说明",
  "root": {
    "id": "start",
    "evaluation": 0.5,
    "children": [
      {
        "id": "e4",
        "move": "1. e4",
        "prior": 0.29,
        "evaluation": 0.54,
        "children": [
          {
            "id": "e4-e5",
            "move": "1... e5",
            "prior": 0.32,
            "evaluation": 0.49,
            "children": []
          }
        ]
      }
    ]
  }
}
```

约束：

- 节点 `id` 全局唯一；省略时按输入路径生成稳定 ID。
- 根候选先验必须显式给出且非负；同层先验自动归一化，展示值为归一化后的先验。
- 非根节点必须提供非空 `move`。
- 最大深度 24。叶节点可以继续提供子节点，也可以作为终局评估节点。
- `budget` 范围 `[0, 200000]`，`max_children` 范围 `[1, 64]`。

## 确定性搜索规则

### 1. UCT / PUCT 选择

从根向叶选择时，对每个可访问子节点计算：

```text
Q(child) = child.value_sum / child.visits
U(child) = c_puct * child.prior * sqrt(parent.visits + 1) / (1 + child.visits)
score(child) = Q(child) + U(child)
```

- 未访问子节点优先访问，平局按先验降序、展开序号升序裁决。
- 已访问子节点先比较 `score`，容差内视为平局，再按先验降序、展开序号升序裁决。
- 每次选择都写入 `trace.selections`，包含父访问数、子访问数、Q、探索项、UCT、选择依据和平局候选。

### 2. 根预算与饥饿保护

- 根候选按动态 PUCT 竞争访问次数。
- 未访问项拥有最高访问优先级，因此预算足够时每个根候选至少获得一次模拟。
- 若 `budget < 候选数`，按先验降序保留前 `budget` 个分支；其余分支不进入根选择池，并写入 `budget_insufficient` 标记和原因，不会静默消失。
- `used_budget` 严格不超过 `budget`，每次成功回传恰好消耗 1 单位。

### 3. 扩展、评估与回传

- 第一次到达未展开节点时，子节点按先验降序保留前 `max_children` 个；其余写入 `omitted_source_ids` 和截断计数。
- 回传值是记录在案的轻量启发式评估加确定性模拟噪声：

```text
base_evaluation + rollout_noise * (2u - 1)
u = PCG64(BLAKE2b("seed|node_id|eval_index|base")).random()
```

- 每次回传都把同一个值沿完整选择路径更新；评估记录保存稳定键、随机数、基础评估、采样值和逐节点前后统计。
- 每个节点的统计满足：

```text
visits = direct_visits + sum(child.visits)
value_sum = direct_value_sum + sum(child.value_sum)
win_rate = value_sum / visits
```

因此任意节点的胜率都可以从直接叶样本与子节点统计独立复算。搜索结束时会递归校验这些等式，并输出 `node_stats_consistent`。

### 4. 排序与综合评分

推荐排序：

1. 有访问的分支优先；
2. 访问次数降序；
3. 胜率降序；
4. 综合评分降序；
5. 先验降序；
6. 根输入序号升序。

综合评分只用于展示和同访问量排序：

```text
0.55 * 访问份额 + 0.35 * 胜率 + 0.10 * 归一化先验
```

## 预算账目

账目按根候选统计：

- `allocated_simulations`：分配并实际执行的模拟数；
- `completed_simulations`：正常完成的回传数；
- `uncompleted_allocations`：未完成分配，正常搜索应为 0；
- `truncated_expansions`：子树内触发单节点扩展上限的展开次数；
- `omitted_children`：被上限裁掉的子着法数；
- `budget_insufficient`：是否因总预算小于候选数而未进入根选择池。

总账同时给出：

```text
assigned_total + unspent_budget = budget_total
```

平局裁决、扩展上限截断和预算不足标记均**不额外消耗模拟单位**，账目中会分别给出事件数并解释其预算影响。

## 稳定性与阈值解释

`report` 命令和网页会：

- 用同一棋局、同一参数、同一种子重复搜索，按整数访问次数与 `float.hex()` 逐位比较价值、胜率和排序。
- 在多个预算点重跑，绘制各候选访问次数曲线。
- 对每次排序变化给出 `[threshold_low, threshold_high]` 区间；`--refine` 在跨度不超过 512 时逐单位扫描，`threshold_high` 即排序首次出现的精确预算。
- 同时输出先验排名、胜率排名、探索项占比和换位双方统计，以区分“先验主导”和“探索项主导”。

## 本地 API

工作台使用标准库 `http.server`，只监听 `127.0.0.1`：

- `GET /api/samples`：样本列表；
- `GET /api/samples/<file>`：载入样本；
- `POST /api/search`：搜索、重复性检查和预算扫描；
- `POST /api/report`：只返回评估报告。

`POST /api/search` 示例：

```json
{
  "sample": "mini_tactics.json",
  "budget": 256,
  "max_children": 4,
  "seed": 20261201,
  "c_puct": 1.35,
  "rollout_noise": 0.06,
  "repeats": 3,
  "budgets": [8, 16, 24, 32, 48, 64, 96, 128, 192, 256],
  "refine": false
}
```

也可以把 `sample` 换成完整 `game` 对象。服务端与 CLI 调用同一个 `run_search`，没有第二套搜索逻辑。

## 验收与测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 人工样本在固定参数下的访问、价值和胜率验收值；
- 根选择序列与实际访问次数严格对应；
- `0..12` 预算下总额不超限、预算不足分支按先验保留；
- 每个节点统计可由直接样本和子节点统计复算；
- 扩展上限截断、PV 停止原因和账目记录；
- 固定种子三次运行 JSON 逐位一致；
- 重复性检查、预算阈值、原因证据和报告字段；
- CLI、本地 HTTP API 和离线字体资源。

样例参数与结果：

```text
game_id = mini-tactics-01
budget = 64
max_children = 4
seed = 20261201
推荐 = 1. Nf3
访问 = 19
胜率 = 0.586715052993683
主要变例 = 1. Nf3 -> 1... d5 -> 2. d4 -> 2... Nf6
```

## 项目结构

```text
mcts_workbench/
  engine.py      确定性 PUCT、预算、回传、证据与账目
  analysis.py    重复性检查、预算扫描、排序变化归因
  report.py      批次评估报告
  server.py      本地 HTTP API 与静态页面
  cli.py         search / report / validate / serve
  web/           离线工作台界面与本地中文字体
samples/         人工构造棋树
tests/           自动化验收测试
artifacts/       样例搜索结果与评估报告
```

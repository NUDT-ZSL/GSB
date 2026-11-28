# 珠宝镶嵌与客户圈声誉推演内核

这是一个只依赖 Python 3 标准库的本地推演项目，覆盖：

`固定种子样本 -> 镶嵌裁决 -> 估值拆分 -> 圈层估值解释 -> 声誉传播 -> 交涉裁决 -> SQLite 快照 -> 增量/全量比对 -> HTTP 诊断`

运行环境为 Linux / WSL Ubuntu，Python 3 即可，无需安装第三方包。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-553

# 生成 data/ 下的固定种子样本，并创建 data/simulation.db
python3 jewelry_sim.py generate --seed 42 --data-dir data --db data/simulation.db --force

# 对 base 快照做全量推演
python3 jewelry_sim.py simulate --db data/simulation.db --snapshot base --mode full

# 启动本地 HTTP 服务
python3 jewelry_sim.py serve --db data/simulation.db --host 127.0.0.1 --port 8765
```

生成的文件：

- `data/gems.json`：宝石样本
- `data/settings.json`：爪镶、包镶、轨道镶工艺表
- `data/circles.json`：客户圈、传播边、声誉档位与传播参数
- `data/orders.json`：订单与交涉指令序列
- `data/sample.json`：完整快照样本
- `data/manifest.json`：种子、载荷哈希与计数
- `data/simulation.db`：SQLite 快照与推演运行记录

## 项目结构

```text
jewelry_sim.py          命令行入口
jewelsim/
  rng.py                固定算法 SplitMix64
  domain.py             镶嵌、估值、档位、交涉、校验、依赖闭包
  samplegen.py          确定性样本与规模族样本
  simulator.py          顺序推演、传播、增量复用、全量比对
  store.py              SQLite 快照与运行记录
  server.py             标准库 HTTP API
tests/test_system.py    规则、边界、重启、HTTP、规模测试
```

## 核心规则

### 1. 镶嵌裁决

每件作品输入 `gem_id + setting_id + repair`，输出：

- `fit.raw_deviation_deg`：宝石切面角度与底座目标角度的原始偏差
- `fit.effective_deviation_deg`：修正后的有效偏差
- `defects_before_repair` / `defects` / `resolved_defects`
- `success`、`quality_score`
- `correction`：修正是否请求、是否尝试、是否成功、规则与原因

每项缺陷都带有 `code`、`constraint_id`、`attribution.gem_field`、`attribution.setting_field`、观测值、限制值、超限量、严重度与是否可修正。

三类约束：

| 约束 | 判定 | 可修正 |
| --- | --- | --- |
| 角度容差 | `abs(gem.facet_angle_deg - setting.target_facet_angle_deg) <= setting.angle_tolerance_deg` | 超限量不超过 `correction_capacity_deg` 时可修正 |
| 切面容量 | `gem.cut_faces <= setting.max_faces` | 否 |
| 克拉区间 | `setting.carat_min <= gem.carat <= setting.carat_max` | 否 |

修正成功后，有效角度偏差归零，记录 `resolved_defects`；仍存在任一缺陷时 `success=false`。

### 2. 估值拆分

所有金额使用整数美分，避免浮点求和误差。五项因子固定为：

```text
facet_light = 2500 + cut_faces*120 + round_half_up(max(0, tolerance-effective_gap)*600)
clarity     = clarity_points*900
color       = color_points*750
carat       = round_half_up(carat*38000)
craft       = base_craft + success_bonus - defect_penalty - correction_cost
total       = sum(五项)
```

结果记录 `factors`、`factor_sum_cents`、`total_cents`、`sum_matches_total=true`。

每个订单同时保存：

- `valuation_pre_repair`：未应用缺陷修复前的估值
- `valuation`：实际推演估值
- `repair_effect.factors`：五项因子逐项的 `pre_cents / post_cents / delta_cents`

净度分：`IF=10 ... SI2=4`；颜色分：`D=10 ... J=4`。

### 3. 圈层估值解释

同一作品会为每个客户圈生成一份解释估值：

```text
multiplier_ppm = clamp(
  1_000_000 + circle.valuation_bias_ppm + round_half_up((reputation-50)*3000),
  500_000,
  1_500_000
)
```

对五项因子用“最大余数法”按 `multiplier_ppm` 分配，因此每个圈层的五项贡献之和仍严格等于该圈层解释总估值。

### 4. 声誉档位与交涉

默认档位边界为左闭右开，100 含在最后一档：

| 档位 | 声誉 | 报价上限比例 | 卖方底价比例 | 客户最大反报价次数 |
| --- | --- | --- | --- | --- |
| cold | `[0,25)` | 0.70 | 0.58 | 1 |
| cautious | `[25,50)` | 0.82 | 0.66 | 2 |
| trusted | `[50,75)` | 0.90 | 0.72 | 3 |
| patron | `[75,100]` | 1.00 | 0.78 | 4 |

交涉指令支持：

- `offer`：卖方报价
- `concede`：卖方让步，金额必须不高于上一报价
- `accept`：接受当前客户反报价；尚无反报价时按档位上限成交
- `hold`：等待客户反报价
- `reject`：中止

边界规则是显式的：`amount <= cap` 成交，`amount == floor` 视为不低于底价；`amount < floor` 破裂；超过上限时客户以 `cap` 反报价，超过最大反报价次数后破裂。每条裁决都带 `basis`，内含档位、声誉、上下限、指令、上一报价、反报价次数和边界检查结果。

### 5. 声誉传播

每笔交付产生 `impulse_points`，其依据包括作品 `quality_score` 与交涉结果。传播图按订单逐轮迭代：

```text
delta_i = sum(上游信号 * 边权重 * decay * 上游信任度)
reputation_i = clamp(reputation_i + delta_i, 0, 100)
trust_i = clamp(trust_i + trust_learning_rate * delta_i/(1+abs(delta_i)), trust_min, trust_max)
```

每轮记录：

- 所有圈层的 `delta`
- `reputation`、`trust`
- `applied_residual`、`next_residual`
- 是否触达上下界

每条直接交付/边传播记录都在 `path_contributions` 中，包含 `path`、输入信号、边权重、衰减、信任度、贡献值和公式依据。

`decay` 必须位于 `[0,1]`。达到 `max_rounds` 时仍超过 `tolerance`，结果状态为 `error`，错误码为 `E_PROPAGATION_NOT_CONVERGED`，并给出最后一轮残差。

## 增量重推与全量比对

修改指令时先生成新的不可变快照，再执行依赖闭包：

1. 变更订单，或变更 gem/setting 后引用该样本的订单
2. 订单目标客户圈
3. 图中前向可达圈层
4. 能通过传播进入受影响圈层的订单
5. 发生变更的订单序列之后的状态依赖订单

增量运行复用闭包之前的完整订单结果，只重算受影响订单；随后另做一次全量运行，并递归比较所有领域字段。输出：

- `consistency.identical`
- `consistency.compared_items`
- `consistency.first_difference`，首个差异的 JSON 路径
- `dependency_closure`
- `incremental_recompute.reused_order_ids / recomputed_order_ids`

## 命令行

### 生成

```bash
python3 jewelry_sim.py generate \
  --seed 42 --gems 12 --circles 5 --orders 8 \
  --data-dir data --db data/simulation.db --force
```

### 模拟

```bash
python3 jewelry_sim.py simulate \
  --db data/simulation.db --snapshot base --mode full

python3 jewelry_sim.py simulate \
  --db data/simulation.db --snapshot snap-000001 --mode compare
```

### 离线提交指令

`ops.json`：

```json
[
  {
    "op": "update_order",
    "order_id": "ORD-0003",
    "changes": {
      "repair": true,
      "negotiation": [
        {"seq": 1, "action": "offer", "amount_cents": 70000},
        {"seq": 2, "action": "accept"}
      ]
    }
  }
]
```

```bash
python3 jewelry_sim.py apply \
  --db data/simulation.db --snapshot base --operations ops.json
```

支持的指令操作：

- `add_order`
- `update_order`
- `update_gem`
- `update_circle`
- `update_simulation`

### 诊断与规模基准

```bash
python3 jewelry_sim.py diagnostics \
  --db data/simulation.db --snapshot base --circle C-02 --order ORD-0003

python3 jewelry_sim.py benchmark \
  --seed 42 --sizes 5,8,12 --orders-per-circle 2 \
  --out data/benchmark.json
```

规模族样本只使用前向边，`C-00` 无入边；各规模下 `C-00` 的初始状态、订单脉冲和目标订单数一致，因此 `c00_target_history` 可逐项严格比较。基准还会对 `decay=0.0/0.5/0.999999/1.0` 与 `edge_weight=0.0/1.0` 做边界运行，并输出收敛残差、最终状态范围、错误码。

## HTTP API

服务默认监听 `127.0.0.1:8765`。所有响应为 JSON；异常请求返回稳定 `error.code`。

### 健康检查

```bash
curl -s http://127.0.0.1:8765/health
```

### 提交指令

```bash
curl -s -X POST http://127.0.0.1:8765/api/instructions \
  -H 'Content-Type: application/json' \
  -d '{
    "snapshot_id": "base",
    "operations": [
      {
        "op": "update_order",
        "order_id": "ORD-0003",
        "changes": {"repair": true}
      }
    ]
  }'
```

返回新快照 ID、样本差异、依赖闭包与载荷哈希。

### 触发重推

```bash
curl -s -X POST http://127.0.0.1:8765/api/recompute \
  -H 'Content-Type: application/json' \
  -d '{"snapshot_id": "snap-000001", "mode": "compare"}'
```

`mode=compare`（默认）会执行增量与全量两遍并返回一致性报告；`mode=full` 只执行全量。

### 诊断

```bash
curl -s 'http://127.0.0.1:8765/api/diagnostics?snapshot_id=base&circle_id=C-02&order_id=ORD-0003'
```

诊断视图包含：

- 每件作品的镶嵌缺陷与归因
- 五项估值拆分与修复前后因子变化
- 各客户圈解释估值
- 交涉逐指令裁决依据
- 逐轮声誉/信任/残差
- 传播路径贡献
- 最终圈层状态

其他端点：

- `GET /api/snapshots`
- `GET /api/runs?snapshot_id=base`
- `GET /api/result?snapshot_id=base`

### 稳定错误码

| 错误码 | HTTP | 触发示例 |
| --- | --- | --- |
| `E_UNKNOWN_CIRCLE` | 400 | 订单/更新指定不存在的客户圈 |
| `E_DUPLICATE_ORDER` | 409 | 新增已有 `order_id` |
| `E_NEGATIVE_CARAT` | 400 | 修改宝石克拉重为负数 |
| `E_INVALID_ORDER` | 400 | 订单结构错误 |
| `E_INVALID_AMOUNT` | 400 | 报价不是非负整数美分 |
| `E_UNKNOWN_SNAPSHOT` | 404 | 快照不存在 |
| `E_BAD_JSON` | 400 | 请求体不是合法 JSON |
| `E_PROPAGATION_NOT_CONVERGED` | 结果状态错误 | 达到轮次上限仍有残差 |

## 快照重启一致性

SQLite 表：

- `snapshots`：完整样本/指令载荷、父快照、种子、载荷哈希
- `runs`：全量、增量、比对运行结果与结果哈希

从任意已保存快照重新加载后，用同一快照配置再次推演，会得到相同的结果哈希。测试覆盖了“首次运行 -> 新建子快照 -> 新 Store 实例重载 -> 重推 -> 哈希一致”。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

当前覆盖：

- 镶嵌缺陷与成功修正
- 估值五项求和、修复前后逐因子差值
- 声誉档位边界
- 交涉报价 `cap`/`floor` 边界
- `decay=0` 收敛与不可收敛明确报错
- 增量重推复用前缀且与全量逐项一致
- 任意快照重启结果一致
- 不同规模下 `C-00` 轨迹严格一致
- HTTP 健康检查、提交、重推、诊断和三类稳定错误码

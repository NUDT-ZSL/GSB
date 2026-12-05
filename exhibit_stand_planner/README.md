# 回收木构展台逐回合拼装与倒塌诊断工具

仅使用 Python 3 标准库，无需网络或第三方包。程序从固定种子生成的构件清单、底座支撑点、初始装配图和逐回合指令出发，推进装配状态、分配自重载荷、判定加建/拆除、推演倒塌连锁，并输出回合账本、诊断视图、增量一致性、两次回放和参数调整对照 JSON。

## 快速开始

```bash
cd exhibit_stand_planner
python3 main.py demo
# 或
./run_demo.sh
```

`demo` 会：

1. 用固定种子 `20261206` 重新生成 `sample_data/` 下的四组输入、参数调整文件和 `ground_truth.json`。
2. 运行基线序列并写出 `output/baseline_report.json`、`output/cli_ledger.json` 等产物。
3. 执行同一输入两次回放、承载上限调整对照、分摊权重调整对照和全部真值检查。
4. 写出 `output/acceptance_report.json`；全部检查通过时进程退出码为 `0`。

只运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 命令行入口

标准子命令形式：

```bash
python3 main.py generate-sample --out-dir sample_data --seed 20261206

python3 main.py run \
  --components sample_data/components.json \
  --base-supports sample_data/base_supports.json \
  --assembly sample_data/initial_assembly.json \
  --commands sample_data/commands.json \
  --output output/report.json \
  --ledger-out output/ledger.json \
  --diagnostics-out output/diagnostics.json

python3 main.py diagnose --report output/report.json --turn 3 --output output/diagnostic_turn3.json

python3 main.py replay \
  --components sample_data/components.json \
  --base-supports sample_data/base_supports.json \
  --assembly sample_data/initial_assembly.json \
  --commands sample_data/commands.json \
  --output output/replay.json

python3 main.py compare \
  --baseline-components sample_data/components.json \
  --adjusted-components sample_data/components_capacity_adjusted.json \
  --base-supports sample_data/base_supports.json \
  --assembly sample_data/initial_assembly.json \
  --commands sample_data/commands.json \
  --output output/capacity_comparison.json

python3 main.py verify-sample --sample-dir sample_data --output output/acceptance_report.json
```

也支持四个路径的直接位置参数形式：

```bash
python3 main.py sample_data/components.json \
  sample_data/base_supports.json \
  sample_data/initial_assembly.json \
  sample_data/commands.json \
  output/direct_report.json
```

`run` 的完整报告包含 `initial_view`、`ledger` 和 `diagnostics`。`--ledger-out` 与 `--diagnostics-out` 可分别抽取账本和全部诊断视图。

## 输入 JSON 契约

四个输入文件分别对应：

- `components.json`：构件清单。
- `base_supports.json`：底座有限支撑点。
- `initial_assembly.json`：初始构件连接与支撑接触。
- `commands.json`：按回合和逻辑序号排列的加建、拆除、切边指令。

### 构件清单

```json
{
  "seed": 20261206,
  "components": [
    {
      "id": "C-L3-WEAK",
      "name": "第三层展示架",
      "level": 3,
      "self_weight": 58.0,
      "load_capacity": 90.0,
      "interface_type": "TENON-A",
      "allocation_weight": 1.0,
      "weak_interface_id": "C-L3-WEAK/BOTTOM",
      "interfaces": [
        {"id": "C-L3-WEAK/BOTTOM", "interface_type": "TENON-A", "role": "bottom"},
        {"id": "C-L3-WEAK/TOP", "interface_type": "TENON-A", "role": "top"}
      ]
    }
  ]
}
```

校验规则：

- `id` 非空且全局唯一。
- `self_weight` 为有限非负数。
- `load_capacity` 必须为有限正数。
- `level` 为不小于 `1` 的整数。
- `interface_type` 非空；每个接口也可声明自己的类型。
- `allocation_weight` 若提供必须为正数。
- 所有构件接口和底座接口的 `interface_id` 必须全局唯一，边只能引用已声明接口。
- `weak_interface_id` 必须引用该构件已声明接口；它用于标记注入的薄弱接口真值。

### 底座支撑点

```json
{
  "base_supports": [
    {"id": "BASE-A", "interface_id": "BASE-A/IF", "interface_type": "TENON-A", "label": "底座支撑点 A", "allocation_weight": 1.0}
  ]
}
```

### 初始装配图

`connections` 表示高层构件到低层构件的承重接口连接；`support_contacts` 表示构件到底座支撑点的接触。所有有向承重边必须从较高 `level` 指向较低 `level`，因此层级和连接天然无环；程序仍执行显式有向环检测。

```json
{
  "active_component_ids": ["C-L1-A", "C-L1-B", "C-L1-C"],
  "connections": [
    {
      "id": "CN-L2MAIN-L1A",
      "upper_component_id": "C-L2-MAIN",
      "upper_interface_id": "C-L2-MAIN/BOTTOM-A",
      "lower_component_id": "C-L1-A",
      "lower_interface_id": "C-L1-A/TOP",
      "interface_type": "TENON-A",
      "allocation_weight": 1.0
    }
  ],
  "support_contacts": [
    {
      "id": "SC-L1A-BASEA",
      "support_id": "BASE-A",
      "base_interface_id": "BASE-A/IF",
      "component_id": "C-L1-A",
      "component_interface_id": "C-L1-A/BOTTOM",
      "interface_type": "TENON-A",
      "allocation_weight": 1.0
    }
  ]
}
```

初始活动构件必须能沿有向承重边到达某个底座支撑点，否则装载返回 `E_SCHEMA`。

### 逐回合指令

每个回合包含 `turn` 和 `instructions`；每条指令有回合内唯一逻辑序号 `seq`。同一回合按数组/序号顺序逐条应用，只有被接受的指令改变状态；某条被拒不影响后续指令。

加建：

```json
{
  "seq": 2,
  "op": "add",
  "component_id": "C-L2-MAIN",
  "attachments": [
    {
      "edge_id": "CN-L2MAIN-L1A",
      "attachment_type": "connection",
      "lower_component_id": "C-L1-A",
      "lower_interface_id": "C-L1-A/TOP",
      "component_interface_id": "C-L2-MAIN/BOTTOM-A",
      "interface_type": "TENON-A"
    }
  ]
}
```

`attachment_type` 为 `connection` 或 `support`。一个加建指令可包含多个 `attachments`，用于同时搭在多条支撑路径上；任一附件校验失败则整条加建不提交。

拆除构件：

```json
{"seq": 3, "op": "remove", "component_id": "C-L1-A"}
```

切断已有边（用于模拟拆除下层支撑接触或接口）：

```json
{"seq": 1, "op": "cut_edge", "edge_id": "SC-L1C-BASED"}
```

语义拒绝码：

- `E_INTERFACE`：接口类型、层级位置或接口占用不兼容。
- `E_UNSUPPORTED`：锚定构件不活跃或到底座的支撑路径不可用。
- `E_HAS_DEPENDENT`：目标构件仍有直接或传递的上层依赖。
- 另有 `E_ALREADY_ACTIVE`、`E_NOT_ACTIVE`、`E_EDGE_NOT_FOUND`、`E_DUPLICATE_EDGE` 等状态码。

装载期结构错误统一返回 `E_SCHEMA`，错误对象包含 `component_id`、`interface_id` 和 `field_path`；CLI 以退出码 `2` 输出错误 JSON。

## 载荷与倒塌模型

有向边方向统一为“载荷来源 → 承托目标”：

- 构件连接：上层构件 → 下层构件。
- 支撑接触：构件 → 底座支撑点。

对每个构件 `c`：

```text
F(c) = self_weight(c) + Σ transferred(u -> c)
transferred(u -> v) = F(u) × weight(u,v) / Σ weight(u, outgoing edges of u)
utilization(c) = F(c) / load_capacity(c)
```

边的 `allocation_weight` 优先；未显式给出时，连接边使用下方构件的 `allocation_weight`，支撑接触使用底座支撑点的 `allocation_weight`。多条路径按归一化权重分摊，同一来源载荷不会重复计入。

增量重算以本次变异涉及的无向支撑连通闭包为范围：闭包内构件从头重算，闭包外构件复用上回合末结果。每个回合同时运行独立全量重算并逐构件比较，容差为 `rel_tol=1e-9`、`abs_tol=1e-12`。样本中所有回合的最大绝对差均为 `0.0`。

倒塌推演：

- 超载根源：`F(c) > load_capacity(c)`，归因 `INTERFACE_OVERLOAD`，定位 `weak_interface_id` 或关键承载边。
- 切断根源：本轮 `cut_edge` 的直接源端点失去到底座路径，归因 `SUPPORT_PATH_CUT`，记录被切边。
- 多根源按构件层级从低到高处理；失稳沿反向依赖边传播到上层构件。
- 序列每项包含顺序、构件、触发构件、传播边、边角色、受力占比和完整 `cause_chain`。
- 倒塌后将序列构件标记为 `collapsed`，移除其活动节点和 incident edges，并重新计算剩余稳定结构缓存，供下一回合增量使用。

## 内置样本与验收真值

固定种子样本构造了两条独立倒塌原因链和四类拒绝判定：

| 回合 | 关键指令 | 结果 |
| --- | --- | --- |
| T1 | 尝试加接口类型错误的 `C-X-BAD`；加双路径 `C-L2-MAIN`；尝试拆 `C-L1-A` | `E_INTERFACE`；接受；`E_HAS_DEPENDENT` |
| T2 | 切断 `SC-L1C-BASED`；再向已失路径的 `C-L1-C` 加 `C-L2-EXT` | 切边接受；加建 `E_UNSUPPORTED`；`C-L1-C` 因支撑切断倒塌 |
| T3 | 加薄弱第三层 `C-L3-WEAK` 和第四层 `C-L4-DISPLAY`；尝试拆 `C-L2-MAIN` | `C-L3` 受力 `104`、上限 `90`、占比 `115.56%`；倒塌序列 `C-L3-WEAK → C-L4-DISPLAY`；拆除被 `E_HAS_DEPENDENT` 拒绝 |
| T4 | 基线中依次拆除 `C-L2-MAIN`、`C-L1-A` | 两者均无活动上层依赖，接受，无新倒塌 |

参数对照文件：

- `components_capacity_adjusted.json`：将 `C-L3-WEAK.load_capacity` 从 `90` 提高到 `260`。T1/T2 账本逐项不变；T3 不再超载和倒塌；T4 两次拆除因 `C-L3/C-L4` 仍在而变为 `E_HAS_DEPENDENT`。
- `components_weight_adjusted.json`：将 `C-L1-A.allocation_weight` 从 `1` 改为 `3`。双路径分摊从 `50:50` 变为 `75:25`；T1/T2/T3 的 `C-L1-A/C-L1-B` 受力改变，倒塌顺序和原因链不变；T4 最终账本恢复为仅剩 `C-L1-B=24`，该回合逐项不变。

`output/acceptance_report.json` 汇总 41 项检查，覆盖：

- E_SCHEMA 错误定位。
- 四条预期拒绝码及顺序。
- 超限清单与注入薄弱接口一致。
- 两条倒塌序列、传播边和归因类型。
- 诊断受力与账本一致。
- 每回合增量与全量受力一致。
- 同一输入两次回放的完整 canonical hash 和 JSON 差异为零。
- 容量调整只影响预期 T3/T4 和牵连构件。
- 权重调整只改变预期载荷分摊回合，不改变倒塌真值。
- 调整后第二组输入自身两次回放一致。

## 输出 JSON 位置

运行 `demo` 后主要产物：

- `output/baseline_report.json`：基线完整报告（账本 + 诊断 + 初始视图）。
- `output/ledger.json` 对应的 CLI 产物为 `output/cli_ledger.json`。
- `output/diagnostics.json` 对应的 CLI 产物为 `output/cli_diagnostics.json`。
- `output/diagnostic_turn3.json`：T3 单回合诊断视图示例。
- `output/replay_report.json`：基线两次回放完整对照。
- `output/capacity_comparison.json`：容量参数改动前后逐回合差异表。
- `output/weight_comparison.json`：分摊权重改动前后逐回合差异表。
- `output/capacity_adjusted_report.json`、`output/weight_adjusted_report.json`：调整组完整报告。
- `output/acceptance_report.json`：验收总报告。

自定义输入时，建议先运行 `python3 main.py run ... --output output/custom_report.json`；若返回 `E_SCHEMA`，按 `errors[].field_path` 和 `interface_id` 修正；若账本中出现预期外拒绝或倒塌，用 `diagnose --turn <n>` 查看节点受力、边状态和 `cause_chain`。

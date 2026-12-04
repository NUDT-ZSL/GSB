# 港口岸基作业服务拓扑分布调度内核

这是一个完全本地、确定性、可反复运行的调度内核，用于解释泊位改造期间岸基服务
Pod 的绑定、偏斜与阻塞原因。它不连接任何真实集群，读取一份场景 JSON，按逻辑时刻
推进滚动升级、节点下线和缩容事件，并输出可供作业班组核对的账目。

内核覆盖：

- `topologySpreadConstraints` 字段校验与标签选择器成员展开。
- `DoNotSchedule` 硬约束准入和逐故障域拒绝依据。
- `ScheduleAnyway` 偏斜增量、容量余量与字典序联合打分。
- 节点下线、缩容后的副本重算和再平衡建议。
- 节点/Pod 拓扑标签缺失、拓扑键不匹配的单独归类。
- 逐时刻快照、绑定决策、归因清单、偏斜账目和独立重算核对器。

## 快速开始

准备 Python 3 和 NumPy：

```bash
python3 -m pip install -r requirements.txt
```

生成全部内置样本，运行并核对：

```bash
python3 schedule_kernel.py demo --seed 20261204
```

也可以分步执行：

```bash
# 生成确定性样本与真值摘要到 samples/
python3 generate_samples.py --seed 20261204

# 只调度其中一个场景，输出到 artifacts/hard_block/
python3 schedule_kernel.py run \
  --scenario samples/hard_block.json \
  --out artifacts/hard_block

# 独立重算并核对。绑定、逐时刻偏斜计数或被拒域不一致时返回非零
python3 schedule_kernel.py check \
  --scenario samples/hard_block.json \
  --run-dir artifacts/hard_block
```

也可以不先落盘输入，直接用种子生成并调度：

```bash
python3 schedule_kernel.py run \
  --profile soft_stack --seed 77 --out artifacts/soft_stack_seed77
```

## 目录

```text
generate_samples.py           # 仓库根目录确定性生成器入口
schedule_kernel.py            # run / check / generate / demo 子命令
port_scheduler/
  config.py                   # 输入校验、规范化、事件解析
  engine.py                   # 调度状态机、偏斜账目、再平衡
  checker.py                  # 独立参考重算与差异核对
  generator.py                # 固定种子样本生成
  labels.py                   # labelSelector 校验与匹配
  cli.py                      # 命令与文件落盘
samples/                      # 内置场景和 *.truth.json 真值摘要
artifacts/                    # 调度输出、差异核对依据
tests/                        # unittest 验收测试
```

## 场景格式

场景是一个 JSON 对象。最小示例：

```json
{
  "formatVersion": 1,
  "seed": 42,
  "profile": "hard_block",
  "groups": [
    {
      "name": "shore-service",
      "templateLabels": {"app": "shore-service"},
      "pods": [
        {"name": "shore-service-0", "labels": {"app": "shore-service"}}
      ],
      "topologySpreadConstraints": [
        {
          "maxSkew": 1,
          "whenUnsatisfiable": "DoNotSchedule",
          "topologyKey": "topology.kubernetes.io/zone",
          "labelSelector": {"matchLabels": {"app": "shore-service"}}
        }
      ]
    }
  ],
  "nodes": [
    {
      "name": "node-a-1",
      "labels": {
        "topology.kubernetes.io/zone": "berth-a"
      },
      "allocatablePods": 4
    }
  ],
  "existingPods": [
    {
      "name": "shore-service-1",
      "labels": {"app": "shore-service"},
      "nodeName": "node-a-1"
    }
  ],
  "events": [
    {
      "t": 1,
      "type": "rollout",
      "group": "shore-service",
      "pods": [
        {"name": "shore-service-2", "labels": {"app": "shore-service"}}
      ]
    }
  ]
}
```

### 字段说明

- `groups[].name`：组唯一标识。
- `groups[].pods`：已声明的候选成员；用于按 `labelSelector` 展开成员 Pod 列表，
  不会自动调度。
- `groups[].pendingPods`：可选，在 `t=0` 进入待调度队列。
- `groups[].templateLabels`：事件 Pod 未写 `labels` 时的默认标签。
- `groups[].topologySpreadConstraints`：支持多项约束；某项非法会使该组整体无效，
  该组不会产生任何绑定。
- `nodes[].allocatablePods`：节点可分配的 Pod 槽位总数；现存 Pod 与本次已绑定 Pod
  都按一槽计算。
- `nodes[].online`：可选，默认 `true`；`ready=false` 也按初始下线处理。
- `nodes[].topologyLabels`：可选；若提供，则作为独立拓扑标签快照，否则使用
  `labels`。
- `existingPods[].nodeName`：现存 Pod 所在节点；可选 `topologyLabels` 用于报告
  Pod 级拓扑快照冲突。
- `events[].t`（也接受 `at`/`logicalTime`）：非负整数逻辑时刻。

### 事件

```json
{"t": 2, "type": "node_offline", "node": "node-a-1"}
{"t": 3, "type": "scale_down", "group": "g", "pod": "g-old-1"}
{"t": 4, "type": "rollout", "group": "g",
 "pods": [{"name": "g-new-1", "labels": {"app": "g"}}]}
```

- `node_offline`：节点退出候选集，节点上的活动 Pod 被记为撤回；若该故障域已无在线
  节点，整个故障域从分布中剔除。
- `scale_down`：支持 `pod`、`pods` 或 `group + count`。显式 `pod` 最可审计；计数形式
  按 `(nodeName, podName)` 字典序确定地撤除。
- `rollout`：把 Pod 加入待调度队列。未绑定 Pod 保留在队列中，在后续逻辑时刻重试，
  因此能体现“反复被拒”。
- `schedule_pending`：触发一个逻辑时刻；当前实现不额外改变状态。

同一时刻的事件按输入顺序应用，所有事件应用后再统一调度待处理 Pod。程序按固定
字典序和稳定排序生成结果。

## 约束与调度规则

### 校验

每条约束逐字段校验，错误记录带完整字段路径，例如：

```text
groups[0].topologySpreadConstraints[0].maxSkew
```

- `maxSkew` 必须是非负整数，布尔值不算整数。
- `whenUnsatisfiable` 只能是 `DoNotSchedule` 或 `ScheduleAnyway`。
- `topologyKey` 必须是非空字符串。
- `labelSelector` 必须合法，支持 `matchLabels` 和
  `In`、`NotIn`、`Exists`、`DoesNotExist` 表达式。
- 任一约束非法时，该组不产生绑定，其他合法组仍可继续运行。

### 故障域计数

每个逻辑时刻，按约束的 `topologyKey` 将在线、具备该键的节点归入故障域。选择器匹配
的活动 Pod 才进入对应故障域计数，包括值为零的在线故障域。

```text
实测偏斜 = 各故障域副本计数的最大值 - 最小值
```

节点缺少拓扑键、拓扑值为空或拓扑键不匹配时，该节点不会形成伪故障域，也不会把其
上的 Pod 计入分布；对应记录单独列入 `labelIssues`。当选择器匹配不到任何活动 Pod
时，明确输出 `no_matching_pods`，零偏斜只作信息展示，不会被误报为超限。

### DoNotSchedule

对每个候选故障域做“放入一个副本”的假设：

```text
放入后偏斜 = max(放入后的故障域计数) - min(放入后的故障域计数)
```

若放入后偏斜大于 `maxSkew`，该故障域下所有节点被排除。输出包括：

- 放入前后逐域计数；
- 放入后偏斜与 `maxSkew`；
- 每个被拒故障域的可读原因；
- 仍可选的故障域集合。

全部故障域被拒时不产生绑定，Pod 保持 pending，并记录
`hard_constraint_blocked`。

### ScheduleAnyway

软约束不对 `maxSkew` 做硬拒绝，只在候选节点上计算联合分数：

1. 放入后偏斜增量小者优先；
2. 增量相同时，节点剩余容量大者优先；
3. 仍并列时，按故障域标识、节点名的字典序定序。

评分向量使用 NumPy 计算并保留完整的候选排序。只有最后一个泊位在线时，软约束会
按规则把新副本堆到该泊位，从而可用账目解释“软约束放任堆叠”。

### 容量

节点剩余容量等于 `allocatablePods` 减去该节点全部活动 Pod 数，包括不属于当前组的
Pod。容量耗尽本身是节点过滤原因，不会伪造拓扑偏斜原因。

### 再平衡

对实测偏斜超过 `maxSkew` 的组，建议迁出一个位于源故障域、且目标故障域有空余容量
的副本。输出：

- 源故障域与可迁出的 Pod；
- 目的故障域；
- 迁移前的逐域计数与偏斜；
- 迁移后的逐域计数与可达偏斜；
- 是否达到 `maxSkew`。

若只剩一个故障域或所有目的域没有空余容量，则明确输出不可再平衡原因。

## 输出文件

`run` 将以下文件写入 `--out` 目录：

| 文件 | 内容 |
| --- | --- |
| `scenario.json` | 本次实际读取或生成的输入快照 |
| `normalized.json` | 规范化约束、成员 Pod 列表和组有效性 |
| `validation.json` | 字段路径错误、警告 |
| `snapshots.json` / `snapshots.jsonl` | 逐逻辑时刻的完整账目 |
| `decisions.json` | 每个待调度 Pod 的绑定/未绑定决策 |
| `bindings.json` | 最终现存与已调度 Pod 的节点归属 |
| `ledger.json` | 每个时刻逐组、逐约束的计数与偏斜变化 |
| `attribution.json` | 非法约束、标签缺失、事件错误、未绑定原因 |
| `label_issues.json` | 去重后的标签缺失/拓扑键不匹配清单 |
| `rebalance.json` | 全事件序列中的再平衡建议 |
| `summary.json` | 最终组状态、pending Pod、分支结论 |
| `manifest.json` | 输出文件清单 |
| `run.json` | 上述主要内容的合并结果，供核对器读取 |

每个快照组账目包含 `counts`、`minCount`、`maxCount`、`observedSkew`、
`withinMaxSkew`、`admissionProbe`、`rejectedDomains`、`admissibleDomains`、
`decisions` 和 `rebalances`。硬约束被拒域在 `admissionProbe.rejectedDomains`
中保留放入前后计数，适合直接向班组解释。

`demo` 还会在输出根目录写入 `acceptance_report.json`，汇总每个内置场景的
核对退出码、差异、分支结论与待处理 Pod。

## 独立核对器

核对器不调用调度引擎的决策函数，而是从原始场景按同一规则重新实现参考状态机，
核对：

- 最终每个 Pod 的节点绑定；
- 每个时刻每个 Pod 的决策状态和节点；
- 每个时刻每组、每约束的逐故障域计数；
- 每个时刻的被拒域和可选域集合；
- 每个 Pod 决策携带的被拒域。

```bash
python3 schedule_kernel.py check \
  --scenario samples/label_missing.json \
  --run-dir artifacts/label_missing
```

退出码：

- `check`：`0` 一致；`1` 有差异；`2` 输入/文件错误。差异摘要写标准错误。
- `run`：`0` 成功；`2` 输入校验存在错误。存在错误时仍会为合法组落盘账目。
- `generate` / `demo`：`0` 成功；`demo` 任一场景核对失败则返回 `1`。

## 内置样本

`python3 generate_samples.py --seed <n>` 默认生成：

| profile | 失衡量级 | 验收分支 |
| --- | --- | --- |
| `hard_block` | 初始 `[3,0,0]`，`maxSkew=1` | 所有候选域放入后均超限，Pod 保持 pending |
| `soft_stack` | 泊位陆续下线，只剩一个故障域 | `ScheduleAnyway` 将副本堆叠到最后一个泊位 |
| `label_missing` | 两个节点缺拓扑键/拓扑键不匹配 | 缺陷节点及其 Pod 从分布剔除，不伪造偏斜 |
| `no_existing_match` | 初始无选择器匹配 Pod | 输出 `no_matching_pods` 处理结论 |
| `rebalance` | 初始 `[4,1,1]`，缩容后重算 | 生成迁出源域、目的域和迁移后偏斜 |

每个场景同时生成 `<profile>.truth.json`，包含生成器真值的初始逐域计数、
初始偏斜、排除标签节点和预期分支。

`samples/invalid_constraints.json` 是手工校验样本：非法组记录带路径的字段错误且
不产生绑定，合法组仍继续调度；`run` 对其返回退出码 `2`。

可通过参数改变规模与失真程度：

```bash
python3 generate_samples.py \
  --seed 98765 \
  --domains 6 \
  --nodes-per-domain 2 \
  --capacity 10 \
  --rollout-count 9 \
  --skew-level 3 \
  --profiles hard_block rebalance \
  --out-dir samples/scaled
```

固定 `seed` 与生成参数下，样本和真值文件逐字节一致；换种子会改变命名、容量抖动
等规模信息。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖非法字段路径、非法组不绑定、硬阻塞、软堆叠、标签缺失、无匹配 Pod、
缩容后的偏斜变化、再平衡、生成器确定性、引擎确定性和核对器篡改检测。

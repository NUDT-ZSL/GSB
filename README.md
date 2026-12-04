# 咖啡烘焙卡牌推演内核

这是一个仅使用 Python 标准库实现的本地确定性推演程序。它读取烘焙卡牌、配方轮次触发来源、状态上下界与阶段条件，输出逐轮生效序列、状态前后值、写冲突中间值、顺延与重校验记录、响应触发消费清单和阶段证据链。

仓库内已提交固定种子 `20261205` 生成的样本：

```text
samples/fixed/config.json
samples/fixed/generator_truth.json
samples/fixed/revision.json
```

样本覆盖同优先级按导入顺序裁决、同轮多卡写同一状态键、前置条件被同轮高顺位卡牌打失效并顺延、主动触发与响应触发互斥、响应令牌跨轮消费、温度/明度上下界截断、未消费响应触发和阶段证据链。

## 快速开始

要求 Python 3.10 及以上，不需要安装第三方包。

```bash
python3 roast_sim.py validate --config samples/fixed/config.json
python3 roast_sim.py run --config samples/fixed/config.json --output artifacts/full-run.json
python3 roast_sim.py diagnose --config samples/fixed/config.json
python3 roast_sim.py replay \
  --config samples/fixed/config.json \
  --revision samples/fixed/revision.json
python3 roast_sim.py verify \
  --config samples/fixed/config.json \
  --truth samples/fixed/generator_truth.json \
  --revision samples/fixed/revision.json
```

也可以使用模块入口：

```bash
python3 -m roast_sim diagnose --config samples/fixed/config.json
```

重新生成固定样本：

```bash
python3 roast_sim.py generate --seed 20261205 --out samples/fixed
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

所有动作均在本地执行，不需要网络或外部服务。

## 配置文件

根对象包含 `state`、`bounds`、`cards`、`recipe` 和可选的 `stages`。

```json
{
  "state": {
    "temperature": 80,
    "bean_lightness": 93
  },
  "bounds": {
    "temperature": {"min": 20, "max": 220},
    "bean_lightness": {"min": 20, "max": 100}
  },
  "cards": [
    {
      "id": "C01",
      "name": "装豆预热",
      "priority": 45,
      "activation": "active",
      "triggers": ["r1_preheat"],
      "prerequisites": [],
      "effects": [
        {"target": "temperature", "operation": "add", "value": 9},
        {"target": "bean_lightness", "operation": "add", "value": 1}
      ],
      "stage_marks": ["loaded"],
      "emits": []
    }
  ],
  "recipe": {
    "max_rounds": 6,
    "rounds": [
      {"round": 1, "triggers": ["r1_preheat"]}
    ]
  },
  "stages": []
}
```

### 卡牌字段

- `id`：非空且全局唯一的字符串。
- `priority`：整数。每轮候选先按 `priority` 降序排列。
- `import_order`：不写入配置，由 `cards` 数组下标推导，输出时为从 1 开始的导入顺序。同优先级按它升序排列。
- `prerequisites`：必须存在，可为空数组。
- `effects`：效果数组。`target` 为 `temperature` 或 `bean_lightness`；`operation` 为 `add` 或 `set`；`value` 为数值。缺省 `operation` 为 `add`。
- `activation`：`active` 或 `response`，缺省为 `active`。
- `triggers`：字符串数组，缺省为 `[card.id]`。主动卡匹配配方轮次来源，响应卡匹配响应令牌来源。
- `emits`：生效后发出的响应令牌来源数组。
- `stage_marks`：生效后写入阶段标记账本的字符串数组。

### 前置条件

支持四类前置条件：

```json
{"type": "state", "key": "temperature", "operator": ">=", "value": 150}
{"type": "card_applied", "card_id": "C03"}
{"type": "mark", "mark": "first_crack", "min_count": 1}
{"type": "round", "operator": ">=", "value": 3}
```

比较运算符为 `>=`、`<=`、`>`、`<`、`==`、`!=`。`card_applied` 引用不存在的卡牌会拒绝整份配置。

### 配方

- `recipe.rounds` 内每项的 `round` 必须为正整数且不得重复。
- `triggers` 是该轮的主动触发来源字符串。
- `max_rounds` 可显式给出，默认取配方最大轮次。建议显式多留一轮，以便最后一轮产生的顺延卡牌获得重校验机会。

### 阶段

```json
{
  "id": "first_crack",
  "name": "一爆期",
  "conditions": [
    {"type": "mark", "mark": "first_crack", "min_count": 1},
    {"type": "state", "key": "temperature", "operator": ">=", "value": 200},
    {"type": "state", "key": "bean_lightness", "operator": "<=", "value": 80}
  ]
}
```

阶段条件在初始状态以及每张卡牌生效后的检查点逐一评估。所有条件在同一检查点同时成立，阶段才算达成。输出会给出首次达成轮次、生效卡牌、每项条件的首次满足证据和最终状态是否仍满足的结论。

## 推演语义

### 候选与排序

每轮开始时收集：

- 主动卡：`activation=active`，且其 `triggers` 与配方本轮来源有交集。
- 响应卡：`activation=response`，且其 `triggers` 匹配尚未消费的响应令牌。
- 上一轮顺延卡：保留原触发上下文，不再要求本轮出现新的触发来源。

每次挑选前都重新收集候选并重新校验前置条件，实际生效顺序为：

1. `priority` 降序；
2. 同优先级按 `import_order` 升序。

每张生效记录包含 `selection_basis`，明确输出两个排序字段、字段路径和当前值。

### 串行效果与写冲突

同一轮卡牌不会并行写状态，而是按裁决顺序逐张串行应用。每个效果立即改变状态并立即裁剪到 `bounds`。若一轮内同一状态键被多次写入，输出：

- 每次写入前值、附加后的原始值、裁剪后的值；
- 被下一张写卡覆盖的中间值及覆盖它的卡牌编号；
- 该轮该键的初始值、最终值和写卡序列。

### 前置失效与顺延

某张候选卡牌在当前检查点前置条件成立，但更高顺位卡牌生效后使其前置条件失效时：

1. 该候选不再参与本轮后续竞争；
2. 记录顺延轮次、触发原因、导致失效的卡牌和失败条件；
3. 下一轮保留原触发上下文重新校验；
4. 输出下一轮开始时的重校验结论，以及后续由哪张卡牌生效后重新通过并实际生效。

顺延候选若在 `max_rounds` 结束前仍未通过，会进入 `unresolved_deferred_cards`。

### 主动触发与响应触发

- 配方触发是轮次内广播，不因一张主动卡生效而对其他主动卡消失。
- 卡牌的 `emits` 会产生带唯一编号的响应令牌。响应卡生效时消费一个匹配令牌。
- 未消费令牌跨轮保留，最终进入 `unconsumed_response_triggers`。
- 若某响应令牌来源与当前轮某个主动触发来源同名，且该来源存在主动卡，则执行 `active_precedes_response`：主动侧优先，响应令牌在本轮被阻断并保持未消费。诊断输出 `response_mutex`。
- 顺延的响应卡会保留一个响应令牌；若最终仍未生效，该令牌以 `reserved_for_deferred_card` 状态进入未消费清单。

### 局部重推

修订文件格式：

```json
{
  "recipe_rounds": [
    {"round": 6, "triggers": ["r6_finish", "r6_aux"]}
  ],
  "card_priorities": [
    {"card_id": "C04", "priority": 62}
  ],
  "affected_round": 2
}
```

- `recipe_rounds` 替换指定轮次的触发来源。
- `card_priorities` 替换卡牌优先级。
- `affected_round` 可显式指定局部重推起点。
- 未显式指定时，程序从配方修订的最早轮次和优先级修订卡牌首次可能参与的轮次中取最早值。

局部重推使用修订前全量推演在受影响轮次开始前的完整快照，包括状态、标记账本、已生效历史、待顺延卡牌、响应令牌和令牌编号。随后与修订后的全量推演逐轮比较：

- 生效卡牌序列；
- 状态前值；
- 状态后值；
- 顺延记录；
- 最终阶段结论。

差异清单为空表示局部快照与全量重算一致。

## 输出结构

`run` 输出主体字段：

- `rounds`：每轮 `state_before`、`effective_cards`、`deferred_cards`、`deferred_revalidations`、`write_conflicts`、`state_changes`、`state_after`、`response`。
- `stage_assessment`：最终阶段、最高达成阶段、每阶段条件证据与 `proof_chain`。
- `unconsumed_response_triggers`：最终未消费或为顺延卡保留的响应令牌。
- `unresolved_deferred_cards`：最终未解决顺延卡。
- `diagnostics`：轮次数、生效卡数、顺延数与未消费令牌数。

`replay` 输出 `affected_round` 与 `local_replay.differences`。

`diagnose` 输出逐轮人读视图，包含：

- 生效卡牌、优先级、导入顺序、触发通道；
- 每张卡造成的温度与明度变化和截断；
- 同轮写冲突中间值；
- 顺延卡与失败字段路径；
- 重校验结论；
- 主动/响应互斥与令牌消费；
- 阶段达成证据与未消费响应触发。

## 业务错误码

校验失败时退出码为 `2`，输出 `ok=false`、错误数量、每条错误的业务码、卡牌编号和字段路径。示例：

- `ROAST_CARD_ID_DUPLICATE`
- `ROAST_CARD_PRIORITY_NOT_INTEGER`
- `ROAST_PREREQUISITES_MISSING`
- `ROAST_PREREQUISITE_FIELD_MISSING`
- `ROAST_CARD_REFERENCE_NOT_FOUND`
- `ROAST_EFFECT_TARGET_INVALID`
- `ROAST_RECIPE_ROUND_NOT_INTEGER`
- `ROAST_REVISION_ROUND_INVALID`

任一错误都会拒绝整份配置，不会进行部分推演。

## 文件结构

```text
roast_sim.py                 命令行入口
roast_sim/config.py          解析与业务校验
roast_sim/engine.py          逐轮推演、截断、顺延、响应与阶段证据
roast_sim/replay.py          修订应用和局部重推比对
roast_sim/generator.py       确定性样本与真值生成器
roast_sim/verify.py          真值核对
roast_sim/render.py          逐轮诊断文本视图
roast_sim/cli.py             命令行子命令
samples/fixed/               固定种子样本、真值与修订
tests/test_roast_sim.py      标准库 unittest 回归测试
```

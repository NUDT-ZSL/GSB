# 海港引航训练技能冷却复盘模拟器

本项目用纯 Python 标准库在本机读取演练配置、技能定义和两套规则版本，按回合序列推演每个单位的技能可释放性、冷却与充能状态，并对同回合争用、非法释放、规则版本差异和快照续推给出结构化结果。程序不访问网络。

## 快速开始

要求 Python 3.10 或更高版本。

```bash
# 校验配置
python3 simulator.py validate --scenario data/sample_scenario.json --rules data/rules_v1.json

# 推演旧版规则
python3 simulator.py simulate --scenario data/sample_scenario.json --rules data/rules_v1.json

# 并行推演两版并输出差异
python3 simulator.py compare --scenario data/sample_scenario.json \
  --rules-a data/rules_v1.json --rules-b data/rules_v2.json

# 诊断第 4 回合、引航员甲、航道管制的不可释放原因
python3 simulator.py diagnose --scenario data/sample_scenario.json \
  --rules data/rules_v1.json --turn 4 --unit pilot_alpha --skill channel_control

# 保存第 4 回合末快照，再从快照续推
python3 simulator.py snapshot --scenario data/sample_scenario.json \
  --rules data/rules_v1.json --turn 4 --out /tmp/turn4.json
python3 simulator.py resume --scenario data/sample_scenario.json \
  --rules data/rules_v1.json --snapshot /tmp/turn4.json

# 固定种子样本的逐回合期望值、差异表、非法条款与快照一致性自检
python3 simulator.py selftest

# 单元测试
python3 -m unittest discover -s tests -v
```

`python3 -m harbor_sim ...` 与 `python3 simulator.py ...` 等价。结果以 JSON 写入标准输出；指定 `--out` 时写入对应文件并向标准输出打印文件路径。

## 文件

- `data/sample_scenario.json`：固定种子 `20261206` 的演练单位、技能、回合、请求和内嵌期望值。
- `data/rules_v1.json`：旧版规则，充能层数恢复后立即计入可用层数。
- `data/rules_v2.json`：新版规则，恢复的充能层数在下回合初才计入可用层数。
- `tools/make_sample.py`：按固定种子重新生成样本及期望值。
- `harbor_sim/`：加载、校验、推演、裁决、对比、诊断、快照与自检实现。
- `tests/test_simulator.py`：标准库 `unittest` 验收测试。

重新生成样本：

```bash
python3 tools/make_sample.py --out /tmp/sample_scenario.json
```

## 演练配置

顶层字段：

```json
{
  "seed": 20261206,
  "scenario_id": "harbor-training",
  "units": [],
  "skills": [],
  "turns": [1, 2, 3],
  "requests": []
}
```

`turns` 也可写成 `[{"turn": 1}, {"turn": 2}]`；请求可放在各回合的 `requests` 中，也可放在顶层并附 `turn`。回合号必须唯一且严格递增。

单位与技能实例：

```json
{
  "units": [
    {
      "id": "pilot_alpha",
      "name": "引航员甲",
      "dispatch_slots": 1,
      "skills": [
        {"skill": "tug_assist", "current_charges": 2},
        {
          "skill": "pilot_ladder",
          "current_charges": 0,
          "charge_recovery": [2, 3, 4]
        }
      ]
    }
  ]
}
```

技能定义：

```json
{
  "id": "tug_assist",
  "name": "拖轮协助",
  "base_cooldown": 4,
  "max_charges": 2,
  "charge_based": true,
  "initial_charges": 2,
  "reduction_cap": 1,
  "priority": 80,
  "shared_group": "tug_window",
  "reduction_sources": [
    {
      "id": "escort_bonus",
      "source_unit": "pilot_bravo",
      "amount": 1,
      "duration_segments": 4,
      "start_turn": 1
    }
  ]
}
```

- `max_charges > 1` 时默认按充能类技能处理；也可显式设置 `charge_based`。一次性技能必须 `max_charges = 1` 且 `charge_based = false`。
- `charge_recovery` 为每个空缺充能层的独立剩余回合，长度为 `max_charges - current_charges - pending_charges`；缺省空缺层以 0 回合进度记录。
- `reduction_cap` 限制该技能所有生效缩减来源的叠加值。实际冷却为 `max(1, base_cooldown - min(来源总和, reduction_cap))`。
- `shared_group` 是单位内同回合争用的互斥组；共享组裁决以单位实例为作用域。
- `priority` 越大越优先。裁决不使用字典或映射遍历顺序；同组最高优先级相同、或调度窗口截断处优先级相同时返回 `E_CONFLICT`。

释放请求：

```json
{"turn": 1, "unit": "pilot_alpha", "skill": "tug_assist"}
```

## 推演语义

每回合按以下顺序处理：

1. 旧生效段数减一，到期效果撤销；本回合 `start_turn` 的缩减来源开始生效。
2. 新版规则先释放上回合末恢复的待用充能层。
3. 一次性技能剩余冷却减一；充能技能的每个恢复进度独立减一。完成的层数在旧版立即计入可用层数，在新版进入待用层，下回合初计入。
4. 生成回合初快照：逐单位 `available_skills`，以及每个技能的 `available`、剩余冷却、可用充能层、待用充能层和逐层恢复进度。
5. 只对“回合初已可释放”的请求参与争用。冷却未结束或无可用充能的请求立即拒绝，不占调度窗口。
6. 同一单位同一共享组的可释放请求按优先级选一个；再按单位 `dispatch_slots` 从各组胜者和其他请求中按优先级填槽。
7. 只有最终接受的无争用请求才改变冷却或扣除充能层；拒绝请求不改变任何状态。
8. 输出 `state_after`，供下一回合与快照使用。

因此，非法请求即使排在合法请求之前，也不会抢占本回合合法请求的调度窗口，也不会改变后续回合的冷却计时基线。

## 输出

`simulate` 每回合每个单位包含：

- `available_skills`：回合初可释放技能标识。
- `skills`：回合初逐技能状态，包括 `remaining_cooldown`、`charges`、`pending_charges`、`charge_recovery`、`effective_cooldown`、`reduction_total`、`reduction_applied`、`active_reductions`。
- `accepted_releases`：本回合接受并应用状态的释放。
- `rejected_requests`：逐条拒绝记录，含 `turn`、`unit`、`skill`、`reason`、`rule_clause`、`contest_object`、`preempted_by`、`priority_basis`。
- `adjudications`：与请求一一对应的裁决记录，接受和拒绝均列出。
- `state_after`：本回合结束后的技能状态。

`compare` 输出：

- `rows`：每个回合、单位、技能的完整双版本预算表。
- `differences`：仅保留有差异的行，含两版 `availability`、`remaining_cooldown`、`charges`、`released` 以及数值差。
- `versions`：两版配置标识、充能恢复策略和规则条款映射。
- `runs`：两版各自的完整推演。

## 诊断与快照

`diagnose` 返回指定回合/单位的不可释放技能，`state` 区分：

- `cooldown_not_ready`：一次性冷却尚未结束。
- `charge_not_ready`：没有可用充能层；新版中待用层尚未计入。
- `preempted`：回合初可释放，但被同组互斥或调度窗口抢占。

诊断同时给出剩余冷却、充能进度、抢占技能、争用对象、规则条款和优先级依据。

`snapshot` 输出 `version_id`、`charge_recovery_policy`、回合号、所有单位技能实例的冷却/充能/待用层、独立恢复进度和生效缩减效果。`resume` 从下回合继续推演，后续区间与完整推演逐项一致。版本标识、充能策略、单位/技能结构或状态非法时返回 `E_SNAPSHOT`。

## 错误码

- `E_SCHEMA`：配置错误。包含 `path` 字段路径；缩减来源引用未定义单位时同时包含 `source_unit`。
- `E_CONFLICT`：同优先级争用无法裁决。包含回合、单位、争用对象、争用双方、优先级和裁决依据。
- `E_SNAPSHOT`：快照格式、版本、回合或状态不可用于续推。
- `E_EXPECTED`：样本内嵌期望值缺失或结构不合法。

错误统一输出为：

```json
{"ok": false, "error": {"code": "E_SCHEMA", "message": "...", "path": "..."}}
```

## 样本覆盖

固定种子样本覆盖：

- 一次性冷却技能 `channel_control`、`engine_order`、`tug_standby`。
- 独立充能进度技能 `tug_assist`、`pilot_ladder`。
- 缩减来源叠加达到上限的回合（第 2 回合航道管制来源合计 3、上限 2）。
- 缩减效果生效与到期撤销。
- `tug_window` 共享组竞争和单位调度窗口竞争。
- 非法冷却请求与后续合法请求交错，验证非法请求不占窗口。
- 旧版立即恢复与新版下回合恢复的逐回合差异。
- 第 2、4、6 回合快照续推一致性及版本不匹配拒绝。

样本的 `expected` 块按版本、回合、单位保存逐技能期望值。`skills` 中每个技能值为
`[available, remaining_cooldown, charges, pending_charges, charge_recovery]`；
`rejected` 中每条为 `[skill, reason, rule_clause, contest_object, preempted_by]`。
`expected.differences`、`expected.illegal_requests` 和 `expected.snapshot_turns` 分别供差异表、
非法请求条款和快照续推复核。

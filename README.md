# 理赔单证内容路由内核

一个仅使用 Python 标准库实现的本地可核对路由系统。它把版本化规则文件解析成条件表达式树，对理赔单证流做唯一胜者裁决，保留逐规则审计轨迹，并提供内容分桶索引、SQLite 版本快照、版本切换路由差异、错误码统计与严格对账。

## 快速开始

环境要求：Python 3.10+，不需要安装任何第三方包。

```bash
python3 -m claim_router \
  --messages data/messages_seed20261129.json \
  --rules data/rules_v1.json \
  --queues data/queues.json \
  --db ./runtime/router.db \
  --output-dir ./runtime/out
```

切换到 v2 时复用同一个 SQLite 路径：

```bash
python3 -m claim_router \
  --messages data/messages_seed20261129.json \
  --rules data/rules_v2.json \
  --queues data/queues.json \
  --db ./runtime/router.db \
  --output-dir ./runtime/out-v2
```

用独立朴素匹配器复核结果、轨迹、摘要与版本差异：

```bash
python3 tools/verify_acceptance.py \
  --messages data/messages_seed20261129.json \
  --rules data/rules_v2.json \
  --old-rules data/rules_v1.json \
  --queues data/queues.json \
  --output-dir ./runtime/out-v2
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

重复运行同一组输入时，受管输出文件逐字节一致；输出目录中的这些文件会被原子覆盖，不会读取上一次结果。

## 项目结构

```text
claim_router/
  rules.py       条件 DSL、AST、规则校验、规则集摘要
  engine.py      消息校验、裁决、轨迹、内容索引、摘要、版本差异
  storage.py     SQLite 单行快照
  cli.py         命令行编排与输出
data/
  queues.json
  rules_v1.json
  rules_v2.json
  rules_v3.json
  messages_seed20261129.json
tests/test_router.py
tools/generate_samples.py
tools/verify_acceptance.py
```

`messages_seed20261129.json` 由固定种子 `20261129` 生成 60 条消息，其中前 20 条是明确的边界场景，覆盖医疗高额、医疗常规、车险重大、财产险、医院渠道、小额快速、兜底，以及版本差异的四类原因。

## 消息格式

消息流可以是 JSON 数组、包含 `messages` 数组的 JSON 对象或 JSON Lines。每条消息字段如下：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `document_id` | 非空字符串 | 单证编号 |
| `insurance_type` | 非空字符串 | 险种代码 |
| `claim_amount` | 非负整数 | 赔款金额，单位：分 |
| `accident_type` | 非空字符串 | 事故类型 |
| `channel` | 非空字符串 | 渠道标识 |
| `report_time` | ISO-8601 字符串 | 报案时间 |

也接受中文输入键名：`单证编号`、`险种代码`、`赔款金额`、`事故类型`、`渠道标识`、`报案时间`。

单条消息字段错误不会中断整批处理，并且该消息不会进入任何正常队列。错误码包括：

`MESSAGE_JSON_ERROR`、`MESSAGE_NOT_OBJECT`、`MISSING_FIELD`、`INVALID_FIELD_TYPE`、`EMPTY_FIELD`、`NEGATIVE_AMOUNT`、`INVALID_REPORT_TIME`。

## 规则格式

```json
{
  "version": "2026.11-v1",
  "effective_order": 1,
  "rules": [
    {
      "rule_id": "R_MED_HIGH",
      "priority": 100,
      "target_queue": "medical_review",
      "condition": "insurance_type == \"MEDICAL\" AND claim_amount >= 1000000",
      "enabled": true
    }
  ]
}
```

`enabled` 可省略，默认 `true`。目标队列必须存在于 `queues.json`，优先级必须是互不相同的正整数。条件支持：

- 比较：`==`、`!=`、`>`、`>=`、`<`、`<=`
- 区间：`claim_amount BETWEEN 100000 AND 999999`
- 枚举：`channel IN ["ONLINE", "MOBILE"]`、`insurance_type NOT IN ["AUTO"]`
- 逻辑：`AND`、`OR`、`NOT`、括号；也接受 `&&`、`||`、`!`
- 字段：`document_id`、`insurance_type`、`claim_amount`、`accident_type`、`channel`、`report_time`
- 中文字段别名同样可用于条件文本

规则校验失败时，`rule_validation.json` 输出规则集版本和全部错误条目，进程退出码为 `2`，不会生成路由结果。关键错误分类为：

| category | 含义 |
| --- | --- |
| `syntax_error` | 条件语法错误 |
| `unknown_field` | 条件引用未知字段 |
| `unknown_queue` | 目标队列不在队列清单 |
| `duplicate_priority` | 优先级重复 |
| `invalid_priority` | 优先级不是正整数 |
| `condition_type_error` | 条件字面量类型或时间格式错误 |

队列清单格式：

```json
{
  "fallback_queue": "manual_exception",
  "queues": [
    {"name": "approval", "description": "常规审批"},
    {"name": "manual_exception", "description": "兜底"}
  ]
}
```

## 裁决与轨迹

候选规则按 `priority` 降序、`rule_id` 升序排列；第一条条件为真的规则是唯一胜出者。所有消息都会执行完整规则求值以形成审计轨迹，但只会有一个 `selected` 步骤。无规则命中时输出兜底队列，并标记 `unmatched: true`。

`match_traces.json` 中每条消息包含：

- 按裁决顺序排列的每条规则、优先级、条件文本、条件真假、叶子字段检查
- 胜出规则，或兜底结论
- `basis_chain`：胜出规则相对之前被拒规则、之后被跳过规则的依据
- 每个非胜出步骤的拒绝原因；错误消息的轨迹为空且与错误结果一一对应

## 内容索引

系统从规则的 AST 推导险种、金额区间和渠道约束，将规则保守地放入金额分桶。金额分桶边界为：

`0–99999`、`100000–499999`、`500000–999999`、`1000000–4999999`、`5000000–9999999`、`10000000+` 分。

`content_index.json` 展示分桶与规则放置。每条消息同时走索引路径和全量规则路径；`index_consistency.json` 给出比对结果。若不一致，会列出消息标识、全量路径裁决和索引路径裁决，进程退出码为 `4`。

## SQLite 版本快照

数据库只有一张当前快照表 `rule_snapshot`，主键固定为 `1`：

```sql
version, digest, effective_order, content_json,
activation_kind, previous_content_json
```

启动时对规则集版本、规则内容 SHA-256 摘要和生效顺序做比较。变化时使用 `DELETE` + `INSERT` 整体替换当前快照，同时保留上一版快照内容用于重放差异。相同输入重复运行时不会产生时间戳或漂移字段。

`version_diff.json` 逐条输出 `message_index`、`document_id`、`old_queue`、`new_queue`、`change_reason` 与规则依据。基础原因码包括：

| change_reason | 含义 |
| --- | --- |
| `RULE_INVALIDATED` | 旧胜出规则被删除或停用 |
| `CONDITION_NOT_MET` | 旧胜出规则的当前条件不再满足 |
| `PRIORITY_CHANGED` | 相关规则优先级改变裁决顺序 |
| `NEW_RULE_MATCHED` | 新规则或此前未命中的规则成为胜出者 |

另外支持 `TARGET_QUEUE_CHANGED` 和 `RULE_CONDITION_CHANGED`，避免把目标队列变更或条件变更误报为优先级变更。

## 输出文件

| 文件 | 内容 |
| --- | --- |
| `rule_validation.json` | 规则集版本、摘要、校验结果与全部错误 |
| `compiled_rules.json` | 规则 AST、裁决位置与目标队列 |
| `route_results.json` | 逐条消息的胜出规则、目标队列、错误 |
| `match_traces.json` | 逐规则求值轨迹与依据链 |
| `content_index.json` | 险种/金额/渠道分桶索引 |
| `index_consistency.json` | 索引路径与全量路径逐条一致性 |
| `routing_errors.json` | 错误消息清单 |
| `error_summary.json` | 按业务错误码统计受影响消息与出现次数 |
| `route_summary.json` | 目标队列 × 险种条数、金额合计、未命中数与对账结果 |
| `version_diff.json` | 新旧版本逐条路由差异与原因 |
| `snapshot.json` | 当前快照元数据 |
| `run_manifest.json` | 运行状态、输入摘要、计数与输出清单 |

`route_summary.json` 的金额字段为整数分，且会再从逐条结果独立聚合一次进行对账；任何分组条数、金额或未命中数不一致都将 `reconciliation.valid` 设为 `false`，进程退出码为 `5`。

## 退出码

- `0`：完整成功，索引一致且摘要对账有效
- `1`：环境或未预期错误
- `2`：规则校验失败、输入文件错误或快照错误
- `4`：索引路径与全量路径不一致
- `5`：摘要对账失败

# 数字出版内容分发协调服务

一个仅使用 Python 3 标准库实现的本地确定性服务。它读取固定种子生成的出版物目录、分发任务流、渠道响应事件与编辑调整指令，维护逐章节逐渠道的协调状态，并输出状态迁移、补偿、幂等、增量续算、快照恢复、全量重放和对账结果。

不依赖外部服务、网络、数据库或第三方包。

## 快速开始

```bash
# 重新生成固定种子样本，并完成全部分发推演与验收输出
python3 main.py

# 只生成样本
python3 main.py generate --seed 20261130 --data-dir data/sample

# 读取已有输入并运行
python3 main.py run \
  --input data/sample \
  --output-dir artifacts/run \
  --snapshot-dir artifacts/snapshots

# 核对已有运行结果
python3 main.py verify --output-dir artifacts/run
python3 tools/verify_acceptance.py \
  --data-dir data/sample \
  --output-dir artifacts/run \
  --snapshot-dir artifacts/snapshots

# 单元测试
python3 -m unittest discover -s tests -v
```

无参数运行默认执行 `all`：用种子 `20261130` 重写 `data/sample/`，运行后写入 `artifacts/run/`，版本化快照写入 `artifacts/snapshots/`。

## 项目结构

```text
main.py                         命令行入口
content_distribution/
  models.py                     输入别名归一、目录与事件模型
  engine.py                     状态机、去重、补偿、增量续算
  snapshots.py                  原子版本化 JSON 快照
  pipeline.py                   双路径编排、恢复核对、对账与输出
  generator.py                  固定种子样本生成器
  cli.py                        generate / run / all / verify
tests/test_coordinator.py       端到端与边界测试
tools/verify_acceptance.py      独立结果验收器
data/sample/                    固定种子输入
artifacts/run/                  结果文件
artifacts/snapshots/            snapshot-vNNNNNN.json 与 latest.json
```

## 输入格式

输入既可以是单个 JSON 文件，也可以是目录中的以下文件：

- `channels.json`：渠道能力、重试上限、重试间隔、超时阈值与替代渠道。
- `publications.json`：出版物与章节、格式、币种、定价、发布时间、地域和目标渠道。
- `tasks.json`：按逻辑时刻排列的分发任务，内含 `request_id`。
- `responses.json`：渠道受理、发布、拒绝和超时回执。
- `adjustments.json`：运营追加渠道、移除渠道、撤回渠道或替换目标集合。

目录中的文件也支持 JSON Lines。加载器接受常见中英文字段别名，例如：

| 规范字段 | 可接受别名 |
| --- | --- |
| `publication_id` | `pub_id`、`book_id`、`publication`、`出版物标识` |
| `chapter_no` | `chapter_index`、`seq`、`chapter_seq`、`章节序号` |
| `channel_id` | `channel`、`channels`、`渠道标识` |
| `at` | `logical_time`、`time`、`tick`、`逻辑时刻` |
| `content_format` | `format`、`file_format`、`格式` |
| `target_channels` | `targets`、`channels`、`目标渠道` |
| `kind` | `type`、`status`、`event_type`、`调整类型` |

每次改名、价格对象展平或字段映射都会写入 `field_normalization_differences.json`，并保留来源文件、对象标识、源字段与规范字段。

统一协调键为：

```text
publication_id#C{chapter_no:03d}@channel_id
```

例如 `PUB-EBOOK-001#C002@EBOOK_STORE`。

## 状态机

状态取值：

| 状态 | 含义 |
| --- | --- |
| `pending` | 待分发 |
| `requested` | 已请求 |
| `accepted` | 已受理 |
| `published` | 已发布 |
| `rejected` | 已拒绝 |
| `timed_out` | 已超时 |
| `withdrawn` | 已撤回 |

主要迁移：

```text
pending --task--> requested
requested --accepted--> accepted
accepted --published--> published
requested|accepted --rejected--> rejected
requested|accepted --timed_out--> timed_out
rejected|timed_out --retry compensation--> requested
pending|requested|accepted|rejected|timed_out --withdraw--> withdrawn
```

每次迁移都写入 `state_transitions.json`，包含逻辑时刻、`event_id`、回执标识、迁移前后状态、依据原因，以及未生效事件的忽略原因。`published` 是不可逆终态：重复发布、迟到拒绝/超时和已发布渠道撤回都不会回退已发布状态；不可撤回时记录 `PUBLISHED_CHANNEL_IS_IMMUTABLE`。

## 幂等、补偿与调整

**回执去重**：渠道事件以 `(request_id, response_kind)` 为幂等键。一次请求可能有“受理”和“发布”两个不同阶段的确认，因此必须保留同一 `request_id` 下的不同响应类型；同一请求、同一响应类型的重复回执整条丢弃。示例样本覆盖重复受理和重复发布，输出去重前后计数、唯一回执、保留确认清单，并逐对验证已发布状态未改变。

**补偿**：超时或拒绝后按渠道声明处理。

1. `retry_count < max_retries` 时，以 `request_id-Rn` 发起同渠道重试。
2. 重试次数达到上限后，按声明顺序选择第一个能力兼容、尚未在目标集合中的替代渠道，以 `request_id-ALT-channel` 发起请求。
3. 无可用替代渠道时记录 `exhausted`，源渠道保持拒绝或超时终态。

输出包含全部补偿动作、策略分布、每个渠道及章节-渠道对的重试上限遵守情况，以及补偿后的源渠道和替代渠道最终状态。

**编辑调整**：章节依赖通过 `depends_on_chapters` 传递闭包；渠道依赖通过 `alternate_channels` 求闭包。调整只重算受影响章节与渠道闭包，输出依赖闭包、受影响对、实际重算对、调整前后差异和增量最终视图。未受影响状态在调整前后的摘要必须相同，报告中的 `unaffected_unchanged` 用于证明没有全量误重算。

## 快照、重放与对账

运行会在约 50% 已处理事件处保存 `snapshot-v000001.json`，完成未中断续算后保存 `v000002`，再从 `v000001` 恢复并继续到结束保存 `v000003`。每个快照包含协调对状态、去重集合、未处理事件堆、计数器和动作历史。

- 快照使用内容 SHA-256 摘要校验，损坏时加载失败。
- `recovery_check` 比较中断点内存状态与重新加载状态。
- `resume_check` 比较未中断结果与恢复续算结果。
- `latest_snapshot_reload` 再加载最近快照与最终状态核对。
- 所有差异逐对输出，并给出 `first_inconsistency`。

全量重放使用新的协调器从逻辑时刻零开始处理完整事件流，不读取增量缓存或快照。其最终状态作为 `full_replay_comparison.json` 的基准，与增量路径逐字段比较；差异类型包括缺失对、目标标记、状态、请求标识、尝试数、重试数、拒绝原因和发布回执差异。

`channel_reconciliation.json` 按渠道汇总：

- 当前发布成功数；
- 超时事件数与最终超时数；
- 拒绝事件数及拒绝原因分布；
- 撤回数；
- 当前状态计数。

随后核对渠道分组合计、状态计数和发布/撤回明细是否守恒。`hung_tasks.json` 列出未分发、等待回执、已受理未发布和能力阻断的悬挂项；`coverage_check.json` 逐章节核对“已发布渠道集合 ⊆ 当前目标渠道集合”，并单独列出缺失目标。

## 输出文件

| 文件 | 内容 |
| --- | --- |
| `normalized_input.json` | 统一模型、来源摘要与输入校验错误 |
| `initial_target_channels.json` | 初始章节目标与章节-渠道对 |
| `channel_capability_constraints.json` | 格式、地域、币种、价格区间与发布时间窗约束 |
| `field_normalization_differences.json` | 字段归一差异 |
| `state_transitions.json` | 完整状态迁移与依据事件 |
| `final_states.json` | 最终逐章节-渠道状态 |
| `compensation_actions.json` | 重试、替代与耗尽动作 |
| `retry_limit_compliance.json` | 渠道级与对级重试上限核对 |
| `idempotency_report.json` | 去重前后计数、唯一回执与保留确认 |
| `adjustment_incremental_report.json` | 依赖闭包、增量差异与最终视图 |
| `snapshot_recovery_report.json` | 恢复一致性、续算一致性与首项差异 |
| `full_replay_comparison.json` | 全量基准与增量结果逐项比对 |
| `channel_reconciliation.json` | 渠道对账和守恒检查 |
| `hung_tasks.json` | 悬挂任务清单 |
| `coverage_check.json` | 发布集合与目标集合包含关系 |
| `acceptance.json` | 验收项汇总 |
| `run_manifest.json` | 输入摘要、计数、输出清单与退出码 |

## 确定性样本与实测结果

固定种子 `20261130` 生成 4 部出版物、11 个章节、7 个渠道、27 个初始任务、55 条渠道回执和 6 次编辑调整。样本包含：

- 电子书、有声书与章节连载；
- 格式不兼容导致的能力阻断；
- 明确拒绝、重试后发布、连续超时后替代渠道；
- 重试耗尽；
- 重复受理与重复发布回执；
- 渠道追加、移除、替换，以及章节依赖闭包；
- 已发布渠道撤回不可逆场景；
- 未分发、等待回执、已受理未发布和能力阻断悬挂项。

当前仓库内结果：

```text
协调对：30
状态迁移：94
补偿动作：14（retry=9, alternate=2, exhausted=3）
回执去重：55 -> 47，重复 8
发布成功：14
撤回终态：3
悬挂任务：7
增量重算对次：20
增量 vs 全量差异：0
快照恢复首项差异：无
发布集合包含检查：通过
验收总结：PASS
```

同一输入、同一参数在同一输出目录重复运行时，受管 JSON 输出逐字节一致。

## 退出码

- `0`：运行完成且全部验收项通过。
- `2`：输入 JSON、字段或配置校验失败。
- `5`：存在对账、重放、幂等、恢复、重试或集合包含验收失败。

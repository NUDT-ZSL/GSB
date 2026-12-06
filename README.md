域名解析团队在更新解析服务端点时采用分批滚动发布：每批新建实例后需通过就绪探测才允许接入流量，探测失败的批次可能仍有请求被路由到未就绪实例，进而触发解析错误类告警。发布过程中实例的创建、就绪、终止与批次推进记录和告警记录分别落在两条事件流里，管理员手头只有批次事件、告警事件及实例到批次的归属映射，无法判断某条告警是否由该批次的就绪门控失败引起，也难以决定继续推进、保持观察还是回滚。团队需要在本地可反复运行的一套工具中完成事件装载、批次归属、告警关联、因果判定与批次裁决，并把关联结论与裁决依据留存下来供发布复盘使用。

任务环境与准备：
准备 Python 3 运行环境，仅使用语言标准库实现事件装载、关联判定、裁决与文件持久化，不安装第三方包。
在本地工作目录中按固定种子运行确定性样本生成器，产出批次事件、告警事件与实例归属映射文件，作为装载与关联的输入。
通过命令行在 WSL Ubuntu 上执行内核入口，读取生成样本并写出关联对、因果链、批次裁决与持久化记录，供后续复盘查询。

业务要求：
1. 实现发布批次事件与告警事件的装载：读取批次事件流（批次号、实例标识、事件类型为创建/就绪/探测失败/终止、逻辑时刻）与告警事件流（告警标识、服务端点、严重级别、触发与恢复时刻），校验批次号非空、事件类型在允许集合内、告警端点能在批次归属映射中找到，把每条违规输出为带批次号或告警标识及字段路径的装载错误，合法事件按逻辑时刻稳定排序。
2. 依据发布事件流为每个批次计算其管辖实例集合：实例归属批次取创建事件所在批次，就绪与探测失败事件必须落在该批次起止时刻之间，终止事件之后的事件不计入该批次的活跃实例；对未找到创建事件、终止早于就绪、跨批次重复就绪的异常实例输出归属冲突记录并排除出后续关联。
3. 将告警按实例归属与时间邻近关联到批次：仅当告警触发时刻处于某实例在该批次的活跃区间内或其后紧邻的判定余量内才建立关联，同一告警可关联到多个批次时保留关联对并标注为跨批次同时告警，为每对输出实例、时间距与参与实例数合成的关联强度，并说明强度各分项的取值。
4. 结合就绪探测失败记录与告警类型判定门控失败是否导致该告警：若同一实例在告警触发前存在探测失败且告警类型属于解析错误类且该实例在被判定阶段仍被分配到流量，则输出因果链并给出由时间先后、探测失败次数与告警级别构成的置信度；存在探测失败但告警先于失败发生的关联必须标为不成立并说明时序理由。
5. 对每个批次汇总就绪门控结果与关联告警，输出继续推进、保持观察或回滚的裁决及依据列表：存在成立的因果链则倾向回滚，仅存在跨批次同时告警而无因果链则保持观察，无任何关联且就绪全部通过才允许推进；裁决需列出具体参与判定的告警标识与探测失败事件序号。
6. 在同一批次服务发生多次滚动发布时做批次级一致性核验，按批次序号对齐各次发布的门控结果与关联告警，输出首个出现门控失败告警关联差异的批次及差异来源（关联对增删、因果判定翻转或裁决变化），并保证单次发布内部关联对与裁决字段的稳定输出。
7. 内置按固定种子生成的确定性样本构造能力：产出批次事件、告警事件与实例归属映射，其中内嵌已知的探测失败引告警、告警先于就绪、跨批次同时告警三类因果真值，同一份种子与参数重复生成的输入逐字节相同，供管理员在无真实解析服务流量时复现装载、关联与裁决。
8. 把批次归属结果、关联对、因果链与逐批次裁决依据持久化到本地文件，按发布批次号与时间组织记录，使管理员可在后续复盘中回看某次回滚所依据的告警与探测记录，同一批次再次提交时以版本区分新旧记录，避免回看拿到被覆盖的旧裁决。

验收：
以生成器内嵌因果真值核对批次关联与门控失败判定，用三类构造样本检查裁决分支，并验证多次发布的一致性差异批次与持久化记录可回看。

---

## 本地实现与复现方式

上述需求已实现为仅依赖 Python 标准库的命令行工具，当前环境使用 Python 3.14 验证；建议 WSL Ubuntu 使用 Python 3.10 及以上版本。

### 目录结构

- `main.py:1`：命令行内核入口。
- `dns_rollout/generator.py:1`：固定种子确定性样本生成器与内嵌真值。
- `dns_rollout/loader.py:1`：三类输入装载、字段级校验、错误收集与稳定排序。
- `dns_rollout/analyzer.py:1`：批次归属、关联强度、因果置信度和批次裁决。
- `dns_rollout/consistency.py:1`：多次发布按批次序号对齐与差异来源识别。
- `dns_rollout/persistence.py:1`：版本化复盘存储与回放读取。
- `dns_rollout/truth.py:1`：生成器内嵌真值自动核对。
- `tests/test_pipeline.py:1`：端到端验收测试，包含逐字节复现、三类真值、版本保留和 CLI。
- `scripts/acceptance_check.sh:1`：一键验收脚本。

### 常用命令

```bash
# 1. 生成固定种子样本；相同 seed/parameters 重复生成的文件逐字节相同
python3 main.py generate --out data/sample --seed 20261207 --releases 2

# 2. 装载、关联、因果判定、裁决，并写入 output/latest 与 review_store
python3 main.py analyze --input data/sample --output output/latest --store review_store

# 3. 只核对内嵌真值（不写复盘存储）
python3 main.py verify --input data/sample --output output/verify --no-persist

# 4. 运行自动化验收测试
python3 -m unittest discover -s tests -v

# 5. 查看某次回滚批次的版本历史与依据
python3 main.py history --store review_store --service dns-resolution --batch B01 --release R1
python3 main.py replay --store review_store --service dns-resolution --batch B01 --release R1
python3 main.py replay --store review_store --service dns-resolution --batch B01 --release R1 --version v001

# 6. 从版本化存储读取各次发布并做一致性核验
python3 main.py consistency --store review_store --service dns-resolution

# 或执行完整一键验收流程
bash scripts/acceptance_check.sh
```

### 输入契约

默认读取 `data/sample/` 下的三个 JSONL 文件，每行一个 JSON 对象：

- `batch_events.jsonl`：`event_id`、`release_id`、`batch_id`、`instance_id`、`event_type`、`logical_time`；`event_type` 允许 `created`、`ready`、`probe_failed`、`terminated`，也兼容中文事件名。
- `alerts.jsonl`：`alert_id`、`release_id`、`endpoint`、`severity`、`alert_type`、`category`、`trigger_time`、`recover_time`。解析错误类通过 `category=resolution_error` 或 `alert_type` 中的 `dns_resolution_error`、`dns_timeout`、`解析错误` 等标记识别。
- `instance_mapping.jsonl`：`mapping_id`、`release_id`、`batch_id`、`batch_seq`、`instance_id`、`endpoint`、`traffic_state`。

`release_id` 用于区分同一服务的多次滚动发布；缺失时按 `default` 处理。装载错误写入 `output/latest/load_errors.jsonl`，每条包含 `batch_id` 或 `alert_id`、`field_path`、`code`、来源文件和行号。合法批次事件按 `logical_time` 稳定排序，并赋予全局 `sequence` 作为探测失败事件序号。

### 判定口径

- 归属批次取最早 `created` 事件所在批次；实例活跃区间为 `[created_time, terminated_time]`，无终止事件时右端开放。
- `ready`/`probe_failed` 必须位于实例生命周期和批次起止窗口内；无创建事件、终止早于就绪、同一实例跨批次重复就绪会生成 `attribution_conflicts.jsonl` 并排除出后续关联。
- 告警触发时刻位于活跃区间内时 `time_distance_seconds=0`；位于终止后 `--grace-seconds` 余量内时，时间距为 `trigger_time - terminated_time`；更早于创建或超出余量不建立关联。
- 关联强度：`strength = 100 * time_score * instance_count_score`，其中 `time_score = 1 - distance/grace`（距离为 0 时为 1），`instance_count_score = 1/sqrt(participating_instance_count)`。每条关联对的 `strength_components` 记录所有分项取值和解释。
- 因果成立条件：同一实例在告警前有探测失败、告警属于解析错误类、告警时实例仍在活跃映射区间且 `traffic_state=active`。置信度为 `100 * (0.45*time_score + 0.25*failure_count_score + 0.30*severity_score)`；`time_score` 综合时序先后和最近失败近因，失败次数得分 `min(1, 0.6+0.2*n)`，严重级别 `critical/high/warning/info` 分别为 `1.0/0.8/0.6/0.4`。
- 裁决优先级：存在 `established` 因果链 -> `rollback`（回滚）；否则存在跨批次同时告警 -> `hold`（保持观察）；否则存在关联但因果不成立或存在归属冲突/门控未通过 -> `hold`；无任何关联且全部管辖实例就绪 -> `proceed`（继续推进）。
- 一致性核验按 `batch_seq`（或 `batch_id`）对齐 `R1/R2`，比较门控状态、探测失败序号、关联对语义键、因果状态和裁决；差异来源包括 `association_added`、`association_removed`、`causal_flip`、`decision_change`、`gate_result_change`。

### 输出与复盘存储

`output/latest/` 写出：

- `load_errors.jsonl`：字段级装载错误。
- `batch_attribution.json`：批次、管辖实例、活跃区间、就绪/探测记录和归属冲突。
- `attribution_conflicts.jsonl`：异常实例冲突记录。
- `associations.jsonl`：告警-批次-实例关联对、时间距、参与实例数和强度分项。
- `causal_chains.jsonl`：成立因果链或不成立判定、时序证据和置信度。
- `batch_decisions.json`：逐批次裁决、原因列表和结构化依据。
- `consistency.json`：多次发布一致性差异和首个门控失败告警关联差异。
- `truth_check.json`：生成器内嵌真值核对结果。

复盘存储按 `review_store/<service>/batches/<batch_id>/releases/<release_id>/submission-<UTC时间>__<run_id>__v<版本号>/` 组织；每个版本目录包含该批次当时的裁决、归属、关联对、因果链、冲突和清单。`history.jsonl` 追加版本索引，`latest.json` 只指向最新版本，旧版本目录不会被覆盖。自动化测试会构造“删除 R1/B01 原因告警后再次提交”的场景，验证 `v001` 仍保留 `rollback`，最新版本变为 `hold`。

### 默认样本验收结果

默认种子 `20261207`、两轮发布的样本包含 68 条批次事件、7 条告警、20 条映射；其中 6 条输入违规和 6 条归属冲突记录被正确识别。当前实现的自动核对结果为 `7/7` 通过，关键真值如下：

- `AL-R1-CAUSE` -> `R1/B01`、实例 `r1-b01-cause`：两次告警前探测失败，最近失败早告警 3 个逻辑时刻；因果 `established`，置信度 `99.44`，裁决 `rollback`，证据序号为探测事件 `4,5`。
- `AL-R1-TIMING` -> `R1/B02`：告警在时刻 5，探测失败在时刻 12、就绪在时刻 20；因果判定 `not_established/PROBE_FAILURE_AFTER_ALERT`，裁决 `hold`。
- `AL-R1-CROSS` -> 同时关联 `R1/B03` 与 `R1/B04` 的两个实例：两条关联对均标记跨批次，`participating_instance_count=2`，强度均为 `70.71`，两批裁决均为 `hold`。
- `R1/B05` 全部实例就绪且无告警：裁决 `proceed`。
- 两轮发布首个门控失败告警关联差异为 `B01 #seq1`（`R1 -> R2`），来源包含 `causal_flip`、`decision_change`、`gate_result_change`；R1 为 `established/rollback`，R2 因探测失败移到告警之后变为 `not_established/hold`。

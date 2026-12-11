# 手语教学放量裁决内核

本仓库提供一套完全本地、可重复运行的动作评分模型灰度裁决工具。它把请求流、版本清单、切流配置和进程内存上限合成为逐请求回执、逐逻辑时刻驻留账本、阶段比例报告与回退记录，并写入 SQLite 供教师异议复核和跨课间复盘。

实现只依赖 Python 3 标准库；`sqlite3` 用于审计库。输入规模按 2 万至 20 万请求设计，处理过程不使用无界队列，也不拒绝可受理请求。

## 快速开始

```bash
# 1. 生成一套可重复的演示输入（也可直接使用业务方文件）
python3 tools/generate_demo.py --out /tmp/rollout-demo --requests 30000

# 2. 自动发现 requests.jsonl、versions.json、config.json 并运行
python3 main.py run --input-dir /tmp/rollout-demo \
  --db /tmp/rollout-demo/audit.sqlite3 \
  --summary /tmp/rollout-demo/summary.json

# 3. 重新计算硬性不变量
python3 main.py validate --db /tmp/rollout-demo/audit.sqlite3
```

也支持显式文件、位置参数和单文件 bundle：

```bash
python3 main.py run --requests req.jsonl --versions versions.json --config config.json
python3 main.py run req.jsonl versions.json config.json
python3 main.py run --bundle input.json
```

若输入文件就在当前目录，直接运行 `python3 main.py` 会按文件名与内容自动发现并执行。

`run` 默认写 `adjudication.sqlite3` 和 `adjudication_summary.json`。默认 `run_id` 是输入内容的稳定哈希；相同输入重复执行会替换同一 `run_id` 的记录，不同课间会保留在同一个库中。使用 `--append` 可显式保持其他运行记录，使用 `--fresh` 可先删除库。

## 输入契约

读取器兼容 JSON、JSONL、NDJSON、CSV，以及中英文字段别名。字段名大小写、空格、下划线、连字符和冒号会被归一化。比例字段支持百分比字符串，内存字段支持 `MiB`、`MB`、`GiB`、`bytes` 等后缀；无单位内存按 MiB 解释。

### 请求流

每条请求至少包含：

```json
{"request_id":"req-1","arrival_tick":12,"class_id":"class-03",
 "video_duration":48,"priority":2}
```

常用别名包括 `id`/`请求标识`、`tick`/`逻辑到达时刻`、`class`/`班级`、`duration`/`视频时长`、`priority`/`优先级`。可选 `requested_version`/`version` 用于校验显式版本引用；未知别名会得到 `unknown_requested_version` 失败类别。缺失请求号、非法时刻或非法时长同样产生带原因的失败回执。

### 版本清单

```json
{
  "versions": [
    {"version_id":"legacy","peak_memory_mib":280,"init_ticks":0,
     "aliases":["old","Handsign-V1"]},
    {"version_id":"candidate","peak_memory_mib":420,"init_ticks":4,
     "aliases":["new","Handsign-V2"]}
  ]
}
```

`aliases` 大小写无关。也支持 `peak_memory_bytes`、`memory_mb`、`单次评分峰值内存占用`、`初始化占用逻辑时刻数`、`版本别名` 等字段。

### 切流配置

```json
{
  "memory_limit_mib": 700,
  "initial_version": "legacy",
  "average_rate": 40,
  "phases": [
    {"phase_id":"baseline","start_tick":0,"end_tick":80,
     "target_ratios":{"legacy":1.0}},
    {"phase_id":"canary","start_tick":80,"end_tick":190,
     "window_end":88,"target_ratios":{"legacy":0.8,"candidate":0.2}}
  ],
  "rollbacks": [
    {"rollback_id":"rb-1","effective_tick":160,
     "target_version":"legacy","source_versions":["candidate"]}
  ]
}
```

阶段也可以使用 `targets`/`目标比例`/`版本比例`、`window_ticks`/`切换窗口时长`、`window_range`/`切换窗口起止`、`tick_range`/`阶段起止逻辑时刻`。比例会先按权重归一化，因此 `0.8/0.2`、`80/20` 和 `80%/20%` 等价。

班级级比例可用 `class_targets`/`class_ratios`/`班级目标比例`：

```json
"class_targets": {
  "class-01": {"candidate": 0.7, "legacy": 0.3},
  "class-02": "legacy"
}
```

未声明的班级在存在全局比例时使用全局比例；只声明班级比例时，未声明班级会得到确定性的等权后备，并在输出中标记 `undeclared_class_equal_split`。

进程内存上限也可以独立文件给出，例如 `{"memory_limit_mib":700}`，运行时用 `--memory` 指定。

## 裁决语义

### 事件顺序

同一逻辑时刻按以下顺序结算：

1. 启动所有在该时刻开始的阶段；
2. 生效所有到期回退；
3. 提升初始化完成的版本并重算驻留集；
4. 写该时刻驻留快照和内存取舍记录；
5. 按优先级降序、输入序升序处理该时刻请求。

阶段区间为 `[start_tick, end_tick)`。请求恰在阶段边界到达时进入下一阶段；恰在窗口结束时刻到达时按窗口后新请求处理。回退优先于窗口 pin：回退生效时刻起的新请求必须进入回退目标版本。

### 切换窗口

窗口为 `[window_start, window_end)`。窗口开启时冻结当时的已就绪驻留版本集合，窗口内每个班级按前一阶段的比例确定一个 pin 版本；该班级窗口内请求全部使用 pin 版本，绝不使用窗口内新装载版本。窗口关闭后的新请求才进入当前阶段配额。

窗口请求数和窗口后请求数分别写入 `phase_history`。窗口内若有任何非回退请求被分到窗口开启集合之外，`window_deflection_count` 会非零；实现保证该计数为 0。阶段记录同时分开 `entry_claimed`（是否从上一阶段获准进入）、`progression_claimed` 与 `stable_after_stage`（本阶段是否稳定到可推进下一阶段），被标出的阶段不会声称稳定推进。

### 比例分配

窗口后请求使用最大欠额配额：

```text
下一次期望数 = 目标比例 × (已分配总数 + 1)
选择 期望数 - 已分配数 最大的可用版本
```

配额键为 `(阶段, 班级)`，因此全局比例和班级比例都会在阶段内收敛。对于可驻留的完整目标集合，20 万请求规模下阶段累计比例可做到远小于 2 个百分点的偏差；请求量不足或版本不可驻留时，阶段会被明确标记。

### 驻留内存与取舍

只有已经完成初始化、处于可评分状态的版本才计入声明的“单次评分峰值内存”；`init_ticks` 是装载时间，不是额外内存声明。账本中 `loading_versions` 单独列出初始化中的版本，`resident_versions` 才是内存账本口径。

每个阶段开始时，在目标版本集合的所有子集中选择一个满足内存上限的确定集合，选择顺序为：

1. 最大化目标权重覆盖；
2. 保留原本已驻留的版本；
3. 版本数更少；
4. 版本标识字典序。

若目标集合不能同时驻留，`memory_decisions` 每个压力时刻都记录 `required_versions`、`required_memory_mib`、`kept_versions`、`dropped_versions`、`decision_reason` 和 `basis`。`summary.memory_abandonment` 按阶段汇总放弃了什么。驻留集任何时刻都不超过上限，`memory_over_limit_ticks` 应为 0。

若新目标尚未完成初始化，旧驻留集暂时作为有界后备继续服务；不会创建无界等待队列。若连一个可驻留模型都不存在，请求立即得到 `no_resident_model` 失败回执。

### 回退

带 `effective_tick` 的回退视为已裁决的调度事件，在该时刻生效；只有 `triggered:false` 会跳过。没有显式时刻时，可用 `check_tick` 加条件表达式，例如：

```json
{"check_tick":120,"condition":"failure_rate > 0.05",
 "target_version":"legacy"}
```

支持指标包括 `failure_rate`、`memory_pressure_ticks`、`phase_deviation_pp`、`window_deflection_count`、`phase_stable` 等。自然语言条件不会覆盖显式 `effective_tick`，会保留在回退记录中作为审计说明。

回退生效后，新请求只分到目标版本；目标版本若仍在初始化，请求立即以 `rollback_target_initializing` 失败而不是排队。回退前的成功回执不会被改写，`record_version`、`score_version`、`model_version_used` 始终同一版本。`rollback_residual_count`、`rollback_assignment_mismatch_count` 和结果/版本冲突计数预期均为 0。

## 查询

```bash
# 教师异议：某请求的版本与失败类别
python3 main.py request req-00001234 --db audit.sqlite3

# 工程师复盘：阶段目标、实际比例、偏差、是否标记、是否被允许推进
python3 main.py phases --db audit.sqlite3

# 某次回退的原因、生效时刻、目标版本、残留与失败类别
python3 main.py rollbacks --db audit.sqlite3

# 某逻辑时刻的驻留版本、内存、最近内存取舍
python3 main.py ledger 560 --db audit.sqlite3

# 全部或指定原因类别的失败回执
python3 main.py failures --reason rollback_target_initializing --db audit.sqlite3

# 跨课间查看保留的运行
python3 main.py runs --db audit.sqlite3

# 指定历史 run_id 回看
python3 main.py phases --run-id run_abcd1234 --db audit.sqlite3
```

所有查询只读本地 SQLite，可反复执行且不改变账目。

## SQLite 表

- `requests`：逐请求时刻、班级、优先级、阶段、窗口集合、归属原因、记录版本、实际评分版本、结果与失败类别。
- `phase_history`：阶段目标、期望目标（按实际班级构成加权）、实际比例、偏差百分点、标记原因、推进状态、窗口与窗口后统计、内存保留/放弃版本。
- `rollback_history`：配置时刻、实际生效时刻、目标版本、来源版本、触发依据、回退前后请求及失败统计。
- `residency_ledger`：每个事件逻辑时刻的驻留集合、内存、上限、压力标记、加载中版本与就绪版本。
- `residency_segments`：驻留状态的有效区间，可覆盖没有事件到达的时间空档。
- `memory_decisions`：每个内存压力时刻的确定取舍与依据类别。
- `rate_overlap`：速率高峰与切换窗口/回退的重叠判断，以及内存取舍原因和失败类别是否集中在同一原因。
- `summary_json` 与 `invariants_json`：完整汇总和硬性不变量快照。

## 校验与资源

`validate` 会从 SQLite 重新计算以下硬性检查：

- 成功回执的版本不一致数为 0；
- 窗口 pin 偏转数为 0；
- 内存超限时刻数为 0；
- 每个压力时刻都有取舍记录；
- 回退后残留指向来源版本的请求数为 0；
- 失败回执均带原因类别；
- 成功回执引用的版本均在清单中；
- 被标记阶段之后的阶段没有虚假的推进声明；
- 运行时间与峰值常驻内存落在题面允许组合内。

资源档位按实测端到端时间选择：低于 10 分钟时峰值不得超过 768 MiB；10 至 18 分钟时不得超过 640 MiB；超过 18 分钟直接不达标。本机 20 万请求、620 个事件时刻、4 版本、6 阶段、1 回退的完整 CLI 压测结果约为 12 秒、峰值约 317 MiB、审计库约 64 MiB；进一步压到 20 万个独立逻辑时刻、15 万个内存压力时刻时约为 23 秒、峰值约 274 MiB、审计库约 103 MiB。实现没有为了资源指标删减请求、跳过账本或制造无界积压。

## 测试

```bash
python3 -m unittest -v tests.test_adjudicator
```

覆盖大小写别名、窗口 pin 与窗口后比例、内存不可共驻时的取舍、回退前后版本一致性、未知版本失败原因，以及 2 万级、5 倍速率高峰与窗口/回退重叠的压力场景。

## 目录

```text
main.py                     CLI 入口
adjudicator/io.py           宽容输入解析与规范化
adjudicator/model.py        输入/配置数据模型
adjudicator/engine.py       事件驱动裁决、配额、驻留和回退账本
adjudicator/storage.py      SQLite schema 与批量写入
adjudicator/cli.py          run/query/validate 命令
tools/generate_demo.py      可重复演示输入生成器
tests/test_adjudicator.py   端到端与压力测试
```

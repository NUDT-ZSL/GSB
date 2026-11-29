# 前置检验暂存转正内核

这是一个只依赖 Python 标准库、可在本机反复运行的确定性内核，用逻辑秒推进区域医联体前置检验申请。缺少预约号的申请进入科室暂存桶，补齐后转正发布；超期与容量淘汰分开记账，策略切换会重算存量申请并输出双向差异。

## 快速开始

要求 Python 3.10 及以上（当前验证环境为 Python 3.14），无需安装第三方包。

```bash
# 1. 按固定种子生成仓库内样本与策略配置
python3 -m prelab_staging generate --out data --seed 20261130

# 2. 从零完整运行
python3 -m prelab_staging run \
  --messages data/messages.jsonl \
  --policies data/policies.json \
  --run-dir artifacts/demo --fresh

# 3. 从持久化状态重新导出诊断报告
python3 -m prelab_staging diagnose --run-dir artifacts/demo

# 4. 运行独立参考实现与中断恢复验收
python3 -m unittest discover -s tests -v
```

运行结束会打印状态、步骤数、发布数和四类结果计数。完整 JSON 与 Markdown 报告位于 `artifacts/demo/report/`。

## 处理语义

### 输入归一化

- 消息流按 `(logical_time, sequence, event_id)` 排序后重放；`sequence` 是同一逻辑时刻的到达次序。
- 缺预约号定义为 `reservation_no` 为 `null`、空串或纯空白。带预约号的申请立即进入待发布序列，不占用暂存位。
- 时限单位支持逻辑秒和逻辑分钟；分钟统一乘以 60，最终必须落为整数逻辑秒，否则明确报错。
- 字段来源固定为 `policy` > `defaults` > 内置全局默认值，逐字段记录在 `field_sources` 中。
- 容量计数口径归一为 `ACTIVE_ONLY` 或 `INCLUDE_EVICTED`；淘汰优先级归一为 `OLDEST_FIRST`、`LATEST_FIRST` 或 `EXPIRING_FIRST`。

### 单一时刻的处理相位

同一个逻辑时刻严格按以下顺序执行：

1. 处理该时刻的策略切换，计算切换差异并迁移存量暂存申请。
2. 对全部科室暂存桶执行一次超期扫描。
3. 按 `sequence`、`event_id` 依次处理申请与补齐消息。

因此，补齐消息到达前已经超期的申请会先被淘汰，补齐随后形成未命中；恰好等于时限边界时不会被扫描淘汰，仍可转正。

### 超期与边界

申请入桶时登记不可变的 `bucket_slot`、`staged_at`、所属策略批次和 `deadline = staged_at + timeout_seconds`。只有：

```text
elapsed_seconds > timeout_seconds
```

才裁定超期淘汰。`elapsed_seconds == timeout_seconds` 时保留，并写入 `boundary_checks.json`。淘汰记录包含申请号、消息键、超期秒数和完整比较式。

### 容量口径

- `ACTIVE_ONLY`：占用数只计算当前仍在桶中的申请。达到上限后再来缺预约号申请时，将新申请与存量申请一起按淘汰优先级比较，淘汰一个后继续入桶。
- `INCLUDE_EVICTED`：占用数计算 `当前在桶数 + 已淘汰数`。被淘汰记录继续占有容量口径；转正消息不计入已淘汰数。由于淘汰存量只会让“已淘汰数”增加、总占用不下降，超限的新申请会成为唯一可回收对象并直接裁定容量淘汰，裁决依据仍明确记录当时占用数、投影占用数、上限和优先级。
- 切换策略导致容量下限收紧时，按新优先级对存量执行容量调和。
- 超期淘汰和容量淘汰分别写入 `timeout_evicted_count`、`capacity_evicted_count`，不存在合并计数。

### 转正与发布位点

- 补齐消息按 `message_key` 查找**当前仍在桶内**的申请。匹配成功则移出容量口径并转正。
- 发布位点按申请自身的原始到达顺序 `(logical_time, sequence, message_key)` 连续分配，不按补齐消息到达时间分配。因此，较早申请稍后补齐时，会排在原有立即发布消息之前，最终位点仍为 `1..N`。
- 立即发布只表示“到达即进入待发布集合”；最终位点仍按原始到达统一排序。
- 补齐无法匹配时记录 `UNKNOWN_MESSAGE_KEY`、`STAGED_RECORD_NOT_ACTIVE` 或 `ALREADY_PUBLISHED`，并保存操作前后的发布快照；已有位点不会改变。

### 策略切换差异

每次切换都对切换时刻仍在桶内、尚未发布的申请分别按旧、新时限重新计算裁决：

- `KEPT_TO_EXPIRED`：旧策略保留，新策略在切换时刻已超期。
- `EXPIRED_TO_KEPT`：旧策略在切换时刻已超期，新策略保留。
- `KEPT_TO_KEPT` / `EXPIRED_TO_EXPIRED`：方向未变，也保留在差异文件中供审计。

切换前裁决是参数重算结论；切换后若为新策略超期，随后同一时刻的超期扫描会真正淘汰该申请。已发布申请不进入差异重算，切换记录同时给出被排除的已发布数量。

每个策略激活版本生成一个独立批次。切换时，存量在桶申请迁移到新批次；旧批次关闭。转正、超期淘汰、容量淘汰的计数和裁决 ID 归属于裁决发生时申请所在的批次。

## 持久化与恢复

`state.json` 每次完成一个重放步骤后原子写入，包含暂存申请、桶状态、发布序列、批次账目、切换差异、边界检查和步骤游标。`resume` 不重新读取输入，而是从 `next_step` 继续。

可用 `--stop-after N` 模拟正常停机或验收中断：

```bash
python3 -m prelab_staging run \
  --messages data/messages.jsonl \
  --policies data/policies.json \
  --run-dir artifacts/resume-demo --fresh --stop-after 17

python3 -m prelab_staging resume \
  --run-dir artifacts/resume-demo --stop-after 11

python3 -m prelab_staging resume --run-dir artifacts/resume-demo
```

验收测试会执行两次中断后恢复，并逐字节比较连续运行与恢复运行的全部报告文件。

## 诊断输出

`diagnose` 与完整运行都会导出以下文件：

| 文件 | 内容 |
|---|---|
| `summary.json` | 总览、结果计数、连续性、切换方向和最终校验 |
| `normalized_policies.json` | 原始策略、归一参数、默认值来源和切换清单 |
| `normalized_messages.json` | 规整后的申请与补齐事件 |
| `buckets.json` | 各科室在桶、已淘汰、容量口径、水位与时限 |
| `publications.json` | 发布位点、原始到达顺序、补齐依据与连续性检查 |
| `batch_ledgers.json` | 策略批次水位、转正、超期淘汰、容量淘汰和裁决 ID |
| `switch_diffs.json` | 切换逐消息前后裁决、双向差异与容量调和 |
| `boundary_checks.json` | 等于时限边界的逐条保留证明 |
| `evictions.json` | 超期与容量淘汰的独立清单及触发依据 |
| `decisions.json` | 全量裁决流水，含申请号和结构化依据 |
| `message_audit.json` | 逐申请最终状态、占用位、位点和补齐结果 |
| `report.md` | 便于人工巡检的汇总报告 |

## 固定样本覆盖

`data/` 中的样本由固定种子 `20261130` 生成，覆盖：

- 逻辑分钟、逻辑秒和策略级默认值归一；
- 立即发布、暂存、边界保留、超期、容量淘汰和最终仍在暂存；
- `ACTIVE_ONLY` 与 `INCLUDE_EVICTED` 两种容量口径；
- 匹配补齐、迟到补齐、已淘汰申请补齐和未知消息键补齐；
- 两次切换造成的 `KEPT_TO_EXPIRED` 与 `EXPIRED_TO_KEPT`；
- 按申请原始到达排序的连续发布位点。

当前样本的基准结果为：18 条申请，6 条立即发布，3 条转正，4 条超期淘汰，4 条容量淘汰，1 条仍在暂存；最终发布 9 条，位点为 `1..9`；5 次边界检查；两次切换各有 1 条双向差异。

## 独立验收

`tests/reference_impl.py` 不导入 `prelab_staging`，而是从原始 JSON/JSONL 重新执行一套独立模拟。`tests/test_acceptance.py` 逐项比较：

- 每条申请的最终裁决；
- 发布消息顺序和连续位点；
- 超期边界检查；
- 切换前后差异方向；
- 全量裁决类型、消息键和逻辑时刻；
- 各策略批次的分配、迁移、水位、转正和两类淘汰计数；
- 补齐匹配结果。

同一测试还校验固定种子生成结果可重复，以及多段中断恢复与不中断执行逐字节一致。

## 目录

```text
prelab_staging/   内核、归一化、持久化、报告与 CLI
data/             固定种子消息流、策略配置与场景说明
tests/            独立参考模拟器和端到端验收测试
artifacts/demo/   本次完整运行的持久化状态与诊断报告
```

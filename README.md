# 光伏电站汇聚订阅积压/降级内核

本地确定性实现，覆盖设备主题速率建模、逐逻辑时刻积压与消费滞后、自适应并发/批量、分层降级丢弃、完整裁决账目、独立需求推进器核对以及可续算检查点。所有样本、运行产物、检查点和诊断文件均写入本仓库内。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 -c "import numpy; print(numpy.__version__)"

python3 scripts/generate_samples.py --force
python3 scripts/run_acceptance.py
python3 -m unittest discover -s tests -v
```

也可以安装为命令：

```bash
python3 -m pip install -e .
solar-aggregator --help
```

## 固定样本

场景目录位于 `data/scenarios/<scenario>/`，由固定种子和本地 SplitMix64 生成器生成：

- `inspection_burst`：巡检影像在 tick 28–43 突发上报。自适应扩容分支被触发，不进入降级丢弃。
- `consumer_decline`：巡检影像在 tick 42–63 突发，消费处理上限在 tick 52 从 760 骤降至 120。积压逼近上限后只清退最低等级 `info`，最高等级 `critical` 在任何水位下都不丢弃。

每个事件包含 `event_id`、`topic`、`level`、`arrival_tick`、`payload_bytes`。生成脚本还会追加两条故意坏样本，分别演示载荷字段缺失和未声明等级。

当前确定性验收结果：

```text
inspection_burst:  oracle_ok=True  adjustments=3  drops=0     max_waterline=1536
consumer_decline: oracle_ok=True  adjustments=2  drops=2124  max_waterline=1776
checkpoint replay: byte-identical=True
```

## 运行命令

```bash
# 生成全部样本
python3 scripts/generate_samples.py --force

# 运行两条场景并生成账目、曲线、独立核对和逐主题诊断
python3 -m solar_aggregator run --name inspection_burst
python3 -m solar_aggregator run --name consumer_decline

# 只运行独立需求推进器核对，不写运行产物
python3 -m solar_aggregator verify --name consumer_decline

# 查看指定主题逐时刻曲线、调整时间线和丢弃清单
python3 -m solar_aggregator diagnose \
  --run artifacts/runs/consumer_decline \
  --topic plant-a/inspection/image-events
```

默认输出目录为 `artifacts/runs/<scenario>/`，包含：

- `topic_summary.json`：逐主题事件数、载荷总量、产出速率与消费参数。
- `tick_curves.json`：逐逻辑时刻、逐主题的积压水位和消费滞后。
- `ledger.json`：调整、丢弃、恢复事件与逐时刻变化归因。
- `rejects.jsonl`：`E_EVENT` 拒绝记录，含原始文件、行号和原始文本。
- `oracle_comparison.json`：独立推进器首差异、NumPy 差值统计、容量与最高等级核对。
- `diagnostics/<topic>.json`：逐主题诊断视图。
- `manifest.json`：场景指纹及全部诊断文件 SHA-256。

## 断点续算

```bash
python3 -m solar_aggregator run \
  --name consumer_decline \
  --checkpoint artifacts/checkpoints/consumer_decline.json \
  --checkpoint-every 10 \
  --stop-at 59

python3 -m solar_aggregator resume \
  --name consumer_decline \
  --checkpoint artifacts/checkpoints/consumer_decline.json \
  --checkpoint-every 10 \
  --output artifacts/runs/consumer_decline-resumed

python3 -m solar_aggregator checkpoint-info \
  --checkpoint artifacts/checkpoints/consumer_decline.json
```

检查点保存已到达位点、待消费事件、已消费位点、当前并发/批量、丢弃计数、最高等级核对计数以及此前账目。写入采用同目录临时文件、`fsync` 和 `os.replace` 整体替换；代际号在文件锁内做 compare-and-swap，旧进程不能覆盖新进度。版本不匹配返回 `E_CHECKPOINT_VERSION`，过期代际返回 `E_CHECKPOINT_STALE`。

续算结果与不中断全量重放的全部产物逐字节一致。重新使用已存在的检查点时可显式加 `--fresh-checkpoint`。

## 核心口径

每个逻辑时刻按以下顺序推进：

1. 注入 `arrival_tick == t` 的事件。
2. 用到达后的水位和当前消费处理速率做一次自适应判断。
3. 消费 `min(积压, 并发 × 拉取批量, 单时刻处理上限)`。
4. 若水位达到降级阈值或硬容量，按等级从低到高挑选可丢弃事件。
5. 记录本时刻最终水位、最早未消费事件滞后和变化归因。

`水位` 只统计当刻已到达且尚未消费/丢弃的事件。`滞后` 为 `t - oldest_pending.arrival_tick`，空队列记为 0。

自适应使用整数比例：

```text
处理速率 = min(当前并发 × 当前批量, 当刻处理上限)
整数比例 = 水位 // 处理速率
请求倍率 = ceil(ceil(水位 / 处理速率) / 目标排空时刻数)
目标并发 = clamp(初始并发 × 请求倍率, 并发下限, 并发上限)
目标批量 = clamp(初始批量 × 请求倍率, 批量下限, 批量上限)
```

调整受冷却窗口约束，同一主题的两次实际调整至少间隔 `hysteresis_ticks`。积压尚大时不允许过早收缩到基线，避免扩容/缩容振荡。每次调整记录触发规则、整数比例、原值、新值和调整前后水位，多主题在同一时刻各自独立成条。

降级阈值为 `floor(capacity × drop_watermark_ratio)`，触发后目标水位为 `floor(capacity × drop_target_ratio)`。候选事件先按严重度从低到高，再按到达时刻和事件 ID 排序。最高等级（`critical`）永远不进入候选清单；每个主题另有 `highest_level_reconciliation`，核对原注入、已消费、待处理和未丢弃条数。

逐时刻归因同时保留 `consumption_effect`、`drop_effect`、`arrival_effect`、净变化和净回落来源，能够明确区分消费调整与降级丢弃造成的回落。恢复到正常状态会生成 `kind=consumer_control` 或 `kind=degradation` 的恢复事件。

## 独立需求推进器

`solar_aggregator/oracle.py` 从同一事件流独立维护队列，重新计算并发/批量目标和降级动作，不读取主推进器的水位结果。比对包含：

- 每主题每时刻积压和滞后，零差异要求。
- 每次调整的动作、原值、新值和整数比例。
- 每次丢弃的等级、条数、触发水位和触发规则。
- 最大/平均绝对差值、首个不一致时刻、容量越界和最高等级核对。

## 拒绝规则

`payload_bytes` 缺失、非整数或为负，或者 `level` 不在 `event_levels` 声明内时，一律生成 `code=E_EVENT` 的记录并且不进入事件流。不会静默补默认等级。记录保留 `source.path`、`source.line` 和 `source.raw`。

## 测试

```bash
make test
make acceptance
```

测试覆盖两条分支、独立推进器逐时刻零差异、最高等级零丢弃、容量不越界、整数比例与滞回、同 tick 多主题调整回溯、账目归因、产物字节稳定性、版本变化识别、过期写入拒绝以及中断续算逐字节一致。

## 目录结构

```text
solar_aggregator/       仿真、校验、控制、账目、独立基准、检查点与 CLI
scripts/                样本生成与端到端验收脚本
tests/                  单元与集成验收
data/scenarios/         确定性样本与场景声明
artifacts/              运行产物、诊断、验收和检查点
```

# 纺织检测线订阅组配额投递内核

本仓库提供完全本地、确定性、可重复运行的 Python 投递裁决内核。它读取相机通道到达记录、订阅组能力与初始位点、确认/失败/回退事件和投递配置，逐轮完成积压台账、加权公平债务、饥饿保底、心跳优先、消退优先裁决、失败重投与位点回退对账，并输出可回查账目和独立验收报告。

仅依赖 Python 3.10+ 标准库；`pytest` 仅用于测试。

## 快速开始

```bash
bash scripts/verify.sh

python3 main.py demo --scale smoke --data-dir .bench/smoke --output .bench/smoke-out
python3 main.py validate --output .bench/smoke-out --input .bench/smoke

python3 main.py generate --scale normal --out .bench/normal
python3 main.py run /path/to/input --output artifacts/run --profile compact
python3 main.py validate --output artifacts/run --input /path/to/input

python3 main.py demo --scale stress --data-dir .bench/stress --output .bench/stress-out --stress
python3 -m pytest -q
```

规模档位：`smoke`（约 1.2 千–1.2 万条、8 分区、3 组、1–3 分钟）、`normal`（60 万/16/3/20 分钟）、`full`（120 万/24/6/45 分钟）、`max`（250 万/48/12/90 分钟）、`stress`（约 70 万/24/4/30 分钟，2 倍入流且 `batch_archive` 能力降为 0.6）。相同种子可复现。大型数据位于已忽略的 `.bench/`。

## 输入契约

输入为目录或含 `files` 映射的 `manifest.json`；无 manifest 时自动发现常见文件名。字段兼容大小写、空格、下划线、连字符和中文别名。

- `arrivals.jsonl`：`message_id`、`group_id`、`partition`/相机通道、`offset`/位点、`timestamp`/逻辑时刻、`message_type`（`frame_event`、`quality_summary`、`heartbeat` 等）、`priority`、`payload_bytes`。
- `groups.json`：`{"groups":[...]}` 或数组；每组含 `weight`、`quota_min`、`quota_max`、`capacity_per_round`/`capacity_per_s`、`threshold`、`heartbeat_interval_ms`、`partitions`、`initial_offsets`、`role`/`sla_latency`。
- `delivery_config.json`：`round_interval_ms`（默认 250）、`timeline_interval_ms`（默认 1000）、`total_slots`、`policy_mode`（`adaptive`/`fair`/`drain`）、心跳与重试参数、`stress_windows`。
- `confirmation_events.jsonl`：`ack/confirm/success/确认`、`failure/fail/error/失败`、`rollback/rewind/seek/reset/回退`。回退必须指定 `group_id`、`partition`、`to_offset`，只重开目标分区中 `offset > to_offset` 的有效确认位点。

时间默认毫秒，可由 `time_unit` 设为 `ms/s/us/ns/auto`。

## 输出账目

- `round_decisions.csv`：每轮每组的公平候选、消退候选、唯一生效 `granted_quota`、实际确认投递、计划投递、债务整数分子、策略和 JSON 裁决依据。
- `backlog_curve.csv`：每个快照时刻、组、分区的到达累计、有效确认累计和积压。
- `group_backlog_curve.csv`：组级总积压、到达速率和上一轮投递。
- `delivery_records.jsonl`：内核本轮计划投递、位点、尝试次数和计划时延。
- `observed_deliveries.jsonl`：确认流去重后的实际投递/再确认记录和逻辑时延。
- `threshold_episodes.jsonl`、`rollback_reconciliation.jsonl`：阈值触发和回退对账。
- `validation.json`、`report.md`、`run_summary.json`：独立验收、运维报告和资源计数。

查询：

```bash
python3 main.py query rounds --output artifacts/run --group online_judge --limit 20
python3 main.py query deliveries --output artifacts/run --group online_judge --message-type frame_event
python3 main.py query curve --output artifacts/run --group batch_archive --partition cam-03
python3 main.py query rollback --output artifacts/run
```

## 核算与验收口径

```text
backlog(g,p,t) = valid_arrivals(g,p,t) - currently_effective_acks(g,p,t)
```

重复确认不重复扣减；回退移除目标位点的有效确认，重新确认形成新的实际投递；跨分区回退互不影响。

债务使用定点整数：

```text
weight_scaled[g] = round(weight[g] * 1_000_000)
W = sum(weight_scaled)
debt_num[g] = total_observed_deliveries * weight_scaled[g]
            - observed_deliveries[g] * W
```

验收器独立重算并检查：曲线零时刻偏差、债务零偏差、每完整 60 秒窗口实际投递不少于公平配额序列的 0.5、心跳零缺失且时延不超过 15 秒、配额/总槽位零突破、阈值后 3 分钟内恢复下降且 10 分钟内低于触发值 50%、回退账目一致且无跨分区重复；常规负载评估 `P95≤800ms & RSS≤512MiB` 或 `RSS≤384MiB & P95≤1500ms`，压力模式额外要求在线帧 P95≤2000ms、无饥饿和压力窗口内超 3 分钟持续上升。

RSS 取自 `resource.getrusage(RUSAGE_SELF).ru_maxrss`。测量正式内存组合时应分开执行 `generate` 与 `run`，避免生成器同进程峰值计入内核。

## 代码结构

- `delivery_kernel/io_utils.py`：多格式输入、别名、时间归一化和流式输出。
- `delivery_kernel/model.py`：配置/组模型、时延直方图、有界加权配额。
- `delivery_kernel/kernel.py`：事件扫描、SQLite 位点索引、逐轮裁决和账目输出。
- `delivery_kernel/generator.py`：固定种子多规模业务、失败、回退和重复确认生成器。
- `delivery_kernel/auditor.py`：独立累加与全部阈值验收。
- `delivery_kernel/cli.py`：`generate/run/validate/demo/query`。
- `tests/test_kernel.py`：配额、smoke 端到端和回退边界测试。

实际运行结果见 `artifacts/acceptance/` 下的验收 JSON。

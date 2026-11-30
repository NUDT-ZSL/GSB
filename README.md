# 多租户块设备配额与公平调度内核

这是一个只依赖 Python 3 标准库的本地离散事件调度器，用于复现多个数据租户共享块设备时的配额等待、加权公平队列、设备队列阻塞、超限抑制和饥饿问题。

输入是租户/设备声明、请求序列，以及可选的限额变更；输出是逐请求调度记录、配额账目、公平性报告、抑制清单、窗口统计，以及增量重算和全量重算的逐请求对照。

## 快速开始

要求 Python 3.10+，不需要安装第三方包或启动外部服务。

```bash
python3 -m unittest discover -s tests -v
./scripts/reproduce.sh
```

`scripts/reproduce.sh` 会重新生成样本、执行校验、跑一次全量调度、跑一次从 4000 ms 快照恢复的增量调度，并验证 161 条请求与所有账目分区逐项一致。

单独运行：

```bash
python3 -m scheduler validate \
  --config samples/declarations.json \
  --requests samples/requests.json

python3 -m scheduler run \
  --config samples/declarations.json \
  --requests samples/requests.json \
  --out-dir artifacts/full

python3 -m scheduler incremental \
  --config samples/declarations.json \
  --base-requests samples/requests_base.json \
  --append-requests samples/requests_append.json \
  --changes samples/config_changes.json \
  --out-dir artifacts/incremental
```

也可以用命令行直接声明单租户限额调整：

```bash
python3 -m scheduler incremental \
  --config samples/declarations.json \
  --base-requests samples/requests_base.json \
  --append-requests samples/requests_append.json \
  --adjust 'dept-analytics:iops_limit=6@4000' \
  --out-dir artifacts/incremental
```

`--adjust` 的格式是 `TENANT:FIELD=VALUE@AT_MS`，可重复。支持的字段为 `iops_limit`、`bandwidth_limit_mbps`、`weight`、`priority`。

## 项目结构

```text
scheduler/
  engine.py          离散事件、令牌桶、WFQ、抑制恢复、快照、报告
  input.py           JSON 读取、约束校验、稳定聚合、请求合并
  models.py          输入模型和运行状态
  compare.py         全量/增量对照与首个分歧定位
  cli.py             命令行入口
scripts/
  generate_samples.py
  reproduce.sh
samples/
  declarations.json
  requests.json
  requests_base.json
  requests_append.json
  config_changes.json
  manifest.json
tests/
  test_scheduler.py
artifacts/
  validation.json
  full/                   无限额变更的全量运行
  incremental/full/       带限额变更的全量重算
  incremental/incremental/ 快照恢复后的增量结果
  incremental/incremental_compare.json
```

## 输入格式

### 租户与设备声明

```json
{
  "schema_version": 1,
  "device": {
    "name": "shared-nvme-array",
    "queue_depth": 10,
    "block_size_kb": 4,
    "service_iops": 2000,
    "service_bandwidth_mbps": 400,
    "priority_min": 0,
    "priority_max": 3
  },
  "simulation": {
    "stats_window_ms": 1000,
    "overlimit_windows": 2,
    "recovery_windows": 2,
    "recovery_usage_ratio": 0.7,
    "starvation_threshold_ms": 20,
    "max_pending_requests": 80,
    "max_queue_wait_ms": 5000
  },
  "tenants": [
    {
      "tenant_id": "dept-audit",
      "iops_limit": 20,
      "bandwidth_limit_mbps": 8,
      "weight": 4,
      "priority": 1,
      "burst_window_ms": 4000
    }
  ]
}
```

校验规则：

- `tenant_id` 非空且全文件唯一；请求必须引用已声明租户。
- IOPS 上限、带宽上限、权重、突发窗口必须为正数或正整数。
- `priority` 必须是整数并落在 `[priority_min, priority_max]` 内。
- 设备队列深度、统计窗口、持续时间等必须为正整数。
- `block_size_kb`、设备服务 IOPS、设备服务带宽必须为正。
- 单租户 IOPS/带宽声明不得高于设备服务能力；允许多个租户合计超卖共享设备。
- 请求 `request_id` 唯一，`blocks` 为正整数，`op` 为 `read` 或 `write`。
- 配置或请求非法时命令返回码为 2，并输出结构化错误，不生成运行报告。

### 请求序列

```json
[
  {
    "request_id": "audit-000",
    "tenant_id": "dept-audit",
    "arrival_ms": 0,
    "blocks": 8,
    "op": "read"
  }
]
```

也接受 `{"requests": [...]}` 包装形式。读取时按配置文件中的租户顺序稳定聚合，同时保留每个租户内的输入顺序。同一 `arrival_ms` 的所有请求先完整装入批次，再开始裁决；不存在“处理一半后又插入同刻请求”的路径。

### 限额变更

```json
{
  "changes": [
    {
      "at_ms": 4000,
      "tenant_id": "dept-analytics",
      "field": "iops_limit",
      "value": 6
    }
  ]
}
```

变更在对应逻辑时刻、上一窗口关闭之后、该时刻请求到达之前生效。桶余额会按新容量截断，绝不会因为改配置被重置或补满。

## 调度语义

### 时间与单位

- 所有时间均为毫秒，块大小为 KiB。
- `bandwidth_limit_mbps` 是十进制 Mbps；令牌桶内部换算为字节。
- 每个请求消耗 1 个 IOPS 令牌和 `blocks * block_size_kb * 1024` 字节带宽令牌。
- 租户 IOPS 桶容量为 `iops_limit * burst_window_ms / 1000`；带宽桶容量为 `bandwidth_limit_mbps * 1_000_000 / 8 * burst_window_ms / 1000`。
- 设备服务时长为 `max(1000 / service_iops, request_bytes / device_bytes_per_second * 1000)`，设备串行处理请求。

### 配额裁决

每个逻辑时刻先为所有租户补充双桶，然后按租户内 FIFO 裁决配额队列：

1. IOPS 与带宽令牌都足够：立即授予并送入设备就绪队列。
2. 任一令牌不足：记录 `iops`、`bandwidth` 或 `both` 短缺原因；可排队请求留在配额队列，直到令牌补充。
3. 请求永久无法装入桶、配额等待超过 `max_queue_wait_ms`、租户待处理数超过 `max_pending_requests`，或抑制中的新请求超出当前令牌额度：显式拒绝。

令牌不会透支。最早可补充时间由两个桶中较慢满足的一侧计算，因此不会通过轮询产生额外精度或顺序。

### 设备队列与 WFQ

- `queue_depth` 指设备就绪队列中等待的请求数，不包含正在服务的请求。
- 设备空闲时，在仍有就绪请求的租户中选择 `vfinish` 最小的租户；`vfinish` 按 `blocks / weight` 累加，权重越高增长越慢。
- `vfinish` 相同时按优先级数值较小者、配置租户顺序、请求输入顺序决胜。
- 就绪队列触达深度上限时，请求不会被丢弃，而是进入按“优先级升序、到达时刻升序、租户顺序、请求顺序”管理的溢出队列；阻塞事件包含队列深度、已有就绪请求优先级、最早等待时长和后续选择规则。
- 设备腾出槽位后从溢出队列提升请求；因此排队时延、深度阻塞时延和 WFQ 让步都能在同一请求的 trace 中区分。

### 统计、抑制与恢复

- 采用从 0 开始的固定统计窗口。请求按**调度开始时刻**归入窗口，窗口记录实际 IOPS = 请求数 / 窗口秒数，实际带宽 = 字节数 * 8 / 窗口秒数。
- 任一维实际用量高于声明值，视为该窗口超限。连续 `overlimit_windows` 个窗口超限后进入抑制。
- 需要抑制的租户按优先级数值升序执行，并在 `suppression_ledger` 中记录动作顺序。
- 抑制中的新请求只能使用当前令牌额度内可立即满足的配额；不足即记录 `suppressed_over_quota` 拒绝，不再允许透支进入设备队列。
- 抑制租户连续 `recovery_windows` 个窗口两维用量都不高于 `recovery_usage_ratio * limit` 后恢复。
- 抑制和恢复只截断非法桶余额，不重置、不清空、不凭空补满；动作前后快照写入抑制清单。

### 时延与饥饿

- 排队时延 = 服务开始 - 到达；端到端时延 = 服务结束 - 到达。
- 分位统计使用 nearest-rank，输出 P50/P90/P95/P99。
- 加权时延 = 租户端到端 P50 / 租户权重；报告给出跨租户均值及每租户偏差。
- 单请求排队时延达到 `starvation_threshold_ms` 即产生饥饿提示，并给出 `quota_wait:<iops|bandwidth|both>`、`device_queue_depth_full` 或 `wfq_weighted_deferral` 原因及可追溯证据。

## 增量重算

1. 先对基线请求运行到受影响时刻之前，保存事件前快照；基线运行在快照点停止，不把该时刻之后的工作再算一遍。
2. 影响时刻取新追加请求最小到达时刻与配置变更生效时刻的较小值。
3. 从快照克隆完整运行状态，合并追加请求与限额变更，再只推进受影响时刻及之后的事件。
4. 同时从零运行合并后的完整场景。
5. `compare.py` 按请求输入顺序逐字段比较请求结果，再比较调度顺序、账目、公平性、抑制清单、阻塞清单、窗口和配置变更。
6. 任何不同都会输出 `first_divergence`，包含分区、请求位置、请求标识、字段路径、全量值和增量值。

## 输出文件

每个 `run`/`incremental` 运行目录包含：

- `schedule.jsonl`：已调度请求按 `dispatch_sequence` 排序，拒绝请求随后按到达/输入顺序排列。
- `request_outcomes.jsonl`：所有请求按原始输入顺序排列，便于逐请求重放。
- `quota_ledger.json`：逐租户授予、配额等待、拒绝、抑制、恢复、令牌消耗、交付块数与字节、期末桶余额。
- `fairness_report.json`：逐租户时延分位、加权时延偏差、饥饿提示与 trace。
- `suppression_ledger.json`：抑制/恢复动作、窗口用量、前后桶快照。
- `device_queue_blocking.json`：队列深度阻塞事件和优先级/等待证据。
- `statistics_windows.json`：每个完整窗口的逐租户实际 IOPS、带宽及超限标志。
- `config_changes.json`：限额变更账目。
- `run_summary.json`、`report.md`：摘要和人工复查报告。

`incremental` 根目录另有 `incremental_compare.json` 和 `incremental_compare.md`。

## 样本结果

样本包含 4 个租户、161 条请求、5 个到达批次：

- `dept-audit` 在前两个统计窗口连续超过 IOPS 声明，2000 ms 被抑制，5000 ms 在低用量窗口后恢复；恢复时 IOPS 桶为 58/80，证明没有重置或补满。
- 抑制期间超出当前配额的请求被 `suppressed_over_quota` 拒绝。
- `dept-small` 的单请求带宽需求高于自身桶容量，被显式 `bandwidth_exceeds_bucket_capacity` 拒绝。
- 同刻突发使设备就绪队列多次触达深度 10，所有溢出请求均被保留并最终调度。
- `dept-analytics` 在追加段出现 IOPS 配额等待；低权重租户出现设备深度或 WFQ 让步证据。
- 增量对照以 4000 ms 为受影响时刻，将 `dept-analytics` 的 IOPS 上限从 12 改为 6；161 条请求及所有报告分区与全量重算逐项一致。

样本文件哈希保存在 `samples/manifest.json`；生成脚本只使用固定常量，重复运行得到相同哈希。

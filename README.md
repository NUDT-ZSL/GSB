# 边缘观测网络配额准入

`quota_admission.py` 用 Python 3 标准库实现确定性的资源准入、SQLite 跨批次
占用账本、释放/超时回收、崩溃恢复、拒绝归因和独立配额核算。无需第三方包或
外部服务。`main.py` 是等价的便捷入口。

## 快速运行

```bash
# 第一批：固定输入、固定批次号
python3 quota_admission.py run \
  --input samples/edge_cases/phase1 \
  --ledger /tmp/observatory.sqlite \
  --batch-id edge-phase1 \
  --report-dir /tmp/edge-phase1-reports

# 第二批：同一个账本，执行释放、重复释放、不存在释放和超时回收
python3 quota_admission.py run \
  --input samples/edge_cases/phase2 \
  --ledger /tmp/observatory.sqlite \
  --batch-id edge-phase2

# 独立核算：只用输入配额和账本占用明细重新推导余量
python3 quota_admission.py verify \
  --input samples/edge_cases/phase2 \
  --ledger /tmp/observatory.sqlite \
  --batch-id edge-phase2

# 配额冲突样本：退出码 2，返回 E_DUP_QUOTA 和全部冲突来源
python3 quota_admission.py run \
  --input samples/duplicate_conflict \
  --ledger /tmp/conflict.sqlite \
  --batch-id conflict-check

# 回归测试
python3 -m unittest discover -s tests -v
```

所有命令都把完整 JSON 报告写到标准输出。`--output PATH` 可额外原子写入一份
报告；`--report-dir DIR` 写入 `batch_report.json`、`decision_order.json`、
`attribution.json`、`reference_check.json` 和 `remaining.json`。

## 输入目录

程序递归读取输入目录下的全部 `*.json`。文件可以是一个对象或对象数组；也支持
对象中的 `quotas`、`requests`、`releases`、`namespaces` 列表。按内容识别：

- 配额声明：有 namespace 和 quota/resources/hard/limits 等资源映射。
- 负载模板：有 request_id/id、namespace 和资源请求映射。
- 释放事件：`kind: release`、`releases` 列表或 `event_type: release`。
- 集群容量：`kind: cluster_capacity`，或含 `cluster_capacity` 对象。
- 批次元数据：`kind: batch`，用 `logical_time` 声明逻辑时刻。

### Schema 与字段别名

支持 `v1`、`v2` 两种 schema 版本标签，包括大小写、`schema_version` /
`schemaVersion` / `schema`、`quota/v1` / `quota/v2` 以及
`apiVersion: v1` 的 Kubernetes `ResourceQuota` 形式。常见别名均按忽略大小写和
标点的方式识别，例如：

- 命名空间：`namespace`、`namespace_name`、`ns`、`metadata.namespace`。
- 请求标识：`request_id`、`requestId`、`id`、`task_id`、`metadata.name`。
- 优先级：`priority`、`priority_class`、`urgency`；也接受
  `critical/urgent/high/normal/low`。
- 提交时刻：`submit_time`、`submittedAt`、`timestamp`、`at`。
- 截止时刻：`expires_at`、`deadline`、`timeout_at`，或相对秒数 `ttl`。
- 资源映射：`quota`、`resources`、`hard`、`limits`、`requests`、
  `resource_requests`、`spec.hard`、`spec.resources.requests`。

资源键及统一口径：

| 输入字段示例 | 输入单位 | 统一单位 |
| --- | --- | --- |
| `cpu`、`cores`、`cpu_cores` | 核 | 毫核 |
| `cpu_millicores`、`millicores` | 毫核 | 毫核 |
| `memory_gib`、`memory_gb`、`memory` + `Gi` | GiB | MiB |
| `memory_mib`、`memory_mb`、`memory` + `Mi` | MiB | MiB |
| `ephemeral_storage_gib`、`scratch_gb` | GiB | MiB |
| `ephemeral_storage_mib`、`storage_mb` | MiB | MiB |

数值字符串支持 Kubernetes 风格后缀，如 `"1500m"`、`"2"`、`"1.5Gi"`、
`"4096Mi"`、`"2GiB"`。统一换算使用十进制精确计算，非整数结果向上取整。
未带单位且无法从字段名判断时，CPU 数值按核解释，内存/存储数值按 MiB 解释；
建议生产输入始终使用带单位字段或数量字符串。

同一 namespace 的同一资源维如果出现不同换算值，程序立即失败并返回
`E_DUP_QUOTA`，报告每个冲突值及其文件/声明标识，不会按遍历顺序选值。换算后
相同的重复声明是合法的，会在 `duplicate_quota_declarations` 中保留来源。

### 裁决顺序

每个请求固定按以下全序裁决：

1. `priority` 降序；
2. `submit_time` 升序；
3. `request_id` 字典序；
4. namespace 字典序（仅在异常重复标识时作为额外防御）。

报告中的 `ordinal_map` 是 `request_id -> 1 起始序号`，`decision_order` 是同一
映射的有序列表。账本 `requests.sequence_no` 使用该序号。

### 模拟扣减与归因

每个请求先比较命名空间的三维余量；如输入了集群容量，再比较集群的三维余量。
全部满足才准入并同时扣减；任一维度不足则整条拒绝，所有维度都不扣减。

拒绝原因：

- `namespace_quota`：仅命名空间自身余量不足。
- `cluster_capacity`：命名空间够，但集群共享余量不足。
- `namespace_and_cluster_capacity`：两个层级同时不足。

每个受阻维度记录 `required`、`namespace_remaining`、`namespace_shortfall`、
`cluster_remaining`、`cluster_shortfall`。`leading_occupancy_request_ids` 是
按当前全序排在该请求前、且占用相关阻塞维度的活动请求；其数量写入
`leading_occupancy_count`。报告与账本 `requests` / `occupancies` 明细逐条对应。

## SQLite 账本

账本版本常量是 `1`，同时写入 `ledger_meta.ledger_version` 和 SQLite
`PRAGMA user_version`。打开非空但不带版本标识、或版本不匹配的账本时返回
`E_LEDGER_VERSION`，不做任何写入。

主要表：

- `batches`：批次状态、逻辑时刻、提交序号和完整报告。
- `requests`：每条请求的裁决、原因、稳定序号和所属批次。
- `occupancies`：准入占用明细、截止时刻、释放原因、释放批次。
- `ledger_events`：超时、释放成功、重复释放、释放不存在等审计事件。
- `quota_snapshots`：每批次规范化后的命名空间配额。
- `batch_balances`：每批次结束时的逐命名空间逐维余量快照。

批次采用两阶段提交：

1. 单独提交一个 `running` 批次标记；
2. 在单个 `BEGIN IMMEDIATE` 事务内写入全部结果、账本事件、余量快照，并把
   批次更新为 `committed`，同时分配递增 `commit_seq`。

进程在步骤 2 前被 SIGKILL 时，只有 `running` 标记存在。下次打开账本会把该批次
改为 `unknown`，报告 `E_BATCH_UNKNOWN`，要求用新批次号重跑；未知批次没有占用
明细，不会影响余量。收到 SIGINT/SIGTERM 且程序仍可处理时，会写
`status: interrupted` 的批次结束报告；可处理的退出信号返回 130。

测试钩子 `--failpoint before-commit` 会执行 `os._exit(137)` 模拟强制终止，仅用于
验证恢复路径。

## 释放与超时

- 释放事件按 `request_id` 回收。成功返回 `OK_RELEASED`；重复释放返回
  `E_RELEASE_ALREADY_RELEASED`；请求不存在返回 `E_RELEASE_NOT_FOUND`。
- 后两种业务码只写审计事件，不改变任何余量。
- 活动占用若有 `expires_at`/`ttl` 且不晚于批次逻辑时刻，会在本批次统一结算为
  `OK_TIMEOUT`；结算顺序为截止时刻、准入批次、准入序号、请求标识。
- 释放事件时间晚于批次逻辑时刻时进入 `deferred_releases`，不写占用变更，可在
  后续批次继续处理。
- 同批次将截止时刻和释放事件按声明时间合并处理；同一时刻显式释放优先。显式
  释放早于截止时刻时不会再次超时，已超时请求的后续释放会得到
  `E_RELEASE_ALREADY_RELEASED`。

逻辑时刻优先取 `--logical-time`，其次取输入中的 `kind: batch.logical_time`；
都没有时使用请求提交时刻和释放事件时刻的最大值，不使用墙钟，保证可复现。

## 独立核算

`compute_reference_remaining()` 是独立参考路径：从输入重新规范化配额，然后只
读取 `occupancies` 和批次 `commit_seq`，按目标批次时点过滤已释放占用，重新
求和。它与模拟余量、`batch_balances` 逐命名空间逐维比较。

第一次不一致会返回 `E_LEDGER` 和：

```json
{
  "namespace": "camera-a",
  "resource": "cpu_millicores",
  "resource_label": "cpu",
  "simulated": 500,
  "ledger": 499,
  "difference": -1
}
```

`verify` 还会检查批次报告中的 decision 与账本 `requests` 明细是否逐条一致。

## 退出码与业务码

| 退出码 | 含义 |
| --- | --- |
| `0` | 批次/查询完成；准入结果可以包含拒绝 |
| `2` | 输入业务错误，如 `E_DUP_QUOTA`、`E_DUP_REQUEST` |
| `3` | `E_LEDGER_VERSION` 不兼容 |
| `4` | `E_LEDGER` 独立核算不一致 |
| `70` | 未预期内部错误 |
| `130` | 可处理的退出信号导致批次中断 |

其他常用业务码：`E_INPUT`、`E_SCHEMA`、`E_DUP_CAPACITY`、
`E_BATCH_EXISTS`、`E_BATCH_UNKNOWN`、`E_INTERRUPTED`。

## 固定样本

`samples/edge_cases/phase1` 与 `phase2` 覆盖：

- 跨命名空间与集群容量争抢；
- 同优先级、同提交时刻的 ID 字典序；
- 核/毫核、GiB/MiB 与数量字符串混写；
- 换算后相同的重复配额声明；
- 显式释放、重复释放、不存在释放、超时回收、未来释放；
- 命名空间拒绝、集群拒绝及低优先级后到请求。

固定结果见 `samples/edge_cases/expected_phase1.json` 和
`samples/edge_cases/expected_phase2.json`。
`samples/duplicate_conflict` 是 `E_DUP_QUOTA` 冲突样本，两个来源分别声明
`4000m` 和 `3500m`。

## 其他命令

```bash
python3 quota_admission.py release \
  --ledger /tmp/observatory.sqlite \
  --request-id req-a-high \
  --logical-time 2026-12-02T12:00:00Z

python3 quota_admission.py list-batches --ledger /tmp/observatory.sqlite
python3 quota_admission.py show --ledger /tmp/observatory.sqlite --batch-id edge-phase1
python3 quota_admission.py recover --ledger /tmp/observatory.sqlite
```

`run` 也可用 `--release ID` 在带输入配额的批次中释放已有请求。账本中的
`request_id` 全局唯一，因此重放同名负载模板应使用新账本或新请求标识。

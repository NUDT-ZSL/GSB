# 港口泊位作业子网离线复算

本项目在本机离线复算岸桥、场桥终端的装卸/靠泊请求：

- 对终端静态地址做掩码归一、重复地址和网关校验。
- 对源、目的地址执行 IPv4 最长前缀匹配（LPM），保留候选前缀、命中前缀长度、下一跳和判定依据。
- 把作业区、子网、交换机、无线接入点、终端和链段装载成带端口/链段标识的拓扑。
- 按逻辑时刻推进链路中断、恢复和远端设备重启，逐链段计算排队、传输和传播时延。
- 用 `CONFIG_ERROR / NO_ROUTE / UNREACHABLE / QUEUE_TIMEOUT` 做唯一主因归因。
- 回放事件并仅重算受影响请求，与全量结果逐请求、逐链段比对。
- 将请求匹配、链段明细、归因、聚合成交账目一次事务写入 SQLite，并提供只读查询。

只使用 Python 3 标准库，不依赖第三方包。

## 快速复现

在项目根目录执行：

```bash
python3 -m harbor_ops generate \
  --seed 20261130 \
  --output samples/berth_project_seed_20261130.json

python3 -m harbor_ops recompute \
  --project samples/berth_project_seed_20261130.json \
  --db artifacts/harbor_ops.sqlite3 \
  --report artifacts/recompute_report.json

python3 -m harbor_ops query \
  --db artifacts/harbor_ops.sqlite3 \
  --area BA01 \
  --from-ms 60000 \
  --to-ms 80000

python3 -m unittest discover -s tests -v
```

固定种子 `20261130` 的样本文件 SHA-256：

```text
c9f61a02b9d7f07976674a98f10a7c0a9daa556f44596a26d0941007dfb5354a
```

同一命令、同一种子重复生成必须得到完全相同的 UTF-8 字节；种子改变时样本内容随之改变。

## 样本预期结果

当前边界工程包含 12 个终端、43 条请求、5 个事件和 20 条拓扑链段。复算结果应满足：

| 指标 | 预期 |
| --- | ---: |
| 请求数 | 43 |
| 达标数 | 15 |
| 未达标数 | 28 |
| 链段时延明细 | 128 |
| 无效终端 | 4 |
| 终端字段错误 | 4 |
| 增量/全量差异 | 0 |
| 聚合勾稽 | 全部通过 |
| SQLite 回读 | 全部一致 |

唯一归因分布：

| 归因 | 数量 |
| --- | ---: |
| `PASS` | 15 |
| `CONFIG_ERROR` | 10 |
| `NO_ROUTE` | 1 |
| `UNREACHABLE` | 3 |
| `QUEUE_TIMEOUT` | 14 |

样本明确覆盖以下边界：

- `QC-BA01-01` 与 `QC-BA01-02` 重复使用 `10.42.10.21`。
- `RTG-BA02-02` 使用非连续掩码 `255.0.255.0`。
- `RTG-BA02-03` 默认网关 `10.42.20.250` 与 LPM 下一跳不一致。
- `REQ-WRONG-NEXTHOP` 的目的地址被更具体的 `10.50.1.64/26` 过期路由命中，实际下一跳落到错误设备。
- `REQ-MISSING-SUBNET`、`REQ-MISSING-LINK`、`REQ-MISSING-TERMINAL` 分别验证缺失子网、缺失链段和缺失终端引用。
- `EV-LINK-DOWN-* / EV-LINK-UP-*` 验证链段中断和恢复。
- `EV-REBOOT-SW-BA02` 验证远端设备重启，以及重启持续期后的自动恢复边界。

## 地址与 LPM 口径

终端静态地址先解析 IPv4，再用 `mask` 归一为网络前缀。`mask` 同时支持：

- 点分十进制掩码，例如 `255.255.255.0`。
- 前缀长度，例如 `24` 或 `"24"`。

非连续掩码、前缀越界、非法地址、网络地址/广播地址被分配为终端地址等都会产生带
`terminal_id`、`field_path`、`code` 和 `message` 的终端错误。重复地址按全工程范围检测，
每个相关终端都会得到 `DUPLICATE_STATIC_IP`。

有效终端才可进入时延计算。终端错误不会让请求静默消失：来自错误终端的请求仍会出现在
逐请求结果中，但主因为 `CONFIG_ERROR`，且没有链段时延明细。

LPM 规则：

1. 对源地址、目的地址分别遍历所有已配置子网。
2. 保留包含该地址的全部候选前缀。
3. 按前缀长度降序选择；长度相同时按 `subnet_id` 字典序确定性决胜。
4. 输出全部候选、命中 `/N`、下一跳和依据字符串。
5. 目的地址实际命中的子网必须与请求声明的 `destination_subnet_id` 一致；不一致时归为
   `NO_ROUTE / PREFIX_NEXT_HOP_MISMATCH`，不会信任声明值而静默改路。

默认网关必须位于终端归一后的子网内，并等于该源地址所命中路由的 `next_hop`。任一条件失败
均为 `CONFIG_ERROR`。

## 请求与拓扑校验

请求必须引用存在的：

- `terminal_id`
- `destination_subnet_id`
- 所选/声明子网的 `egress_link_id`
- 所选/声明子网的 `endpoint_node_id`

缺失引用会形成可定位业务错误码，例如 `REQ_TERMINAL_MISSING`、`REQ_SUBNET_MISSING`、
`REQ_LINK_MISSING`、`REQ_ENDPOINT_MISSING`。请求在该阶段中止，`segments` 为空，
`latency.end_to_end_ms` 为 `null`，不会继续猜测路径或时延。

拓扑图节点包含终端和 AP/交换机/路由器/业务终端设备，边为带 `link_id`、`segment_id`、
两端 `node_id`、两端端口、带宽和时延参数的链段。路径使用确定性 BFS 最短路径。
报告中的 `topology` 节给出统一节点表和链段表。

## 时延模型

对路径上每条可用链段：

```text
payload_bits     = (request_kb + response_kb) * 1024 * 8
payload_mb       = payload_bits / 1_000_000
queue_depth      = 同链段、同一 1 秒逻辑槽、过去 750 ms 内（含本请求）的请求数
queue_ms         = base_queue_ms + queue_per_mb_ms * payload_mb * queue_depth
transmission_ms  = payload_bits / (bandwidth_mbps * 1000)
segment_total_ms = queue_ms + transmission_ms + propagation_ms
```

端到端时延为各路径链段 `segment_total_ms` 之和。每条链段明细保留：

- `queue_ms`、`transmission_ms`、`propagation_ms`、`segment_total_ms`
- 请求时刻的 `state_at_request`
- `last_transition`、`next_transition`、`state_changes_before_request`
- 两端设备状态、端口、链段标识和排队深度

链路中断时，该链段保留状态与事件轨迹，但 `available=false` 且时延分量为 `null`。路径后续
链段会标记 `blocked_by_prior_outage=true`。

## 唯一归因

每条请求只输出一个字符串主因和一个 `primary_cause` 对象，不并列主因：

1. `CONFIG_ERROR`：终端地址/掩码/网关错误，或请求引用缺失/无效。
2. `NO_ROUTE`：无 LPM 路由、实际 LPM 下一跳与声明子网不一致，或拓扑无路径。
3. `UNREACHABLE`：路径上存在请求时刻不可用的链段或设备重启区间。
4. `QUEUE_TIMEOUT`：路径可达，但含排队等待的端到端时延超过业务时限。
5. `PASS`：路径可达且满足时限。

业务时限来自 `service_profiles`，也可由请求级 `deadline_ms` 覆盖。请求未配置有效时限本身
属于 `CONFIG_ERROR`。

## 事件回放与增量一致性

事件支持：

- `link_down`：目标可为链段或设备；设备目标作用于其全部 incident links。
- `link_up`：恢复目标链段或设备链段。
- `device_reboot`：在 `[at_ms, at_ms + duration_ms)` 内将目标设备 incident links 置为
  不可用，并在结束时刻生成自动恢复边界。

所有链段状态只由同一个 `Timeline.state_at(link_id, submitted_ms)` 求值：

- 默认状态为 `up`。
- 取请求时刻及之前最后一条状态迁移。
- 请求时刻之后的事件只进入 `next_transition`，不改变该请求结果。

增量回放先建立无事件基线，再按事件边界只重算“路径包含受影响链段且提交时刻不早于边界”的
请求。全量与增量共用同一事件索引、同一 LPM、同一拓扑路径和同一排队画像。报告中的
`incremental_consistency` 会对每个请求的每个链段字段做严格比较，并输出差异数量、全量/
增量链段数和零差异结论。

## 聚合与勾稽

`aggregates.by_area_terminal_type` 按作业区和终端类型聚合：

- 请求数、达标数、未达标数、达标率
- 唯一归因分布
- 链段明细数
- 有端到端时延请求的平均时延

另有 `by_area` 和 `totals`。`reconciliation` 验证：

- 逐请求明细数等于聚合总数
- 作业区 × 终端类型计数之和等于明细数
- 作业区计数之和等于明细数
- 归因分布之和等于明细数
- 聚合链段数等于逐请求链段明细数
- 每个聚合单元的归因之和等于该单元请求数

## SQLite 账本

`recompute` 在单个 `BEGIN IMMEDIATE ... COMMIT` 事务内清空并重写本次运行：

| 表 | 内容 |
| --- | --- |
| `run_metadata` | 工程种子、指纹、事务标记 |
| `terminal_assignments` | 每个终端的归一地址、LPM 依据与有效性 |
| `terminal_errors` | 带终端标识和字段路径的错误清单 |
| `requests` | 逐请求完整结果、达标状态、唯一归因 |
| `request_matches` | 源/目的匹配子网、前缀长度、下一跳与完整依据 |
| `segments` | 每条请求的逐链段时延和状态明细 |
| `attributions` | 唯一主因、业务错误码和证据 |
| `aggregates` | 作业区/终端类型/作业区总数账目 |
| `consistency` | 增量一致性与聚合勾稽报告 |

写入后立即以 SQLite URI `mode=ro` 打开数据库，将请求行、链段行、匹配、归因、终端账目、
聚合与内存结果逐项比对，并把结果写入 `report.database_consistency`。任何不一致会使
`recompute` 返回非零退出码。

查询接口同样使用 `mode=ro` 和 `PRAGMA query_only=ON`：

```bash
python3 -m harbor_ops query --db artifacts/harbor_ops.sqlite3 --terminal QC-BA01-03
python3 -m harbor_ops query --db artifacts/harbor_ops.sqlite3 --area BA02
python3 -m harbor_ops query --db artifacts/harbor_ops.sqlite3 --from-ms 70000 --to-ms 80000
python3 -m harbor_ops query --db artifacts/harbor_ops.sqlite3 --request-id REQ-WRONG-NEXTHOP
```

时间窗语义为左闭右开 `[from_ms, to_ms)`。查询结果包含请求匹配依据、逐链段明细、唯一归因，
以及仅针对本次查询结果重新计算的聚合账目。

## 样本数据契约

核心 JSON 节：

- `areas`：作业区。
- `service_profiles`：装卸指令、靠泊指令时限。
- `subnets`：CIDR、网关、下一跳、出口链段、端点节点。
- `devices / terminals`：设备与终端清单。
- `links`：统一链段，包含两端节点、端口、带宽、基础排队和传播参数。
- `requests`：终端、目的子网、目的 IP、逻辑提交时刻、请求/应答序号、请求/应答负载、业务画像。
- `events`：链段中断/恢复及设备重启序列。

每次运行还会在报告中输出：

- `project_errors`：拓扑/事件全局错误，不会静默忽略。
- `terminal_assignments`、`terminal_errors`。
- `topology`：统一图快照。
- `request_validation`：缺失引用及中止请求清单。
- `requests`、`timeout_list`。
- `aggregates`、`reconciliation`、`incremental_consistency`。

## 复算边界

- 路径选路按当前静态拓扑的 BFS 最短路径，不使用外部动态路由协议。
- 排队模型是由工程参数、逻辑时间槽和同链段请求数确定的离线近似，不读取真实设备计数器。
- 事件时间线中的恢复以显式 `link_up` 或设备重启结束时刻为准。
- 同一请求只允许一个主因；具体配置错误可有多个诊断项，但不会并列多个主因。

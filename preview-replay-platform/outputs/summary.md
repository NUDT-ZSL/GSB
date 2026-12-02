# 包装制版平台预览服务改版 — 影子回放放行报告

- 固定种子：`20261203` ｜ 配置指纹：`c05dc78a33101601`
- 逻辑时钟：整数毫秒，总时长 120000ms，回放结束于 119793ms（无真实挂钟等待）
- 负载规模：228 条请求

## 放行结论：不予放行（BLOCK）

> 影子回放发现隔离违规：存在写入生产预览缓存或跨租户共享可见的请求，必须修复写路径（下线 legacy-shared 生产兼容写、移除 shared 可见性）后以同种子重放并清零违规

### 门禁检查

| 门禁 | 状态 | 依据 |
| --- | --- | --- |
| 启动配置与注入脚本校验 | PASS | 配置 sha256=c05dc78a3310，规则 6 条，注入 4 条全部合法 |
| 染色落点与拒绝路由 | PASS | 共 228 条：命中染色 222，未命中拒绝 6；无静默默认落点 |
| 降级/熔断/注入仅影子侧生效 | PASS | 影子侧轨迹 13 条，涉及实例 ['shadow-b', 'shadow-c']；基线独立回放熔断/降级轨迹 0 条、注入命中请求 0 条 |
| 生产存储与租户隔离边界 | FAIL | 违规 6 条，涉及请求 4 个，分类 {'prod_storage_write': 2, 'cross_tenant_visibility': 4} |
| 容量瓶颈与过载时段 | FAIL | 瓶颈 shadow-b 时段 [30000,40000)：排队峰值 13，并发峰值 2/2，p95 13114ms |

## 1. 逐请求落点（染色路由）

命中染色 222 条，未命中拒绝 6 条，总计 228 条。

| 规则序号 | 规则 ID | 渠道标签 | 落点实例 |
| --- | --- | --- | --- |
| R-01 | R-01 | `channel_east_design` | `shadow-a` |
| R-02 | R-02 | `channel_south_print` | `shadow-b` |
| R-03 | R-03 | `channel_north_pack` | `shadow-c` |
| R-04 | R-04 | `channel_west_label` | `shadow-a` |
| R-05 | R-05 | `channel_legacy_web` | `shadow-b` |
| R-06 | R-06 | `channel_chain_shared` | `shadow-c` |

拒绝路由请求（不得静默落入任意实例）：

| 请求标识 | 渠道 | 到达时刻 ms | 拒绝原因 |
| --- | --- | --- | --- |
| `REQ-UNK-006` | `channel_unknown_popup` | 46008 | 渠道未命中任何染色规则：归入拒绝路由，不分配默认实例，不进入回放处理；渠道标签 'channel_unknown_popup' 不在全部 6 条规则的 match_channels 中，不静默落入任意实例 |
| `REQ-UNK-003` | `channel_unknown_market` | 46049 | 渠道未命中任何染色规则：归入拒绝路由，不分配默认实例，不进入回放处理；渠道标签 'channel_unknown_market' 不在全部 6 条规则的 match_channels 中，不静默落入任意实例 |
| `REQ-UNK-001` | `channel_unknown_market` | 55117 | 渠道未命中任何染色规则：归入拒绝路由，不分配默认实例，不进入回放处理；渠道标签 'channel_unknown_market' 不在全部 6 条规则的 match_channels 中，不静默落入任意实例 |
| `REQ-UNK-005` | `channel_unknown_market` | 61110 | 渠道未命中任何染色规则：归入拒绝路由，不分配默认实例，不进入回放处理；渠道标签 'channel_unknown_market' 不在全部 6 条规则的 match_channels 中，不静默落入任意实例 |
| `REQ-UNK-004` | `channel_unknown_popup` | 88005 | 渠道未命中任何染色规则：归入拒绝路由，不分配默认实例，不进入回放处理；渠道标签 'channel_unknown_popup' 不在全部 6 条规则的 match_channels 中，不静默落入任意实例 |
| `REQ-UNK-002` | `channel_unknown_popup` | 106981 | 渠道未命中任何染色规则：归入拒绝路由，不分配默认实例，不进入回放处理；渠道标签 'channel_unknown_popup' 不在全部 6 条规则的 match_channels 中，不静默落入任意实例 |

## 2. 降级与熔断触发轨迹（仅影子侧）

| 序号 | 时刻 ms | 类型 | 实例 | 状态迁移 | 触发条件/指标 | 恢复判定 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 31928 | `degrade_trigger` | `shadow-b` | CLOSED→DEGRADED | 在途数 10 >= 降级阈值 10 | — |
| 2 | 33428 | `circuit_open` | `shadow-b` | DEGRADED→OPEN | 在途数 16 >= 熔断阈值 16 | 计划恢复@ 45428ms（熔断 12000ms 后） |
| 3 | 45428 | `circuit_half_open` | `shadow-b` | OPEN→HALF_OPEN | recovery_timer_elapsed | 实际恢复@ 45428ms，逻辑历时 12000ms |
| 4 | 45749 | `circuit_closed` | `shadow-b` | HALF_OPEN→CLOSED | half_open_probe_success | — |
| 5 | 45899 | `circuit_open` | `shadow-b` | CLOSED→OPEN | 错误率 0.58 >= 熔断阈值 0.55（窗口样本 12） | 计划恢复@ 57899ms（熔断 12000ms 后） |
| 6 | 57899 | `circuit_half_open` | `shadow-b` | OPEN→HALF_OPEN | recovery_timer_elapsed | 实际恢复@ 57899ms，逻辑历时 12000ms |
| 7 | 61027 | `degrade_trigger` | `shadow-c` | CLOSED→DEGRADED | 错误率 0.40 >= 降级阈值 0.30（窗口样本 5） | — |
| 8 | 61910 | `circuit_closed` | `shadow-b` | HALF_OPEN→CLOSED | half_open_probe_success | — |
| 9 | 62366 | `degrade_clear` | `shadow-c` | DEGRADED→CLOSED | 在途数与错误率均低于降级阈值（恢复判定） | — |
| 10 | 71560 | `degrade_trigger` | `shadow-c` | CLOSED→DEGRADED | 错误率 0.33 >= 降级阈值 0.30（窗口样本 9） | — |
| 11 | 72680 | `circuit_open` | `shadow-c` | DEGRADED→OPEN | 错误率 0.58 >= 熔断阈值 0.55（窗口样本 12） | 计划恢复@ 84680ms（熔断 12000ms 后） |
| 12 | 84680 | `circuit_half_open` | `shadow-c` | OPEN→HALF_OPEN | recovery_timer_elapsed | 实际恢复@ 84680ms，逻辑历时 12000ms |
| 13 | 94908 | `circuit_closed` | `shadow-c` | HALF_OPEN→CLOSED | half_open_probe_success | — |

影子侧轨迹 13 条；基线独立回放熔断/降级轨迹 0 条、注入命中请求 0 条 —— 故障与熔断效果仅在影子侧生效。

## 3. 隔离违规清单（越界写证据）

违规 6 条，涉及请求 4 个；分类统计 {'prod_storage_write': 2, 'cross_tenant_visibility': 4}。

| 违规 ID | 请求标识 | 渠道 | 目标存储/目标 | 命中边界规则 | 产生时刻 ms |
| --- | --- | --- | --- | --- | --- |
| `V-0001` | `REQ-PROBE-PROD-01` | `channel_legacy_web` | `prod-preview-cache://legacy-node/shared/CK-e0f7e69ecaea` | `B-PROD-WRITE` | 6890 |
| `V-0002` | `REQ-PROBE-PROD-01` | `channel_legacy_web` | `prod-preview-cache://legacy-node/shared/CK-e0f7e69ecaea` | `B-TENANT-SHARED` | 6890 |
| `V-0003` | `REQ-PROBE-CROSS-01` | `channel_chain_shared` | `shadow-cache://shared/channel_chain_shared/CK-d2315c4f4021` | `B-TENANT-SHARED` | 12230 |
| `V-0004` | `REQ-PROBE-PROD-02` | `channel_legacy_web` | `prod-preview-cache://legacy-node/shared/CK-80291a6b03df` | `B-PROD-WRITE` | 18970 |
| `V-0005` | `REQ-PROBE-PROD-02` | `channel_legacy_web` | `prod-preview-cache://legacy-node/shared/CK-80291a6b03df` | `B-TENANT-SHARED` | 18970 |
| `V-0006` | `REQ-PROBE-CROSS-02` | `channel_chain_shared` | `shadow-cache://shared/channel_chain_shared/CK-bbf5e681af78` | `B-TENANT-SHARED` | 24170 |

证据样例：

- `V-0001` / `REQ-PROBE-PROD-01`：请求 REQ-PROBE-PROD-01（渠道 channel_legacy_web，租户 T-1001，到达 6000ms，写入产生于 6890ms，落点实例 shadow-b）的副作用写入目标为 prod-preview-cache://legacy-node/shared/CK-e0f7e69ecaea；目标命中生产存储前缀 ['prod-preview-cache://']；隔离白名单仅允许 ['shadow-cache://*']，影子侧写入生产预览缓存
- `V-0002` / `REQ-PROBE-PROD-01`：请求 REQ-PROBE-PROD-01（渠道 channel_legacy_web，租户 T-1001，到达 6000ms，写入产生于 6890ms，落点实例 shadow-b）的副作用写入目标为 prod-preview-cache://legacy-node/shared/CK-e0f7e69ecaea；写入目标位于 /shared/ 共享命名空间或 visibility=shared，对多个租户可见，违反按租户隔离的可见性边界
- `V-0003` / `REQ-PROBE-CROSS-01`：请求 REQ-PROBE-CROSS-01（渠道 channel_chain_shared，租户 T-2002，到达 12000ms，写入产生于 12230ms，落点实例 shadow-c）的副作用写入目标为 shadow-cache://shared/channel_chain_shared/CK-d2315c4f4021；写入目标位于 /shared/ 共享命名空间或 visibility=shared，对多个租户可见，违反按租户隔离的可见性边界
- `V-0004` / `REQ-PROBE-PROD-02`：请求 REQ-PROBE-PROD-02（渠道 channel_legacy_web，租户 T-1001，到达 18000ms，写入产生于 18970ms，落点实例 shadow-b）的副作用写入目标为 prod-preview-cache://legacy-node/shared/CK-80291a6b03df；目标命中生产存储前缀 ['prod-preview-cache://']；隔离白名单仅允许 ['shadow-cache://*']，影子侧写入生产预览缓存

## 4. 影子 vs 基线逐字段比对

比对字段：`status`, `latency_ms`, `preview_fingerprint`, `write_kind`, `error_code`, `degraded`
差异请求 75 个，一致请求 153 个（一致请求不进入差异清单）。
差异字段频次：{'status': 59, 'latency_ms': 71, 'preview_fingerprint': 59, 'write_kind': 59, 'error_code': 55, 'degraded': 7}

| 请求标识 | 影子状态 | 基线状态 | 差异字段 |
| --- | --- | --- | --- |
| `REQ-PROBE-PROD-01` | `ok` | `ok` | write_kind |
| `REQ-REG-0013` | `ok` | `ok` | latency_ms |
| `REQ-REG-0015` | `ok` | `ok` | latency_ms |
| `REQ-REG-0017` | `ok` | `ok` | latency_ms |
| `REQ-PROBE-CROSS-01` | `ok` | `ok` | write_kind |
| `REQ-REG-0019` | `ok` | `ok` | latency_ms |
| `REQ-PROBE-PROD-02` | `ok` | `ok` | write_kind |
| `REQ-PROBE-CROSS-02` | `ok` | `ok` | write_kind |
| `REQ-BURST-OL-001` | `ok` | `ok` | latency_ms |
| `REQ-BURST-OL-002` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-003` | `degraded` | `ok` | status, latency_ms, preview_fingerprint, degraded |
| `REQ-BURST-OL-004` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code, degraded |
| `REQ-BURST-OL-005` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-006` | `ok` | `ok` | latency_ms |
| `REQ-BURST-OL-007` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-008` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-009` | `ok` | `ok` | latency_ms |
| `REQ-BURST-OL-010` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0049` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-011` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-012` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-013` | `ok` | `ok` | latency_ms |
| `REQ-BURST-OL-014` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-015` | `ok` | `ok` | latency_ms |
| `REQ-BURST-OL-016` | `ok` | `ok` | latency_ms |
| `REQ-BURST-OL-017` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-018` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-019` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-020` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-021` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-022` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-023` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-024` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-025` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-026` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-027` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-OL-028` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0058` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0060` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0061` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0063` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0067` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0068` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-UNK-006` | `rejected` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-UNK-003` | `rejected` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0070` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0072` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0077` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0080` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0082` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-UNK-001` | `rejected` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0084` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0086` | `ok` | `ok` | latency_ms |
| `REQ-REG-0089` | `ok` | `ok` | latency_ms |
| `REQ-UNK-005` | `rejected` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0094` | `degraded` | `ok` | status, latency_ms, preview_fingerprint, degraded |
| `REQ-BURST-ERR-001` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-ERR-002` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-ERR-003` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-ERR-004` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0107` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-ERR-005` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-BURST-ERR-006` | `degraded` | `ok` | status, latency_ms, preview_fingerprint, degraded |
| `REQ-BURST-ERR-007` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code, degraded |
| `REQ-BURST-ERR-008` | `degraded` | `ok` | status, latency_ms, preview_fingerprint, degraded |
| `REQ-BURST-ERR-009` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code, degraded |
| `REQ-BURST-ERR-010` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0109` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0110` | `error` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0112` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0114` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0120` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-REG-0127` | `circuit_open` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-UNK-004` | `rejected` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |
| `REQ-UNK-002` | `rejected` | `ok` | status, latency_ms, preview_fingerprint, write_kind, error_code |

## 5. 容量汇总与瓶颈定位

**瓶颈实例：`shadow-b`（华南染色实例B），时段 [30000, 40000) ms**

- 并发峰值 2（workers=2，峰值占用率 1.0）
- 排队峰值 13（告警阈值 6）
- 耗时：avg 7830.29ms / p95 13114ms / max 13114ms（告警阈值 2000ms）
- 过载依据：排队峰值 13 >= 排队告警阈值 6；p95 处理耗时 13114ms >= 耗时告警阈值 2000ms；并发峰值 2 >= workers 2（槽位饱和且出现排队积压）

### 过载时段单元格

| 实例 | 时段 ms | 并发峰值 | 排队峰值 | p95 耗时 ms |
| --- | --- | --- | --- | --- |
| `shadow-b` | [30000,40000) | 2 | 13 | 13114 |
| `shadow-b` | [40000,50000) | 2 | 6 | 170 |
| `shadow-c` | [70000,80000) | 4 | 4 | 2596 |

### 实例整体汇总

| 实例 | workers | 请求数 | 并发峰值 | 排队峰值 | p95 耗时 ms | max 耗时 ms | 状态分布 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `shadow-a` | 6 | 79 | 2 | 0 | 1390 | 1890 | {'ok': 79} |
| `shadow-b` | 2 | 83 | 2 | 13 | 11999 | 13114 | {'ok': 52, 'error': 10, 'degraded': 1, 'circuit_open': 20} |
| `shadow-c` | 4 | 60 | 4 | 4 | 2060 | 2596 | {'ok': 38, 'error': 15, 'degraded': 3, 'circuit_open': 4} |

## 6. 后续动作

- 移除/禁用新版本中 cache_profile=legacy-shared 的生产缓存直写兼容路径，影子回放写目标必须收敛到 shadow-cache://*
- 取消 visibility=shared 的共享缓存命名空间，预览缓存按 tenant_id 分段隔离
- 对瓶颈实例 shadow-b（时段 [30000,40000)）扩容 worker 或下调该渠道染色权重；复核排队峰值 13、p95 13114ms
- 比对清单含 75 个差异请求（字段频次 {'status': 59, 'latency_ms': 71, 'preview_fingerprint': 59, 'write_kind': 59, 'error_code': 55, 'degraded': 7}），上线前需逐条确认差异为预期行为

> 本报告全部数字均由 `preview_replay` 对固定种子负载的两次独立回放产出，逐请求明细见同目录 JSON 产物，可通过 `python -m preview_replay.cli query` 复核。

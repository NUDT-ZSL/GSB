# 船坞检测资料汇聚网关 —— 离线裁决报告

- 运行标识：`seed-smoke-n24-mc4-cc2-it90`
- 种子：`smoke`；事件数：24；逻辑推进终点：t=1476ms
- 连接池参数：最大连接数 `4`、每连接并发上限 `2`、空闲超时 `90ms`
- 输入文件哈希：`input_events.jsonl=ba25388f384c mapping.json=2fd65e12406e health.json=e019e82aa6fa pool_params.json=885ec4b387b9`

## 1. 总览

| 指标 | 数值 |
| --- | --- |
| ClientHello 解析成功 / 失败 | 20 / 4 |
| 路由成功 | 16 |
| 拒绝：服务名完全未登记 | 2 |
| 拒绝：服务已登记但无可用证书 | 2 |
| 池判定总数（复用+新建） | 17 |
| 复用判定 / 新建判定 | 9 / 8 |
| 等待入队次数（并发触顶） | 0 |
| 上游连接打开数 | 8 |
| 空闲超时回收连接数 | 6 |
| 瞬断关闭连接数 | 2 |
| 瞬断转投（成功 / 不可达） | 2 / 0 |

- 复用账目恒等：各后端复用次数之和=9，台账复用判定=9，一致=True。
- 容量不变量：全程峰值活跃连接=2（上限 4，未超限=True）；单连接峰值并发=2（上限 2，未超限=True）。

## 2. ClientHello 解析失败记录

| 连接编号 | 到达时刻 t(ms) | 失败分类 | 错误字节偏移 | 详情 |
| --- | --- | --- | --- | --- |
| C-00001 | 19 | 缺少 SNI 服务名 | 51 | ClientHello 扩展区中不存在 SNI(0x0000) 扩展 |
| C-00008 | 453 | 扩展长度与实际字节不符 | 55 | 扩展 type=0x0000 长度字段声明 290 字节，超出扩展区剩余 61 字节 |
| C-00016 | 625 | 服务名不是合法域名形态 | 62 | SNI 服务名 'trailing-.dock.local' 不符合合法域名形态（LDH 标签规则） |
| C-00018 | 771 | 扩展长度与实际字节不符 | 51 | 扩展总长度字段声明 81 字节，超出 ClientHello body 剩余 65 字节 |

## 3. 路由拒绝清单

| 连接编号 | 时刻 | SNI | 拒绝类别 | 归属后端 | 拒绝依据 |
| --- | --- | --- | --- | --- | --- |
| C-00005 | 197 | unknown.sonar.dockyard.local | 服务名完全未登记 | - | SNI='unknown.sonar.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00010 | 453 | legacy.scan.dockyard.local | 服务已登记但无可用证书条目 | BE-CONSOLIDATE | 服务 legacy.scan.dockyard.local 映射到 BE-CONSOLIDATE，但时刻 t=453 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP1-A', 'batch': 'legacy.scan/batch-2022', 'enabled': True, 'window': [0, 199], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-B', 'batch': 'legacy.scan/batch-2024-revoked', 'enabled': False, 'window': [399, 7980], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-C', 'batch': 'legacy.scan/batch-2026-future', 'enabled': True, 'window': [1596, 7980], 'usable_at_t': False}] |
| C-00019 | 771 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=771 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 7980], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 159], 'usable_at_t': False}] |
| C-00022 | 798 | portable.xray.dockyard.local | 服务名完全未登记 | - | SNI='portable.xray.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |

## 4. 瞬断转投清单

| 转投ID | 时刻 | 连接 | 触发 | 放弃后端 | 目标后端 | 原因 | 转投后等待(ms) | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XFER-0001 | 370 | C-00007 | outage_sweep | BE-HULL-ULTRA | BE-CONSOLIDATE | BACKEND_OUTAGE_FLAP | 0 | redirected |
| XFER-0002 | 453 | C-00009 | arrival_outage | BE-HULL-ULTRA | BE-ARCHIVE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 0 | redirected |

## 5. 后端复用效率账目与诊断

| 后端 | 权重 | 判定数 | 复用 | 新建 | 复用率 | 每连接均复用 | 空闲回收 | 瞬断关闭 | 触顶入队 | 最长等待ms | 峰值连接 | 峰值并发 | 转投出/入 | 转投最长等待ms | 证书拒绝 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BE-HULL-ULTRA | 5 | 5 | 3 | 2 | 0.600 | 1.5 | 1 | 1 | 0 | 0 | 1/4 | 2/8 | 2/0 | 0 | 0 |
| BE-HULL-IMAGE | 4 | 8 | 5 | 3 | 0.625 | 1.667 | 2 | 1 | 0 | 0 | 2/4 | 3/8 | 0/0 | 0 | 0 |
| BE-CONSOLIDATE | 3 | 3 | 1 | 2 | 0.333 | 0.5 | 2 | 0 | 0 | 0 | 1/4 | 2/8 | 0/1 | 0 | 1 |
| BE-ARCHIVE | 2 | 1 | 0 | 1 | 0.000 | 0.0 | 1 | 0 | 0 | 0 | 1/4 | 1/8 | 0/1 | 0 | 0 |
| BE-STANDBY | 1 | 0 | 0 | 0 | - | 0.0 | 0 | 0 | 0 | 0 | 0/4 | 0/8 | 0/0 | 0 | 1 |

### BE-HULL-ULTRA（船体超声检测汇聚后端）

- 诊断标签：`NONE`；主导结论：`HEALTHY`
- 结论：后端 BE-HULL-ULTRA 推进期内无显著拒绝/触顶/转投等待：复用 3/5 次判定，空闲回收 1 条连接，最长等待 0ms。
- 调参建议：维持当前映射与池参数，持续观察高峰时段指标。

### BE-HULL-IMAGE（船体图像检测汇聚后端）

- 诊断标签：`NONE`；主导结论：`HEALTHY`
- 结论：后端 BE-HULL-IMAGE 推进期内无显著拒绝/触顶/转投等待：复用 5/8 次判定，空闲回收 2 条连接，最长等待 0ms。
- 调参建议：维持当前映射与池参数，持续观察高峰时段指标。

### BE-CONSOLIDATE（检测资料综合后端）

- 诊断标签：`MAPPING_CERT_GAP`；主导结论：`MAPPING_CERT_GAP`
- 结论：主导成因：映射/证书缺失导致拒绝偏多（严重度评分 32.0）。归属该后端的“服务已登记但无可用证书”拒绝 1 条（占其映射事件 1/3=33.3%），这些连接未进入连接池。
- 调参建议：检查映射表证书批次的 enabled 标记与有效期窗口，补齐当前时刻可用证书，或修正未登记 SNI。

### BE-ARCHIVE（归档检索后端）

- 诊断标签：`NONE`；主导结论：`HEALTHY`
- 结论：后端 BE-ARCHIVE 推进期内无显著拒绝/触顶/转投等待：复用 0/1 次判定，空闲回收 1 条连接，最长等待 0ms。
- 调参建议：维持当前映射与池参数，持续观察高峰时段指标。

### BE-STANDBY（冷备接入后端）

- 诊断标签：`MAPPING_CERT_GAP`；主导结论：`MAPPING_CERT_GAP`
- 结论：主导成因：映射/证书缺失导致拒绝偏多（严重度评分 72.0）。归属该后端的“服务已登记但无可用证书”拒绝 1 条（占其映射事件 1/1=100.0%），这些连接未进入连接池。
- 调参建议：检查映射表证书批次的 enabled 标记与有效期窗口，补齐当前时刻可用证书，或修正未登记 SNI。

## 6. 全局诊断

解析失败 4 条（畸形 ClientHello，需终端侧排查）；服务名未登记拒绝 2 条（映射表缺 SNI）；有服务名但无可用证书拒绝 2 条（证书批次/有效期/启用标记问题，涉及后端 ['BE-CONSOLIDATE', 'BE-STANDBY']）；池容量压力后端 无；瞬断转投等待后端 无，不可达转投 0 条。建议按后端诊断分别调整映射证书与池参数，并使用 tools/compare_runs.py 对比参数调整前后账目。

## 7. 产物与复核

- 逐连接轨迹：`connection_traces.jsonl`（含解析、路由依据、池快照、转投链与最终归属）
- 有序裁决台账：`pool_events.jsonl`（连接开关、池判定、入队、完成、回收、转投）
- 连接生命周期：`connections.jsonl`（每条上游连接的空闲起止与关闭原因）
- 独立比对：`python tools/independent_pool_check.py <run_dir>`
- 参数对比：`python tools/compare_runs.py <run_dir_a> <run_dir_b>`

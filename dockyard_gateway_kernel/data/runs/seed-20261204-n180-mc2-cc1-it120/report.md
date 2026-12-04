# 船坞检测资料汇聚网关 —— 离线裁决报告

- 运行标识：`seed-20261204-n180-mc2-cc1-it120`
- 种子：`20261204`；事件数：180；逻辑推进终点：t=6266ms
- 连接池参数：最大连接数 `2`、每连接并发上限 `1`、空闲超时 `120ms`
- 输入文件哈希：`input_events.jsonl=53d052a7ecf7 mapping.json=95711650d46d health.json=b73ebacb581b pool_params.json=65e8e6a93022`

## 1. 总览

| 指标 | 数值 |
| --- | --- |
| ClientHello 解析成功 / 失败 | 151 / 29 |
| 路由成功 | 122 |
| 拒绝：服务名完全未登记 | 18 |
| 拒绝：服务已登记但无可用证书 | 11 |
| 池判定总数（复用+新建） | 123 |
| 复用判定 / 新建判定 | 67 / 56 |
| 等待入队次数（并发触顶） | 46 |
| 上游连接打开数 | 56 |
| 空闲超时回收连接数 | 55 |
| 瞬断关闭连接数 | 1 |
| 瞬断转投（成功 / 不可达） | 13 / 0 |

- 复用账目恒等：各后端复用次数之和=67，台账复用判定=67，一致=True。
- 容量不变量：全程峰值活跃连接=2（上限 2，未超限=True）；单连接峰值并发=1（上限 1，未超限=True）。

## 2. ClientHello 解析失败记录

| 连接编号 | 到达时刻 t(ms) | 失败分类 | 错误字节偏移 | 详情 |
| --- | --- | --- | --- | --- |
| C-00001 | 11 | 缺少 SNI 服务名 | 51 | ClientHello 扩展区中不存在 SNI(0x0000) 扩展 |
| C-00002 | 11 | 扩展长度与实际字节不符 | 55 | 扩展 type=0x0000 长度字段声明 290 字节，超出扩展区剩余 61 字节 |
| C-00004 | 11 | 服务名不是合法域名形态 | 62 | SNI 服务名 'trailing-.dock.local' 不符合合法域名形态（LDH 标签规则） |
| C-00006 | 110 | 扩展长度与实际字节不符 | 51 | 扩展总长度字段声明 81 字节，超出 ClientHello body 剩余 65 字节 |
| C-00012 | 312 | 缺少 SNI 服务名 | 79 | SNI 扩展存在但 ServerNameList 中没有 host_name(type=0) 条目 |
| C-00018 | 410 | ClientHello 结构截断 | 1 | Handshake 长度字段声明 body=106 字节，实际仅剩 51 字节 |
| C-00031 | 825 | 缺少 SNI 服务名 | 51 | ClientHello 扩展区中不存在 SNI(0x0000) 扩展 |
| C-00035 | 864 | 扩展长度与实际字节不符 | 55 | 扩展 type=0x0000 长度字段声明 290 字节，超出扩展区剩余 61 字节 |
| C-00038 | 996 | 服务名不是合法域名形态 | 62 | SNI 服务名 'trailing-.dock.local' 不符合合法域名形态（LDH 标签规则） |
| C-00053 | 1903 | 扩展长度与实际字节不符 | 51 | 扩展总长度字段声明 81 字节，超出 ClientHello body 剩余 65 字节 |
| C-00067 | 2440 | 缺少 SNI 服务名 | 79 | SNI 扩展存在但 ServerNameList 中没有 host_name(type=0) 条目 |
| C-00072 | 2440 | ClientHello 结构截断 | 1 | Handshake 长度字段声明 body=106 字节，实际仅剩 51 字节 |
| C-00087 | 2762 | 缺少 SNI 服务名 | 51 | ClientHello 扩展区中不存在 SNI(0x0000) 扩展 |
| C-00096 | 3261 | 扩展长度与实际字节不符 | 55 | 扩展 type=0x0000 长度字段声明 290 字节，超出扩展区剩余 61 字节 |
| C-00098 | 3364 | 服务名不是合法域名形态 | 62 | SNI 服务名 'trailing-.dock.local' 不符合合法域名形态（LDH 标签规则） |
| C-00103 | 3364 | 扩展长度与实际字节不符 | 51 | 扩展总长度字段声明 81 字节，超出 ClientHello body 剩余 65 字节 |
| C-00113 | 3404 | 缺少 SNI 服务名 | 79 | SNI 扩展存在但 ServerNameList 中没有 host_name(type=0) 条目 |
| C-00119 | 3514 | ClientHello 结构截断 | 1 | Handshake 长度字段声明 body=106 字节，实际仅剩 51 字节 |
| C-00125 | 3514 | 缺少 SNI 服务名 | 51 | ClientHello 扩展区中不存在 SNI(0x0000) 扩展 |
| C-00126 | 3646 | 扩展长度与实际字节不符 | 55 | 扩展 type=0x0000 长度字段声明 290 字节，超出扩展区剩余 61 字节 |
| C-00134 | 3810 | 服务名不是合法域名形态 | 62 | SNI 服务名 'trailing-.dock.local' 不符合合法域名形态（LDH 标签规则） |
| C-00137 | 3810 | 扩展长度与实际字节不符 | 51 | 扩展总长度字段声明 81 字节，超出 ClientHello body 剩余 65 字节 |
| C-00140 | 3940 | 缺少 SNI 服务名 | 79 | SNI 扩展存在但 ServerNameList 中没有 host_name(type=0) 条目 |
| C-00144 | 4013 | ClientHello 结构截断 | 1 | Handshake 长度字段声明 body=106 字节，实际仅剩 51 字节 |
| C-00145 | 4013 | 缺少 SNI 服务名 | 51 | ClientHello 扩展区中不存在 SNI(0x0000) 扩展 |
| C-00161 | 5157 | 扩展长度与实际字节不符 | 55 | 扩展 type=0x0000 长度字段声明 290 字节，超出扩展区剩余 61 字节 |
| C-00168 | 5303 | 服务名不是合法域名形态 | 62 | SNI 服务名 'trailing-.dock.local' 不符合合法域名形态（LDH 标签规则） |
| C-00176 | 5467 | 扩展长度与实际字节不符 | 51 | 扩展总长度字段声明 81 字节，超出 ClientHello body 剩余 65 字节 |
| C-00178 | 6036 | 缺少 SNI 服务名 | 79 | SNI 扩展存在但 ServerNameList 中没有 host_name(type=0) 条目 |

## 3. 路由拒绝清单

| 连接编号 | 时刻 | SNI | 拒绝类别 | 归属后端 | 拒绝依据 |
| --- | --- | --- | --- | --- | --- |
| C-00005 | 110 | new.terminal.dockyard.local | 服务名完全未登记 | - | SNI='new.terminal.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00017 | 410 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00043 | 1155 | portable.xray.dockyard.local | 服务名完全未登记 | - | SNI='portable.xray.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00046 | 1155 | portable.xray.dockyard.local | 服务名完全未登记 | - | SNI='portable.xray.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00050 | 1299 | unknown.sonar.dockyard.local | 服务名完全未登记 | - | SNI='unknown.sonar.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00051 | 1299 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=1299 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |
| C-00054 | 1946 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00055 | 1998 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00056 | 1998 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=1998 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |
| C-00059 | 2118 | legacy.scan.dockyard.local | 服务已登记但无可用证书条目 | BE-CONSOLIDATE | 服务 legacy.scan.dockyard.local 映射到 BE-CONSOLIDATE，但时刻 t=2118 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP1-A', 'batch': 'legacy.scan/batch-2022', 'enabled': True, 'window': [0, 1509], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-B', 'batch': 'legacy.scan/batch-2024-revoked', 'enabled': False, 'window': [3018, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-C', 'batch': 'legacy.scan/batch-2026-future', 'enabled': True, 'window': [12072, 60360], 'usable_at_t': False}] |
| C-00060 | 2118 | portable.xray.dockyard.local | 服务名完全未登记 | - | SNI='portable.xray.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00070 | 2440 | legacy.scan.dockyard.local | 服务已登记但无可用证书条目 | BE-CONSOLIDATE | 服务 legacy.scan.dockyard.local 映射到 BE-CONSOLIDATE，但时刻 t=2440 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP1-A', 'batch': 'legacy.scan/batch-2022', 'enabled': True, 'window': [0, 1509], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-B', 'batch': 'legacy.scan/batch-2024-revoked', 'enabled': False, 'window': [3018, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-C', 'batch': 'legacy.scan/batch-2026-future', 'enabled': True, 'window': [12072, 60360], 'usable_at_t': False}] |
| C-00071 | 2440 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=2440 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |
| C-00075 | 2541 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=2541 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |
| C-00082 | 2541 | new.terminal.dockyard.local | 服务名完全未登记 | - | SNI='new.terminal.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00089 | 2910 | legacy.scan.dockyard.local | 服务已登记但无可用证书条目 | BE-CONSOLIDATE | 服务 legacy.scan.dockyard.local 映射到 BE-CONSOLIDATE，但时刻 t=2910 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP1-A', 'batch': 'legacy.scan/batch-2022', 'enabled': True, 'window': [0, 1509], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-B', 'batch': 'legacy.scan/batch-2024-revoked', 'enabled': False, 'window': [3018, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-C', 'batch': 'legacy.scan/batch-2026-future', 'enabled': True, 'window': [12072, 60360], 'usable_at_t': False}] |
| C-00092 | 3063 | new.terminal.dockyard.local | 服务名完全未登记 | - | SNI='new.terminal.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00094 | 3179 | rover-07.field.dockyard.local | 服务名完全未登记 | - | SNI='rover-07.field.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00100 | 3364 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00102 | 3364 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00104 | 3364 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00110 | 3404 | legacy.scan.dockyard.local | 服务已登记但无可用证书条目 | BE-CONSOLIDATE | 服务 legacy.scan.dockyard.local 映射到 BE-CONSOLIDATE，但时刻 t=3404 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP1-A', 'batch': 'legacy.scan/batch-2022', 'enabled': True, 'window': [0, 1509], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-B', 'batch': 'legacy.scan/batch-2024-revoked', 'enabled': False, 'window': [3018, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP1-C', 'batch': 'legacy.scan/batch-2026-future', 'enabled': True, 'window': [12072, 60360], 'usable_at_t': False}] |
| C-00130 | 3646 | rover-07.field.dockyard.local | 服务名完全未登记 | - | SNI='rover-07.field.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00133 | 3810 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=3810 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |
| C-00150 | 5112 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=5112 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |
| C-00153 | 5157 | new.terminal.dockyard.local | 服务名完全未登记 | - | SNI='new.terminal.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00154 | 5157 | portable.xray.dockyard.local | 服务名完全未登记 | - | SNI='portable.xray.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00170 | 5467 | sensor.temp.dockyard.local | 服务名完全未登记 | - | SNI='sensor.temp.dockyard.local' 在服务名→证书/后端映射表中没有任何登记项 |
| C-00173 | 5467 | night.batch.dockyard.local | 服务已登记但无可用证书条目 | BE-STANDBY | 服务 night.batch.dockyard.local 映射到 BE-STANDBY，但时刻 t=5467 没有同时满足 enabled=true 且 not_before_t<=t<not_after_t 的证书；证书条目状态=[{'cert_id': 'CERT-GAP2-A', 'batch': 'night.batch/batch-2024-disabled', 'enabled': False, 'window': [0, 60360], 'usable_at_t': False}, {'cert_id': 'CERT-GAP2-B', 'batch': 'night.batch/batch-2023-expired', 'enabled': True, 'window': [0, 1207], 'usable_at_t': False}] |

## 4. 瞬断转投清单

| 转投ID | 时刻 | 连接 | 触发 | 放弃后端 | 目标后端 | 原因 | 转投后等待(ms) | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XFER-0001 | 2145 | C-00061 | outage_sweep | BE-HULL-IMAGE | BE-ARCHIVE | BACKEND_OUTAGE_FLAP | 0 | redirected |
| XFER-0002 | 2215 | C-00062 | arrival_outage | BE-HULL-IMAGE | BE-CONSOLIDATE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 0 | redirected |
| XFER-0003 | 2327 | C-00063 | arrival_outage | BE-HULL-ULTRA | BE-CONSOLIDATE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 0 | redirected |
| XFER-0004 | 2440 | C-00064 | arrival_outage | BE-STANDBY | BE-ARCHIVE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 0 | redirected |
| XFER-0005 | 2440 | C-00066 | arrival_outage | BE-HULL-ULTRA | BE-CONSOLIDATE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 6 | redirected |
| XFER-0006 | 2440 | C-00068 | arrival_outage | BE-HULL-ULTRA | BE-ARCHIVE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 0 | redirected |
| XFER-0007 | 2440 | C-00069 | arrival_outage | BE-HULL-ULTRA | BE-ARCHIVE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 73 | redirected |
| XFER-0008 | 2483 | C-00073 | arrival_outage | BE-HULL-ULTRA | BE-CONSOLIDATE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 9 | redirected |
| XFER-0009 | 2483 | C-00074 | arrival_outage | BE-HULL-IMAGE | BE-CONSOLIDATE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 79 | redirected |
| XFER-0010 | 2541 | C-00076 | arrival_outage | BE-HULL-IMAGE | BE-CONSOLIDATE | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 122 | redirected |
| XFER-0011 | 2541 | C-00077 | arrival_outage | BE-HULL-IMAGE | BE-HULL-ULTRA | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 0 | redirected |
| XFER-0012 | 2541 | C-00081 | arrival_outage | BE-STANDBY | BE-HULL-ULTRA | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 128 | redirected |
| XFER-0013 | 2587 | C-00084 | arrival_outage | BE-HULL-IMAGE | BE-HULL-ULTRA | PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL | 247 | redirected |

## 5. 后端复用效率账目与诊断

| 后端 | 权重 | 判定数 | 复用 | 新建 | 复用率 | 每连接均复用 | 空闲回收 | 瞬断关闭 | 触顶入队 | 最长等待ms | 峰值连接 | 峰值并发 | 转投出/入 | 转投最长等待ms | 证书拒绝 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BE-HULL-ULTRA | 5 | 44 | 35 | 9 | 0.795 | 3.889 | 9 | 0 | 31 | 658 | 2/2 | 2/2 | 5/3 | 247 | 0 |
| BE-HULL-IMAGE | 4 | 21 | 9 | 12 | 0.429 | 0.75 | 11 | 1 | 4 | 291 | 2/2 | 2/2 | 6/0 | 0 | 0 |
| BE-CONSOLIDATE | 3 | 29 | 18 | 11 | 0.621 | 1.636 | 11 | 0 | 10 | 249 | 2/2 | 2/2 | 0/6 | 122 | 4 |
| BE-ARCHIVE | 2 | 17 | 2 | 15 | 0.118 | 0.133 | 15 | 0 | 1 | 73 | 2/2 | 2/2 | 0/4 | 73 | 0 |
| BE-STANDBY | 1 | 12 | 3 | 9 | 0.250 | 0.333 | 9 | 0 | 0 | 0 | 2/2 | 2/2 | 2/0 | 0 | 7 |

### BE-HULL-ULTRA（船体超声检测汇聚后端）

- 诊断标签：`POOL_CAPACITY_INSUFFICIENT, OUTAGE_TRANSFER_WAIT`；主导结论：`POOL_CAPACITY_INSUFFICIENT`
- 结论：主导成因：连接池容量不足导致复用偏低与排队（严重度评分 197.9）。并发触顶入队 31 次，峰值连接 2/2，峰值并发 2/2，最长等待 658ms，复用率 0.795455，每连接平均复用 3.89 次；瞬断转投请求在该后端最长排队 247ms（转入 3 条），本后端作为瞬断源转出 5 条、不可达 0 条。 全部信号（按强度）：POOL_CAPACITY_INSUFFICIENT, OUTAGE_TRANSFER_WAIT。
- 调参建议：尝试调大 --max-connections 或 --max-concurrency；若回收频繁导致新建潮，可适当调大 --idle-timeout。

### BE-HULL-IMAGE（船体图像检测汇聚后端）

- 诊断标签：`POOL_CAPACITY_INSUFFICIENT`；主导结论：`POOL_CAPACITY_INSUFFICIENT`
- 结论：主导成因：连接池容量不足导致复用偏低与排队（严重度评分 52.5）。并发触顶入队 4 次，峰值连接 2/2，峰值并发 2/2，最长等待 291ms，复用率 0.428571，每连接平均复用 0.75 次；本后端发生瞬断并转出 6 条请求，转投后未在目标端形成显著等待。
- 调参建议：尝试调大 --max-connections 或 --max-concurrency；若回收频繁导致新建潮，可适当调大 --idle-timeout。

### BE-CONSOLIDATE（检测资料综合后端）

- 诊断标签：`MAPPING_CERT_GAP, POOL_CAPACITY_INSUFFICIENT, OUTAGE_TRANSFER_WAIT`；主导结论：`POOL_CAPACITY_INSUFFICIENT`
- 结论：主导成因：连接池容量不足导致复用偏低与排队（严重度评分 80.5）。归属该后端的“服务已登记但无可用证书”拒绝 4 条（占其映射事件 4/27=14.8%），这些连接未进入连接池；并发触顶入队 10 次，峰值连接 2/2，峰值并发 2/2，最长等待 249ms，复用率 0.62069，每连接平均复用 1.64 次；瞬断转投请求在该后端最长排队 122ms（转入 6 条），本后端作为瞬断源转出 0 条、不可达 0 条。 全部信号（按强度）：POOL_CAPACITY_INSUFFICIENT, MAPPING_CERT_GAP, OUTAGE_TRANSFER_WAIT。
- 调参建议：尝试调大 --max-connections 或 --max-concurrency；若回收频繁导致新建潮，可适当调大 --idle-timeout。

### BE-ARCHIVE（归档检索后端）

- 诊断标签：`POOL_CAPACITY_INSUFFICIENT, OUTAGE_TRANSFER_WAIT`；主导结论：`POOL_CAPACITY_INSUFFICIENT`
- 结论：主导成因：连接池容量不足导致复用偏低与排队（严重度评分 26.6）。并发触顶入队 1 次，峰值连接 2/2，峰值并发 2/2，最长等待 73ms，复用率 0.117647，每连接平均复用 0.13 次；瞬断转投请求在该后端最长排队 73ms（转入 4 条），本后端作为瞬断源转出 0 条、不可达 0 条。 全部信号（按强度）：POOL_CAPACITY_INSUFFICIENT, OUTAGE_TRANSFER_WAIT。
- 调参建议：尝试调大 --max-connections 或 --max-concurrency；若回收频繁导致新建潮，可适当调大 --idle-timeout。

### BE-STANDBY（冷备接入后端）

- 诊断标签：`MAPPING_CERT_GAP, POOL_CAPACITY_INSUFFICIENT`；主导结论：`MAPPING_CERT_GAP`
- 结论：主导成因：映射/证书缺失导致拒绝偏多（严重度评分 104.0）。归属该后端的“服务已登记但无可用证书”拒绝 7 条（占其映射事件 7/21=33.3%），这些连接未进入连接池；并发触顶入队 0 次，峰值连接 2/2，峰值并发 2/2，最长等待 0ms，复用率 0.25，每连接平均复用 0.33 次；本后端发生瞬断并转出 2 条请求，转投后未在目标端形成显著等待。 全部信号（按强度）：MAPPING_CERT_GAP, POOL_CAPACITY_INSUFFICIENT。
- 调参建议：检查映射表证书批次的 enabled 标记与有效期窗口，补齐当前时刻可用证书，或修正未登记 SNI。

## 6. 全局诊断

解析失败 29 条（畸形 ClientHello，需终端侧排查）；服务名未登记拒绝 18 条（映射表缺 SNI）；有服务名但无可用证书拒绝 11 条（证书批次/有效期/启用标记问题，涉及后端 ['BE-CONSOLIDATE', 'BE-STANDBY']）；池容量压力后端 ['BE-HULL-ULTRA', 'BE-HULL-IMAGE', 'BE-CONSOLIDATE', 'BE-ARCHIVE', 'BE-STANDBY']；瞬断转投等待后端 ['BE-HULL-ULTRA', 'BE-CONSOLIDATE', 'BE-ARCHIVE']，不可达转投 0 条。建议按后端诊断分别调整映射证书与池参数，并使用 tools/compare_runs.py 对比参数调整前后账目。

## 7. 产物与复核

- 逐连接轨迹：`connection_traces.jsonl`（含解析、路由依据、池快照、转投链与最终归属）
- 有序裁决台账：`pool_events.jsonl`（连接开关、池判定、入队、完成、回收、转投）
- 连接生命周期：`connections.jsonl`（每条上游连接的空闲起止与关闭原因）
- 独立比对：`python tools/independent_pool_check.py <run_dir>`
- 参数对比：`python tools/compare_runs.py <run_dir_a> <run_dir_b>`

# 触觉地图显存裁决容量报告

- 固定种子：`20261207`
- 逻辑时间范围：`0s–48s`（逐秒快照）
- 显存单位：`MiB`
- 排队规则：`priority DESC; waited_s DESC; enqueue_sequence ASC`
- 超时触发：`waited_s >= queue_timeout_s(6)`

## 总量与裁决计数

- 请求流非空行：`39`；合法请求：`30`；受理问题：`9`
- 到达时初裁：准入 `19`，排队 `10`，拒绝 `1`
- 累计曾准入：`26`；累计曾排队：`10`；队列提升：`7`
- 完成：`24`；合法请求最终拒绝：`6`；降级建议：`2`
- 配置回收在途请求：`2`；配置回收队列名额：`1`

## 显存峰值与守恒

- 全局峰值预留：`1024 MiB` @ `11s`
- 服务上限：`1024 MiB`；峰值利用率：`100.00%`
- 账本不变量：`通过`
- 预留事件合计：`6276 MiB`；释放事件合计：`6276 MiB`；期末账面：`0 MiB`

| 模型版本 | 峰值预留 MiB | 峰值时刻 s | 期末预留 MiB |
| --- | ---: | ---: | ---: |
| `haptic-tile-lite` | 192 | 11 | 0 |
| `haptic-tile-standard` | 480 | 8 | 0 |
| `haptic-tile-high` | 960 | 37 | 0 |

## 排队超时归因

| 原因 | 数量 | 含义 |
| --- | ---: | --- |
| 容量不足 (`CAPACITY_INSUFFICIENT`) | 1 | 超时时剩余显存仍小于请求需求，需扩容或降配。 |
| 配置变更回收 (`CONFIG_RECLAIMED`) | 1 | 配置变更提前回收该版本队列名额。 |
| 等待阈值过严 (`THRESHOLD_TOO_STRICT`) | 1 | 超时时刻已可容纳请求，但超时策略先于调度执行，阈值偏严。 |

| 请求 | 时刻 s | 模型 | 等待/阈值 s | 原因 | 需求/剩余 MiB | 降级目标 |
| --- | ---: | --- | --- | --- | --- | --- |
| `REQ-0017` | 18 | `haptic-tile-high` | 1/6 | 配置变更回收 | 352/1024 | - |
| `REQ-0021` | 30 | `haptic-tile-standard` | 6/6 | 容量不足 | 160/32 | haptic-tile-lite |
| `REQ-0026` | 43 | `haptic-tile-high` | 6/6 | 等待阈值过严 | 560/576 | haptic-tile-standard |

## 配置变更核对

- `CFG-001` @ `18s`：范围设备 `DEV-CFG-01`，模型 `haptic-tile-high`；回收在途 `1` 个、释放 `416 MiB`、回收队列 `1` 个；账面前后 `416 -> 0`，核对 `一致`。
- `CFG-002` @ `45s`：范围设备 `DEV-FINAL`，模型 `haptic-tile-standard`；回收在途 `1` 个、释放 `176 MiB`、回收队列 `0` 个；账面前后 `560 -> 384`，核对 `一致`。

## 非法请求受理清单

共 9 条字段问题，错误码分布：`{'E_META': 3, 'E_REQ': 6}`。

| 行号 | 请求 ID | 错误码 | 字段路径 | 说明 |
| ---: | --- | --- | --- | --- |
| 3 | `BAD-TILE-ZERO` | `E_REQ` | `/tile_count` | tile_count 必须是正整数（不接受 0、负数、字符串或布尔值） |
| 4 | `BAD-TILE-TYPE` | `E_REQ` | `/tile_count` | tile_count 必须是正整数（不接受 0、负数、字符串或布尔值） |
| 6 | `BAD-DEVICE-EMPTY` | `E_REQ` | `/device_id` | device_id 必须是非空字符串 |
| 7 | `BAD-DEVICE-MISSING` | `E_REQ` | `/device_id` | device_id 必须是非空字符串 |
| 9 | `BAD-MODEL-UNKNOWN` | `E_META` | `/model_version` | 模型版本 'haptic-tile-unknown' 未在显存声明中解析到 |
| 10 | `BAD-MODEL-NULL` | `E_META` | `/model_version` | model_version 必须是非空且可在模型声明中解析的版本 |
| 18 | `BAD-UNIT-GIB` | `E_META` | `/memory_unit` | 显存单位必须与模型声明一致为 MiB，实际为 'GiB' |
| 20 | `BAD-MEMORY-VALUE` | `E_REQ` | `/memory_demand_mib` | 显存需求字段必须是非负有限数值 |
| 21 | `BAD-JSON-L21` | `E_REQ` | `$` | 请求不是合法 JSON: Expecting property name enclosed in double quotes at char 129 |

## 运维建议

- **扩容与容量规划**：发现 1 个容量不足超时；峰值占用 1024 MiB / 上限 1024 MiB（100.0%）。建议提高显存上限、增加推理副本，或把高精度模型的瓦片系数/批量策略下调。
- **等待阈值调整**：发现 1 个等待阈值过严分支；这些请求在超时时刻已有足够显存。建议将 queue_timeout_s 适度延长，或在到达阈值时自动执行降级而不是直接拒绝。
- **配置变更灰度**：配置变更回收 2 个在途预留和 1 个队列名额。建议变更前先 drain 对应设备/版本，发布变更事件时附带影响窗口，并为受影响终端返回可重试或降级指令。
- **降级路由**：生成 2 条降级建议；建议部署 haptic-tile-lite/standard 兜底版本，并在客户端展示降精度瓦片与预计等待时间。

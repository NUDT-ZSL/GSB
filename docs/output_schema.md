# 输出字段说明

## `connections.json`

| 字段 | 含义 |
| --- | --- |
| `pores[]` | `pore_id`、中心 `center_px`、半径 `radius_px`、真值标签 `truth_label` |
| `throats[]` | `throat_id`、`width_px`、中心线 `centerline_px`、声明端孔隙 `end_pores` |
| `routes[]` | 每条管路的 `route_id`、`throat_id`、`pore_a`、`pore_b`、`expected_connected` 与真值分量 |
| `truth_components[]` | 真值连通簇及其所属孔隙/喉道 |
| `injection_gaps[]` | 缺口 ID、所属喉道、中心、预期断口两端与弧长比例 |
| `noise_generation` | 声明/实际噪点数、散点粒子数、伪桥尺寸和位置 |

## `manifest.json`

`config` 保存规范化参数；`component_fingerprints` 分别记录掩膜、真值标签、真值结构图和连接表的 SHA-256；`fingerprint` 对参数与上述内容做组合指纹。同参数、同种子重新运行必须得到相同 `fingerprint`。

## `topology_diff.json`

| 字段 | 含义 |
| --- | --- |
| `missing_connections[]` | 真值声明连通但骨架中缺失的管路，关联 `event_id` |
| `extra_connections[]` | 多个真值分量被同一骨架分量串联的额外连接 |
| `endpoint_ownership_mismatches[]` | 端点未落在声明孔隙，或归属到未声明的孔隙 |
| `summary` | 三类差异的数量与总条目数 |

每项均带稳定 `item_id`、`kind`、位置和 `event_id`，可与 `discontinuities.json` 交叉核算。

## `discontinuities.json`

| 字段 | 含义 |
| --- | --- |
| `breaks[]` | 断裂的端点对、位置、跨距、所属管路、声明缺口与归因证据 |
| `false_connections[]` | 同分量串联的不同喉道、桥接路径长度/位置、归因证据 |
| `attribution.code` | `NOISE_RESIDUE`、`SE_SCALE_INAPPROPRIATE` 或 `ORIGINAL_MASK_GAP` |

`breaks` 与 `false_connections` 的事件 ID 分别以 `BRK`、`FC` 开头，并在差异表、报告中被引用。

## `connectivity_report.json`

| 字段 | 含义 |
| --- | --- |
| `route_count` | 与 `connections.json` 管路数一致 |
| `routes[]` | 每条管路的连通布尔值、骨架路径长度、连通判定、可用性和不可用结构项 |
| `connectivity_verdict` | `CONNECTED_VALID`、`CONNECTED_WITH_FALSE_PATH`、`CONNECTED_WITH_OWNERSHIP_ERROR` 或 `DISCONNECTED` |
| `unusable_structural_items[]` | 断裂、伪连接、端点归属错误的 `event_id`/`diff_item_id`、原因与位置 |
| `overall_verdict` | `VALID_FOR_PERMEABILITY_SIMULATION` 或 `NOT_VALID_FOR_PERMEABILITY_SIMULATION` |

## `comparison_to_previous.json`

| 字段 | 含义 |
| --- | --- |
| `previous_round`, `current_round` | 对照轮次 |
| `route_comparisons[]` | 每条管路的上一轮/本轮连通、判定、路径长度和是否变化 |
| `changed_connections[]` | 连通判定（含可用性判定）发生变化的管路清单 |
| `topology_event_changes` | 伪连接/断裂的新增与移除事件 |

首轮没有上一轮时，`changed_connections` 为空，并给出首轮基准说明。

## `snapshot.json`

记录轮次、结构元素、输入/去噪掩膜/骨架指纹、全部工件相对路径、逐管路结论、断裂/伪连接事件及整体判定。`latest.json` 指向最高轮次，便于重新加载上一轮结论。

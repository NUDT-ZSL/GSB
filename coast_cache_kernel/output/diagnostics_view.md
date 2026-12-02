# 一致性差异诊断视图

- 缓存键行数: 15
- 出现 E_DIVERGE 的区域: R01, R02, R03, R04, R05
- 当前版本仍有差异的区域: R01, R03, R04, R05
- 结束时仍驻留的旧版本键: 0
- 运维判定: **TARGETED_REGION_CLEAR** — 当前版本存在 E_DIVERGE 差异区域 ['R01', 'R03', 'R04', 'R05']，建议按区域定向清缓存并核对观测/模型；旧版本差异键已随版本切换退役

| 区域 | 缓存键 | 模型版本 | 当前版本 | 最近命中时刻 | 缓存等级 | 直接推理等级 | 差异数 | 状态 | 建议动作 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R01 | `shoreline|R01|mv-2025-01` | mv-2025-01 | 否 | 2026-12-03T08:04:50.000+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 6 | DIVERGED | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R01 | `shoreline|R01|mv-2025-07` | mv-2025-07 | 否 | 2026-12-03T08:17:52.424+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 1 | DIVERGED | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R01 | `shoreline|R01|mv-2025-11` | mv-2025-11 | 是 | 2026-12-03T08:27:17.264+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 1 | DIVERGED | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R02 | `shoreline|R02|mv-2025-01` | mv-2025-01 | 否 | 2026-12-03T08:05:44.263+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 1 | DIVERGED | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R02 | `shoreline|R02|mv-2025-07` | mv-2025-07 | 否 | 2026-12-03T08:18:57.661+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 1 | DIVERGED | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R02 | `shoreline|R02|mv-2025-11` | mv-2025-11 | 是 | 2026-12-03T08:29:14.720+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 0 | CONSISTENT | KEEP: 一致且为当前版本 |
| R03 | `shoreline|R03|mv-2025-01` | mv-2025-01 | 否 | 2026-12-03T08:06:20.000+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 0 | RETIRED_VERSION_KEY | NO_ACTION: 旧版本键已退役 |
| R03 | `shoreline|R03|mv-2025-07` | mv-2025-07 | 否 | 2026-12-03T08:20:20.000+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 0 | RETIRED_VERSION_KEY | NO_ACTION: 旧版本键已退役 |
| R03 | `shoreline|R03|mv-2025-11` | mv-2025-11 | 是 | 2026-12-03T08:28:03.116+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 1 | DIVERGED | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R04 | `shoreline|R04|mv-2025-01` | mv-2025-01 | 否 | 2026-12-03T08:04:38.469+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 0 | RETIRED_VERSION_KEY | NO_ACTION: 旧版本键已退役 |
| R04 | `shoreline|R04|mv-2025-07` | mv-2025-07 | 是 | 2026-12-03T08:27:53.085+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 1 | DIVERGED | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R05 | `shoreline|R05|mv-2025-01` | mv-2025-01 | 否 | 2026-12-03T08:06:09.178+08:00 | 2 L2_MODERATE_CHANGE | 2 L2_MODERATE_CHANGE | 1 | DIVERGED | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R05 | `shoreline|R05|mv-2025-07` | mv-2025-07 | 是 | 2026-12-03T08:29:40.000+08:00 | 2 L2_MODERATE_CHANGE | 2 L2_MODERATE_CHANGE | 5 | DIVERGED | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R06 | `shoreline|R06|mv-2025-01` | mv-2025-01 | 否 | 2026-12-03T08:08:35.000+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 0 | RETIRED_VERSION_KEY | NO_ACTION: 旧版本键已退役 |
| R06 | `shoreline|R06|mv-2025-07` | mv-2025-07 | 是 | 2026-12-03T08:24:57.599+08:00 | 1 L1_MINOR_CHANGE | 1 L1_MINOR_CHANGE | 0 | CONSISTENT | KEEP: 一致且为当前版本 |

## 清空范围判定

当前版本存在 E_DIVERGE 差异区域 ['R01', 'R03', 'R04', 'R05']，建议按区域定向清缓存并核对观测/模型；旧版本差异键已随版本切换退役

## E_DIVERGE 差异明细（每个键最近一次）

| 区域 | 缓存键 | 所属版本 | 最近差异请求 | 缓存等级 | 直接推理等级 | 累计差异数 | 处置 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R01 | `shoreline|R01|mv-2025-01` | mv-2025-01 | REQ-0029 | L2 L2_MODERATE_CHANGE | L1 L1_MINOR_CHANGE | 6 | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R01 | `shoreline|R01|mv-2025-07` | mv-2025-07 | REQ-0135 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 1 | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R01 | `shoreline|R01|mv-2025-11` | mv-2025-11 | REQ-0177 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 1 | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R02 | `shoreline|R02|mv-2025-01` | mv-2025-01 | REQ-0027 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 1 | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R02 | `shoreline|R02|mv-2025-07` | mv-2025-07 | REQ-0081 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 1 | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R03 | `shoreline|R03|mv-2025-11` | mv-2025-11 | REQ-0194 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 1 | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R04 | `shoreline|R04|mv-2025-07` | mv-2025-07 | REQ-0098 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 1 | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |
| R05 | `shoreline|R05|mv-2025-01` | mv-2025-01 | REQ-0035 | L2 L2_MODERATE_CHANGE | L3 L3_SEVERE_CHANGE | 1 | NO_ACTION: 差异来自已退役旧版本键，随失效/驱逐清除 |
| R05 | `shoreline|R05|mv-2025-07` | mv-2025-07 | REQ-0229 | L1 L1_MINOR_CHANGE | L2 L2_MODERATE_CHANGE | 5 | TARGETED_CLEAR_REGION: 清理该区域当前版本键并复核观测 |

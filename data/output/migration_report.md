# 文化路线平台分层迁移报告

- 固定种子：`20261202`；统计截止时刻：`1796140800000`
- 衰减口径：`heat_score_raw descending, resource_id ascending`；系数 `2`，窗口 `86400000 ms`
- 热度阈值：`18`；每批带宽预算：`48.00 MiB`
- 事件数：`1363`；资源数：`35`；批次：`12`
- 对账结论：通过

## 层级容量与命中对比
| 层级 | 资源数量 | 占用字节 | 利用率 | 直接命中次数 | 请求占比 |
| --- | --- | --- | --- | --- | --- |
| 边缘缓存 (`edge`) | 9 → 5 | 152.98 MiB → 86.52 MiB | 119.52% → 67.59% | 273 → 778 (+505) | 20.03% → 57.08% (+0.370507) |
| 区域存储 (`regional`) | 16 → 10 | 185.14 MiB → 166.82 MiB | 36.16% → 32.58% | 915 → 304 (-611) | 67.13% → 22.30% (-0.448276) |
| 冷归档 (`archive`) | 10 → 20 | 702.60 MiB → 787.39 MiB | 34.31% → 38.45% | 175 → 281 (+106) | 12.84% → 20.62% (+0.077770) |

## 边缘缓存命中率
- 边缘直接命中：`273` → `778`，差值 `+505`
- 边缘命中率：`0.200293` → `0.570800`，差值 `+0.370507`
- 边缘未命中/回源：`1090` → `585`，差值 `-505`

## 热度排序 Top 15
| 资源标识 | 访问次数 | 最近访问时刻 | 热度分数 | 截止后访问 |
| --- | --- | --- | --- | --- |
| R-REG-VIDEO-HOT-02 | 204 | 1796140765388 | 120.792584 | 0 |
| R-REG-VIDEO-HOT-01 | 211 | 1796140784177 | 120.629016 | 0 |
| R-REG-VIDEO-HOT-03 | 150 | 1796140785439 | 89.603711 | 0 |
| R-REG-VIDEO-HOT-04 | 140 | 1796140764245 | 80.681499 | 0 |
| R-ARC-RECALL-01 | 73 | 1796148029803 | 55.395291 | 10 |
| R-ARC-RECALL-02 | 31 | 1796155220133 | 14.580115 | 12 |
| R-EDGE-AUDIO-08 | 36 | 1796118755180 | 4.988590 | 0 |
| R-EDGE-AUDIO-05 | 34 | 1796139630706 | 4.580331 | 0 |
| R-EDGE-AUDIO-02 | 21 | 1796112742705 | 3.931928 | 0 |
| R-EDGE-AUDIO-03 | 25 | 1796089593407 | 3.860696 | 0 |
| R-REG-AUDIO-03 | 32 | 1796137140926 | 3.266424 | 0 |
| R-EDGE-AUDIO-06 | 33 | 1796131000642 | 3.216154 | 0 |
| R-REG-AUDIO-01 | 21 | 1796132002247 | 3.112520 | 0 |
| R-EDGE-AUDIO-04 | 37 | 1796116411859 | 2.709295 | 0 |
| R-REG-AUDIO-05 | 27 | 1796117957955 | 2.260223 | 0 |

## 召回记录
| 优先级 | 资源标识 | 召回时刻 | 原层级 | 迁回目标 | 热度分数 |
| --- | --- | --- | --- | --- | --- |
| 1 | R-ARC-RECALL-01 | 1796148029803 | archive | edge | 55.395291 |
| 2 | R-ARC-RECALL-02 | 1796155220133 | archive | regional | 14.580115 |

## 批次计划执行摘要
| 批次 | 方向 | 类型 | 路径 | 资源数 | 字节总量 | 资源列表 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 迁出 | eviction | regional->archive | 6 | 45.60 MiB | R-REG-AUDIO-02, R-REG-META-02, R-REG-IMAGE-03, R-REG-AUDIO-06, R-REG-IMAGE-04, R-REG-META-01 |
| 2 | 迁出 | eviction | regional->archive | 4 | 39.40 MiB | R-REG-IMAGE-01, R-REG-AUDIO-04, R-REG-IMAGE-02, R-REG-AUDIO-05 |
| 3 | 迁出 | eviction | regional->archive | 2 | 25.44 MiB | R-REG-AUDIO-01, R-REG-AUDIO-03 |
| 4 | 迁出 | eviction | edge->regional | 2 | 34.62 MiB | R-EDGE-AUDIO-01, R-EDGE-AUDIO-07 |
| 5 | 迁出 | eviction | edge->regional | 2 | 33.94 MiB | R-EDGE-AUDIO-09, R-EDGE-AUDIO-04 |
| 6 | 迁出 | eviction | edge->regional | 2 | 33.22 MiB | R-EDGE-AUDIO-06, R-EDGE-AUDIO-03 |
| 7 | 迁出 | eviction | edge->regional | 2 | 32.62 MiB | R-EDGE-AUDIO-02, R-EDGE-AUDIO-05 |
| 8 | 迁出 | eviction | edge->regional | 1 | 18.58 MiB | R-EDGE-AUDIO-08 |
| 9 | 迁入 | promotion | regional->edge | 2 | 40.64 MiB | R-REG-VIDEO-HOT-02, R-REG-VIDEO-HOT-01 |
| 10 | 迁入 | promotion | regional->edge | 2 | 34.05 MiB | R-REG-VIDEO-HOT-03, R-REG-VIDEO-HOT-04 |
| 11 | 迁入 | recall | archive->edge | 1 | 11.83 MiB | R-ARC-RECALL-01 |
| 12 | 迁入 | recall | archive->regional | 1 | 13.84 MiB | R-ARC-RECALL-02 |

完整机器可读结果见 `data/output/migration_report.json`，逐项 CSV 见同目录文件。

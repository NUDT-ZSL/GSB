# 分析员回溯台账（由 data/ 下 JSONL 账目生成）

## 某条观测出现两个水位值的取舍回溯

策略：`last_wins`。同一顶层对象内解码后键名 `water_level` 的多次出现，
仅保留最后一次的值；此前出现的原始键 token 字节区间记入丢弃账目。

### 顶层观测 seq=2（字节区间 [266, 488)）

| 次序 | 键名 | 键 token 字节区间 | 键内容区间 | 值 | 值区间 | 裁决 | 依据 |
|---:|---|---|---|---|---|---|---|
| 3 | `water_level` | [328, 341) | [329, 340) | `11.80 (解析=11.8)` | [342, 347) | **dropped** | duplicate_key:last_wins:superseded_by_occ4 |
| 4 | `water_level` | [348, 361) | [349, 360) | `12.05 (解析=12.05)` | [362, 367) | **retained** | duplicate_key:last_wins:final_occurrence_occ4 |

- 丢弃记录：water_level 第 3 次出现，原始键字节 [328, 341)，被第 4 次覆盖；策略依据：声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 多字节还原）相同的多次出现，按出现次序仅保留最后一次；此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。

### 顶层观测 seq=6（字节区间 [999, 1114)）

| 次序 | 键名 | 键 token 字节区间 | 键内容区间 | 值 | 值区间 | 裁决 | 依据 |
|---:|---|---|---|---|---|---|---|
| 2 | `water_level` | [1019, 1032) | [1020, 1031) | `1.00 (解析=1.0)` | [1033, 1037) | **dropped** | duplicate_key:last_wins:superseded_by_occ4 |
| 3 | `water_level` | [1038, 1051) | [1039, 1050) | `2.00 (解析=2.0)` | [1052, 1056) | **dropped** | duplicate_key:last_wins:superseded_by_occ4 |
| 4 | `water_level` | [1057, 1070) | [1058, 1069) | `3.00 (解析=3.0)` | [1071, 1075) | **retained** | duplicate_key:last_wins:final_occurrence_occ4 |

- 丢弃记录：water_level 第 2 次出现，原始键字节 [1019, 1032)，被第 4 次覆盖；策略依据：声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 多字节还原）相同的多次出现，按出现次序仅保留最后一次；此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。

- 丢弃记录：water_level 第 3 次出现，原始键字节 [1038, 1051)，被第 4 次覆盖；策略依据：声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 多字节还原）相同的多次出现，按出现次序仅保留最后一次；此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。

### 顶层观测 seq=15（字节区间 [2097, 2377)）

| 次序 | 键名 | 键 token 字节区间 | 键内容区间 | 值 | 值区间 | 裁决 | 依据 |
|---:|---|---|---|---|---|---|---|
| 3 | `water_level` | [2159, 2172) | [2160, 2171) | `10.226 (解析=10.226)` | [2173, 2179) | **dropped** | duplicate_key:last_wins:superseded_by_occ5 |
| 4 | `water_level` | [2180, 2193) | [2181, 2192) | `10.726 (解析=10.726)` | [2194, 2200) | **dropped** | duplicate_key:last_wins:superseded_by_occ5 |
| 5 | `water_level` | [2201, 2214) | [2202, 2213) | `11.226 (解析=11.226)` | [2215, 2221) | **retained** | duplicate_key:last_wins:final_occurrence_occ5 |

- 丢弃记录：water_level 第 3 次出现，原始键字节 [2159, 2172)，被第 5 次覆盖；策略依据：声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 多字节还原）相同的多次出现，按出现次序仅保留最后一次；此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。

- 丢弃记录：water_level 第 4 次出现，原始键字节 [2180, 2193)，被第 5 次覆盖；策略依据：声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 多字节还原）相同的多次出现，按出现次序仅保留最后一次；此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。

### 顶层观测 seq=22（字节区间 [3370, 3568)）

| 次序 | 键名 | 键 token 字节区间 | 键内容区间 | 值 | 值区间 | 裁决 | 依据 |
|---:|---|---|---|---|---|---|---|
| 3 | `water_level` | [3432, 3445) | [3433, 3444) | `10.043 (解析=10.043)` | [3446, 3452) | **dropped** | duplicate_key:last_wins:superseded_by_occ4 |
| 4 | `water_level` | [3453, 3466) | [3454, 3465) | `10.543 (解析=10.543)` | [3467, 3473) | **retained** | duplicate_key:last_wins:final_occurrence_occ4 |

- 丢弃记录：water_level 第 3 次出现，原始键字节 [3432, 3445)，被第 4 次覆盖；策略依据：声明策略 last_wins：同一 JSON 对象内解码后键名（含转义还原与 UTF-8 多字节还原）相同的多次出现，按出现次序仅保留最后一次；此前各次出现标记 dropped 并记录原始键 token 字节区间与被哪个次序覆盖。

## 被拒超限对象（厂家问题段定位）

| 批次 | 方案 | 类别 | 被拒顶层起始 | 结束 | 违规开括号 | 深度/上限 | seq |
|---|---|---|---:|---:|---:|---|---:|
| master | whole_reference | `DEPTH_EXCEEDED` | 1495 | 1652 | 1636 | 9/8 | 10 |
| master | whole_reference | `DEPTH_EXCEEDED` | 1705 | 1872 | 1847 | 9/8 | 12 |
| master | whole_reference | `DEPTH_EXCEEDED` | 1915 | 2096 | 2057 | 9/8 | 14 |
| master | whole_reference | `DEPTH_EXCEEDED` | 48832 | 48990 | 48974 | 9/8 | 255 |
| master | whole_reference | `DEPTH_EXCEEDED` | 48991 | 49167 | 49134 | 9/8 | 256 |
| depth_injection | whole_reference | `DEPTH_EXCEEDED` | 106 | 264 | 248 | 9/8 | 3 |
| depth_injection | whole_reference | `DEPTH_EXCEEDED` | 371 | 539 | 514 | 9/8 | 6 |
| depth_injection | whole_reference | `DEPTH_EXCEEDED` | 646 | 820 | 789 | 9/8 | 9 |
| depth_injection | whole_reference | `DEPTH_EXCEEDED` | 927 | 1112 | 1071 | 9/8 | 12 |
| depth_injection | whole_reference | `DEPTH_EXCEEDED` | 1220 | 1411 | 1364 | 9/8 | 15 |
| depth_injection | whole_reference | `DEPTH_EXCEEDED` | 1520 | 1681 | 1663 | 9/8 | 18 |

## 截断边界记录

- [boundary:truncated_key_midname] `TRUNCATED_KEY` 起始字节 65，顶层起始 0：input truncated in the middle of a key name at EOF

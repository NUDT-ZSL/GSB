# 独立参考排队器核对报告（等待时长与准入顺序）

- 核对结论：**✅ 全部一致**
- 逐任务逐时刻比较点：308；检查点 main=74 / reference=74；任务数 main=38 / reference=38
- 不一致条目：0

## 逐任务等待时长与准入顺序对照

| 任务 | 主流程准入 | 参考准入 | 主流程等待 | 参考等待 | 主仪器 | 参考仪器 | 主状态 | 参考状态 | 结论 |
|---|---|---|---:|---:|---|---|---|---|---|
| `T-A01` | 45′/08:45 | 45′/08:45 | 0 | 0 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-A02` | 45′/08:45 | 45′/08:45 | 0 | 0 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-A03` | 55′/08:55 | 55′/08:55 | 10 | 10 | INST-MS-B | INST-MS-B | completed | completed | **一致** |
| `T-B01` | 60′/09:00 | 60′/09:00 | 4 | 4 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-B02` | 75′/09:15 | 75′/09:15 | 18 | 18 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-F001` | 181′/11:01 | 181′/11:01 | 7 | 7 | INST-MS-B | INST-MS-B | completed | completed | **一致** |
| `T-F002` | 156′/10:36 | 156′/10:36 | 0 | 0 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-F003` | 215′/11:35 | 215′/11:35 | 19 | 19 | INST-MS-B | INST-MS-B | completed | completed | **一致** |
| `T-F004` | 196′/11:16 | 196′/11:16 | 2 | 2 | INST-NMR-A | INST-NMR-A | completed | completed | **一致** |
| `T-F005` | 196′/11:16 | 196′/11:16 | 0 | 0 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-F006` | 191′/11:11 | 191′/11:11 | 1 | 1 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-F007` | 207′/11:27 | 207′/11:27 | 10 | 10 | INST-GC-B | INST-GC-B | completed | completed | **一致** |
| `T-F008` | 161′/10:41 | 161′/10:41 | 0 | 0 | INST-SEM-A | INST-SEM-A | completed | completed | **一致** |
| `T-F009` | 180′/11:00 | 180′/11:00 | 5 | 5 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-F010` | 155′/10:35 | 155′/10:35 | 7 | 7 | INST-GC-B | INST-GC-B | completed | completed | **一致** |
| `T-F011` | 178′/10:58 | 178′/10:58 | 0 | 0 | INST-SEM-A | INST-SEM-A | completed | completed | **一致** |
| `T-F012` | 160′/10:40 | 160′/10:40 | 0 | 0 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-F013` | 238′/11:58 | 238′/11:58 | 39 | 39 | INST-MULTI | INST-MULTI | completed | completed | **一致** |
| `T-F014` | 142′/10:22 | 142′/10:22 | 0 | 0 | INST-SEM-A | INST-SEM-A | completed | completed | **一致** |
| `T-F015` | 150′/10:30 | 150′/10:30 | 10 | 10 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-F016` | 200′/11:20 | 200′/11:20 | 43 | 43 | INST-NMR-A | INST-NMR-A | completed | completed | **一致** |
| `T-F017` | 179′/10:59 | 179′/10:59 | 19 | 19 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-F018` | 210′/11:30 | 210′/11:30 | 3 | 3 | INST-MULTI | INST-MULTI | completed | completed | **一致** |
| `T-F019` | 156′/10:36 | 156′/10:36 | 0 | 0 | INST-MS-B | INST-MS-B | completed | completed | **一致** |
| `T-F020` | 230′/11:50 | 230′/11:50 | 64 | 64 | INST-NMR-A | INST-NMR-A | completed | completed | **一致** |
| `T-F021` | 232′/11:52 | 232′/11:52 | 0 | 0 | INST-SEM-A | INST-SEM-A | completed | completed | **一致** |
| `T-F022` | 156′/10:36 | 156′/10:36 | 0 | 0 | INST-MS-A | INST-MS-A | completed | completed | **一致** |
| `T-F023` | 217′/11:37 | 217′/11:37 | 0 | 0 | INST-SEM-A | INST-SEM-A | completed | completed | **一致** |
| `T-G01` | 100′/09:40 | 100′/09:40 | 0 | 0 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-G02` | 100′/09:40 | 100′/09:40 | 0 | 0 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-G03` | 180′/11:00 | 180′/11:00 | 80 | 80 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-G04` | 125′/10:05 | 125′/10:05 | 7 | 7 | INST-GC-B | INST-GC-B | completed | completed | **一致** |
| `T-G05` | 177′/10:57 | 177′/10:57 | 58 | 58 | INST-GC-B | INST-GC-B | completed | completed | **一致** |
| `T-P0` | 130′/10:10 | 130′/10:10 | 2 | 2 | INST-GC-A | INST-GC-A | completed | completed | **一致** |
| `T-Q01` | 88′/09:28 | 88′/09:28 | 0 | 0 | INST-MULTI | INST-MULTI | completed | completed | **一致** |
| `T-Q02` | 96′/09:36 | 96′/09:36 | 0 | 0 | INST-NMR-A | INST-NMR-A | completed | completed | **一致** |
| `T-Q03` | 188′/11:08 | 188′/11:08 | 91 | 91 | INST-MULTI | INST-MULTI | completed | completed | **一致** |
| `T-Q04` | 229′/11:49 | 229′/11:49 | 69 | 69 | INST-NMR-A | INST-NMR-A | completed | completed | **一致** |

## 全局准入顺序对照

| 序 | 主流程 (任务@时刻→仪器) | 参考器 (任务@时刻→仪器) | 一致 |
|---:|---|---|:---:|
| 1 | `T-A01`@45→`INST-MS-A` | `T-A01`@45→`INST-MS-A` | ✅ |
| 2 | `T-A02`@45→`INST-MS-A` | `T-A02`@45→`INST-MS-A` | ✅ |
| 3 | `T-A03`@55→`INST-MS-B` | `T-A03`@55→`INST-MS-B` | ✅ |
| 4 | `T-B01`@60→`INST-MS-A` | `T-B01`@60→`INST-MS-A` | ✅ |
| 5 | `T-B02`@75→`INST-MS-A` | `T-B02`@75→`INST-MS-A` | ✅ |
| 6 | `T-Q01`@88→`INST-MULTI` | `T-Q01`@88→`INST-MULTI` | ✅ |
| 7 | `T-Q02`@96→`INST-NMR-A` | `T-Q02`@96→`INST-NMR-A` | ✅ |
| 8 | `T-G01`@100→`INST-GC-A` | `T-G01`@100→`INST-GC-A` | ✅ |
| 9 | `T-G02`@100→`INST-GC-A` | `T-G02`@100→`INST-GC-A` | ✅ |
| 10 | `T-G04`@125→`INST-GC-B` | `T-G04`@125→`INST-GC-B` | ✅ |
| 11 | `T-P0`@130→`INST-GC-A` | `T-P0`@130→`INST-GC-A` | ✅ |
| 12 | `T-F014`@142→`INST-SEM-A` | `T-F014`@142→`INST-SEM-A` | ✅ |
| 13 | `T-F015`@150→`INST-GC-A` | `T-F015`@150→`INST-GC-A` | ✅ |
| 14 | `T-F010`@155→`INST-GC-B` | `T-F010`@155→`INST-GC-B` | ✅ |
| 15 | `T-F019`@156→`INST-MS-B` | `T-F019`@156→`INST-MS-B` | ✅ |
| 16 | `T-F022`@156→`INST-MS-A` | `T-F022`@156→`INST-MS-A` | ✅ |
| 17 | `T-F002`@156→`INST-MS-A` | `T-F002`@156→`INST-MS-A` | ✅ |
| 18 | `T-F012`@160→`INST-MS-A` | `T-F012`@160→`INST-MS-A` | ✅ |
| 19 | `T-F008`@161→`INST-SEM-A` | `T-F008`@161→`INST-SEM-A` | ✅ |
| 20 | `T-G05`@177→`INST-GC-B` | `T-G05`@177→`INST-GC-B` | ✅ |
| 21 | `T-F011`@178→`INST-SEM-A` | `T-F011`@178→`INST-SEM-A` | ✅ |
| 22 | `T-F017`@179→`INST-GC-A` | `T-F017`@179→`INST-GC-A` | ✅ |
| 23 | `T-F009`@180→`INST-GC-A` | `T-F009`@180→`INST-GC-A` | ✅ |
| 24 | `T-G03`@180→`INST-GC-A` | `T-G03`@180→`INST-GC-A` | ✅ |
| 25 | `T-F001`@181→`INST-MS-B` | `T-F001`@181→`INST-MS-B` | ✅ |
| 26 | `T-Q03`@188→`INST-MULTI` | `T-Q03`@188→`INST-MULTI` | ✅ |
| 27 | `T-F006`@191→`INST-MS-A` | `T-F006`@191→`INST-MS-A` | ✅ |
| 28 | `T-F004`@196→`INST-NMR-A` | `T-F004`@196→`INST-NMR-A` | ✅ |
| 29 | `T-F005`@196→`INST-MS-A` | `T-F005`@196→`INST-MS-A` | ✅ |
| 30 | `T-F016`@200→`INST-NMR-A` | `T-F016`@200→`INST-NMR-A` | ✅ |
| 31 | `T-F007`@207→`INST-GC-B` | `T-F007`@207→`INST-GC-B` | ✅ |
| 32 | `T-F018`@210→`INST-MULTI` | `T-F018`@210→`INST-MULTI` | ✅ |
| 33 | `T-F003`@215→`INST-MS-B` | `T-F003`@215→`INST-MS-B` | ✅ |
| 34 | `T-F023`@217→`INST-SEM-A` | `T-F023`@217→`INST-SEM-A` | ✅ |
| 35 | `T-Q04`@229→`INST-NMR-A` | `T-Q04`@229→`INST-NMR-A` | ✅ |
| 36 | `T-F020`@230→`INST-NMR-A` | `T-F020`@230→`INST-NMR-A` | ✅ |
| 37 | `T-F021`@232→`INST-SEM-A` | `T-F021`@232→`INST-SEM-A` | ✅ |
| 38 | `T-F013`@238→`INST-MULTI` | `T-F013`@238→`INST-MULTI` | ✅ |

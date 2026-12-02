# 逐任务调度裁决与队列位置报告

- 运行标识：`main`；种子：`20261203`；模式：`main`
- 逻辑检查点 74 个；裁决记录 234 条；准入 38 个任务
- 时间线结束仍未准入：0 个（全部任务均已准入并完成）

## 边界场景核对

| 边界 | 时刻 | 观测证据 | 结论 |
|---|---:|---|---|
| 容量恰好不足（t=45，3 任务 / 2 槽） | 45 | T-A01->INST-MS-A@45, T-A02->INST-MS-A@45, T-A03 排队(rank_no=3, 轮后位置=1)，t=55 BASE-MS-B1 完成释放 INST-MS-B 槽位，T-A03 当轮准入 INST-MS-B（等待 10 分钟） | ✅ 覆盖 |
| 同优先级等待时长接近（t=125，等待 7′ vs 6′，1 个释放槽） | 125 | t=125 BASE-GC-B1 释放 INST-GC-B 唯一空闲槽；GC 组内 T-G04(P2,waited=7,rank=2) 凭更长等待准入 INST-GC-B；T-G05(P2,waited=6,rank=3) 因槽满排队；T-G03(P3,waited=25) 优先级更低；全局队列同刻还含跨能力任务 T-Q03 | ✅ 覆盖 |

## 准入顺序（含目标仪器与能力校验）

| 准入序 | 任务 | 时刻(逻辑/时钟) | 等待(分) | 仪器 | 能力 | 优先级 | 轮内名次 |
|---:|---|---|---:|---|---|---|---:|
| 1 | `T-A01` | 45′/08:45 | 0 | `INST-MS-A` | CAP-MS | L2 | 1 |
| 2 | `T-A02` | 45′/08:45 | 0 | `INST-MS-A` | CAP-MS | L2 | 2 |
| 3 | `T-A03` | 55′/08:55 | 10 | `INST-MS-B` | CAP-MS | L2 | 1 |
| 4 | `T-B01` | 60′/09:00 | 4 | `INST-MS-A` | CAP-MS | L2 | 1 |
| 5 | `T-B02` | 75′/09:15 | 18 | `INST-MS-A` | CAP-MS | L2 | 1 |
| 6 | `T-Q01` | 88′/09:28 | 0 | `INST-MULTI` | CAP-NMR | L3 | 1 |
| 7 | `T-Q02` | 96′/09:36 | 0 | `INST-NMR-A` | CAP-NMR | L3 | 1 |
| 8 | `T-G01` | 100′/09:40 | 0 | `INST-GC-A` | CAP-GC | L1 | 2 |
| 9 | `T-G02` | 100′/09:40 | 0 | `INST-GC-A` | CAP-GC | L1 | 3 |
| 10 | `T-G04` | 125′/10:05 | 7 | `INST-GC-B` | CAP-GC | L2 | 2 |
| 11 | `T-P0` | 130′/10:10 | 2 | `INST-GC-A` | CAP-GC | L4 | 1 |
| 12 | `T-F014` | 142′/10:22 | 0 | `INST-SEM-A` | CAP-SEM | L4 | 2 |
| 13 | `T-F015` | 150′/10:30 | 10 | `INST-GC-A` | CAP-GC | L4 | 1 |
| 14 | `T-F010` | 155′/10:35 | 7 | `INST-GC-B` | CAP-GC | L3 | 1 |
| 15 | `T-F019` | 156′/10:36 | 0 | `INST-MS-B` | CAP-MS | L4 | 1 |
| 16 | `T-F022` | 156′/10:36 | 0 | `INST-MS-A` | CAP-MS | L4 | 2 |
| 17 | `T-F002` | 156′/10:36 | 0 | `INST-MS-A` | CAP-MS | L1 | 6 |
| 18 | `T-F012` | 160′/10:40 | 0 | `INST-MS-A` | CAP-MS | L3 | 1 |
| 19 | `T-F008` | 161′/10:41 | 0 | `INST-SEM-A` | CAP-SEM | L2 | 6 |
| 20 | `T-G05` | 177′/10:57 | 58 | `INST-GC-B` | CAP-GC | L2 | 3 |
| 21 | `T-F011` | 178′/10:58 | 0 | `INST-SEM-A` | CAP-SEM | L3 | 2 |
| 22 | `T-F017` | 179′/10:59 | 19 | `INST-GC-A` | CAP-GC | L2 | 4 |
| 23 | `T-F009` | 180′/11:00 | 5 | `INST-GC-A` | CAP-GC | L2 | 6 |
| 24 | `T-G03` | 180′/11:00 | 80 | `INST-GC-A` | CAP-GC | L1 | 7 |
| 25 | `T-F001` | 181′/11:01 | 7 | `INST-MS-B` | CAP-MS | L3 | 1 |
| 26 | `T-Q03` | 188′/11:08 | 91 | `INST-MULTI` | CAP-NMR | L2 | 1 |
| 27 | `T-F006` | 191′/11:11 | 1 | `INST-MS-A` | CAP-MS | L2 | 4 |
| 28 | `T-F004` | 196′/11:16 | 2 | `INST-NMR-A` | CAP-NMR | L3 | 1 |
| 29 | `T-F005` | 196′/11:16 | 0 | `INST-MS-A` | CAP-MS | L3 | 2 |
| 30 | `T-F016` | 200′/11:20 | 43 | `INST-NMR-A` | CAP-NMR | L2 | 2 |
| 31 | `T-F007` | 207′/11:27 | 10 | `INST-GC-B` | CAP-GC | L4 | 1 |
| 32 | `T-F018` | 210′/11:30 | 3 | `INST-MULTI` | CAP-NMR | L3 | 1 |
| 33 | `T-F003` | 215′/11:35 | 19 | `INST-MS-B` | CAP-MS | L2 | 3 |
| 34 | `T-F023` | 217′/11:37 | 0 | `INST-SEM-A` | CAP-SEM | L3 | 1 |
| 35 | `T-Q04` | 229′/11:49 | 69 | `INST-NMR-A` | CAP-NMR | L2 | 1 |
| 36 | `T-F020` | 230′/11:50 | 64 | `INST-NMR-A` | CAP-NMR | L2 | 1 |
| 37 | `T-F021` | 232′/11:52 | 0 | `INST-SEM-A` | CAP-SEM | L3 | 1 |
| 38 | `T-F013` | 238′/11:58 | 39 | `INST-MULTI` | CAP-NMR | L1 | 1 |

## 逐任务裁决与等待时长

| 任务 | 预约 | 能力 | 优先级(原始→等级) | 提交 | 准入 | 等待 | 仪器 | 结束 | 状态 | 排队轮次 |
|---|---|---|---|---|---|---:|---|---|---|---:|
| `T-A01` | R-ANALYTICS | CAP-MS | P2→L2 | 45′/08:45 | 45′/08:45 | 0 | INST-MS-A | 75′/09:15 | completed | 0 |
| `T-A02` | R-ANALYTICS | CAP-MS | P2→L2 | 45′/08:45 | 45′/08:45 | 0 | INST-MS-A | 75′/09:15 | completed | 0 |
| `T-A03` | R-ANALYTICS | CAP-MS | P2→L2 | 45′/08:45 | 55′/08:55 | 10 | INST-MS-B | 85′/09:25 | completed | 1 |
| `T-B01` | R-ANALYTICS | CAP-MS | P2→L2 | 56′/08:56 | 60′/09:00 | 4 | INST-MS-A | 80′/09:20 | completed | 2 |
| `T-B02` | R-ANALYTICS | CAP-MS | P2→L2 | 57′/08:57 | 75′/09:15 | 18 | INST-MS-A | 95′/09:35 | completed | 3 |
| `T-F001` | R-ANALYTICS | CAP-MS | P1→L3 | 174′/10:54 | 181′/11:01 | 7 | INST-MS-B | 215′/11:35 | completed | 6 |
| `T-F002` | R-ANALYTICS | CAP-MS | P3→L1 | 156′/10:36 | 156′/10:36 | 0 | INST-MS-A | 225′/11:45 | completed | 0 |
| `T-F003` | R-ANALYTICS | CAP-MS | P2→L2 | 196′/11:16 | 215′/11:35 | 19 | INST-MS-B | 274′/12:34 | completed | 6 |
| `T-F004` | R-BIO | CAP-NMR | P1→L3 | 194′/11:14 | 196′/11:16 | 2 | INST-NMR-A | 230′/11:50 | completed | 2 |
| `T-F005` | R-ANALYTICS | CAP-MS | P1→L3 | 196′/11:16 | 196′/11:16 | 0 | INST-MS-A | 244′/12:04 | completed | 0 |
| `T-F006` | R-ANALYTICS | CAP-MS | P2→L2 | 190′/11:10 | 191′/11:11 | 1 | INST-MS-A | 254′/12:14 | completed | 1 |
| `T-F007` | R-BIO | CAP-GC | P0→L4 | 197′/11:17 | 207′/11:27 | 10 | INST-GC-B | 222′/11:42 | completed | 3 |
| `T-F008` | R-MATERIALS | CAP-SEM | P2→L2 | 161′/10:41 | 161′/10:41 | 0 | INST-SEM-A | 195′/11:15 | completed | 0 |
| `T-F009` | R-BIO | CAP-GC | P2→L2 | 175′/10:55 | 180′/11:00 | 5 | INST-GC-A | 250′/12:10 | completed | 4 |
| `T-F010` | R-BIO | CAP-GC | P1→L3 | 148′/10:28 | 155′/10:35 | 7 | INST-GC-B | 177′/10:57 | completed | 2 |
| `T-F011` | R-MATERIALS | CAP-SEM | P1→L3 | 178′/10:58 | 178′/10:58 | 0 | INST-SEM-A | 241′/12:01 | completed | 0 |
| `T-F012` | R-ANALYTICS | CAP-MS | P1→L3 | 160′/10:40 | 160′/10:40 | 0 | INST-MS-A | 193′/11:13 | completed | 0 |
| `T-F013` | R-BIO | CAP-NMR | P3→L1 | 199′/11:19 | 238′/11:58 | 39 | INST-MULTI | 292′/12:52 | completed | 11 |
| `T-F014` | R-MATERIALS | CAP-SEM | P0→L4 | 142′/10:22 | 142′/10:22 | 0 | INST-SEM-A | 188′/11:08 | completed | 0 |
| `T-F015` | R-BIO | CAP-GC | P0→L4 | 140′/10:20 | 150′/10:30 | 10 | INST-GC-A | 179′/10:59 | completed | 3 |
| `T-F016` | R-BIO | CAP-NMR | P2→L2 | 157′/10:37 | 200′/11:20 | 43 | INST-NMR-A | 229′/11:49 | completed | 21 |
| `T-F017` | R-BIO | CAP-GC | P2→L2 | 160′/10:40 | 179′/10:59 | 19 | INST-GC-A | 225′/11:45 | completed | 8 |
| `T-F018` | R-BIO | CAP-NMR | P1→L3 | 207′/11:27 | 210′/11:30 | 3 | INST-MULTI | 238′/11:58 | completed | 1 |
| `T-F019` | R-ANALYTICS | CAP-MS | P0→L4 | 156′/10:36 | 156′/10:36 | 0 | INST-MS-B | 181′/11:01 | completed | 0 |
| `T-F020` | R-BIO | CAP-NMR | P2→L2 | 166′/10:46 | 230′/11:50 | 64 | INST-NMR-A | 264′/12:24 | completed | 26 |
| `T-F021` | R-MATERIALS | CAP-SEM | P1→L3 | 232′/11:52 | 232′/11:52 | 0 | INST-SEM-A | 284′/12:44 | completed | 0 |
| `T-F022` | R-ANALYTICS | CAP-MS | P0→L4 | 156′/10:36 | 156′/10:36 | 0 | INST-MS-A | 191′/11:11 | completed | 0 |
| `T-F023` | R-MATERIALS | CAP-SEM | P1→L3 | 217′/11:37 | 217′/11:37 | 0 | INST-SEM-A | 266′/12:26 | completed | 0 |
| `T-G01` | R-BIO | CAP-GC | P3→L1 | 100′/09:40 | 100′/09:40 | 0 | INST-GC-A | 180′/11:00 | completed | 0 |
| `T-G02` | R-BIO | CAP-GC | P3→L1 | 100′/09:40 | 100′/09:40 | 0 | INST-GC-A | 180′/11:00 | completed | 0 |
| `T-G03` | R-BIO | CAP-GC | P3→L1 | 100′/09:40 | 180′/11:00 | 80 | INST-GC-A | 260′/12:20 | completed | 23 |
| `T-G04` | R-BIO | CAP-GC | P2→L2 | 118′/09:58 | 125′/10:05 | 7 | INST-GC-B | 155′/10:35 | completed | 2 |
| `T-G05` | R-BIO | CAP-GC | P2→L2 | 119′/09:59 | 177′/10:57 | 58 | INST-GC-B | 207′/11:27 | completed | 17 |
| `T-P0` | R-BIO | CAP-GC | P0→L4 | 128′/10:08 | 130′/10:10 | 2 | INST-GC-A | 150′/10:30 | completed | 1 |
| `T-Q01` | R-CHEM | CAP-NMR | P1→L3 | 88′/09:28 | 88′/09:28 | 0 | INST-MULTI | 188′/11:08 | completed | 0 |
| `T-Q02` | R-CHEM | CAP-NMR | P1→L3 | 96′/09:36 | 96′/09:36 | 0 | INST-NMR-A | 196′/11:16 | completed | 0 |
| `T-Q03` | R-CHEM | CAP-NMR | P2→L2 | 97′/09:37 | 188′/11:08 | 91 | INST-MULTI | 308′/13:08 | completed | 26 |
| `T-Q04` | R-CHEM | CAP-NMR | P2→L2 | 160′/10:40 | 229′/11:49 | 69 | INST-NMR-A | 259′/12:19 | completed | 27 |

## 关键检查点队列快照（存在等待任务的时刻）

| 时刻 | 触发事件序号 | 本轮准入 | 轮后队列（位置:任务） |
|---:|---|---|---|
| 45 (08:45) | 8,9,10 | T-A01,T-A02 | 1:T-A03 |
| 55 (08:55) | 11 | T-A03 | - |
| 56 (08:56) | 12 | - | 1:T-B01 |
| 57 (08:57) | 13 | - | 1:T-B01 2:T-B02 |
| 60 (09:00) | 14 | T-B01 | 1:T-B02 |
| 70 (09:10) | 15,16 | - | 1:T-B02 |
| 75 (09:15) | 派生完成 | T-B02 | - |
| 88 (09:28) | 18 | T-Q01 | - |
| 96 (09:36) | 20 | T-Q02 | - |
| 97 (09:37) | 21 | - | 1:T-Q03 |
| 100 (09:40) | 22,23,24 | T-G01,T-G02 | 1:T-Q03 2:T-G03 |
| 110 (09:50) | 25 | - | 1:T-Q03 2:T-G03 |
| 118 (09:58) | 26 | - | 1:T-Q03 2:T-G04 3:T-G03 |
| 119 (09:59) | 27 | - | 1:T-Q03 2:T-G04 3:T-G05 4:T-G03 |
| 125 (10:05) | 28 | T-G04 | 1:T-Q03 2:T-G05 3:T-G03 |
| 128 (10:08) | 29 | - | 1:T-P0 2:T-Q03 3:T-G05 4:T-G03 |
| 130 (10:10) | 30 | T-P0 | 1:T-Q03 2:T-G05 3:T-G03 |
| 140 (10:20) | 31 | - | 1:T-F015 2:T-Q03 3:T-G05 4:T-G03 |
| 142 (10:22) | 32 | T-F014 | 1:T-F015 2:T-Q03 3:T-G05 4:T-G03 |
| 148 (10:28) | 33 | - | 1:T-F015 2:T-F010 3:T-Q03 4:T-G05 5:T-G03 |
| 150 (10:30) | 34 | T-F015 | 1:T-F010 2:T-Q03 3:T-G05 4:T-G03 |
| 155 (10:35) | 派生完成 | T-F010 | 1:T-Q03 2:T-G05 3:T-G03 |
| 156 (10:36) | 35,36,37 | T-F019,T-F022,T-F002 | 1:T-Q03 2:T-G05 3:T-G03 |
| 157 (10:37) | 38 | - | 1:T-Q03 2:T-G05 3:T-F016 4:T-G03 |
| 160 (10:40) | 39,40,41,42 | T-F012 | 1:T-Q03 2:T-G05 3:T-F016 4:T-F017 5:T-Q04 6:T-G03 |
| 161 (10:41) | 43 | T-F008 | 1:T-Q03 2:T-G05 3:T-F016 4:T-F017 5:T-Q04 6:T-G03 |
| 166 (10:46) | 44 | - | 1:T-Q03 2:T-G05 3:T-F016 4:T-F017 5:T-Q04 6:T-F020 7:T-G03 |
| 170 (10:50) | 45 | - | 1:T-Q03 2:T-G05 3:T-F016 4:T-F017 5:T-Q04 6:T-F020 7:T-G03 |
| 174 (10:54) | 46 | - | 1:T-F001 2:T-Q03 3:T-G05 4:T-F016 5:T-F017 6:T-Q04 7:T-F020 8:T-G03 |
| 175 (10:55) | 47 | - | 1:T-F001 2:T-Q03 3:T-G05 4:T-F016 5:T-F017 6:T-Q04 7:T-F020 8:T-F009 9:T-G03 |
| 177 (10:57) | 派生完成 | T-G05 | 1:T-F001 2:T-Q03 3:T-F016 4:T-F017 5:T-Q04 6:T-F020 7:T-F009 8:T-G03 |
| 178 (10:58) | 48 | T-F011 | 1:T-F001 2:T-Q03 3:T-F016 4:T-F017 5:T-Q04 6:T-F020 7:T-F009 8:T-G03 |
| 179 (10:59) | 派生完成 | T-F017 | 1:T-F001 2:T-Q03 3:T-F016 4:T-Q04 5:T-F020 6:T-F009 7:T-G03 |
| 180 (11:00) | 49 | T-F009,T-G03 | 1:T-F001 2:T-Q03 3:T-F016 4:T-Q04 5:T-F020 |
| 181 (11:01) | 派生完成 | T-F001 | 1:T-Q03 2:T-F016 3:T-Q04 4:T-F020 |
| 188 (11:08) | 派生完成 | T-Q03 | 1:T-F016 2:T-Q04 3:T-F020 |
| 190 (11:10) | 50 | - | 1:T-F016 2:T-Q04 3:T-F020 4:T-F006 |
| 191 (11:11) | 派生完成 | T-F006 | 1:T-F016 2:T-Q04 3:T-F020 |
| 193 (11:13) | 派生完成 | - | 1:T-F016 2:T-Q04 3:T-F020 |
| 194 (11:14) | 51 | - | 1:T-F004 2:T-F016 3:T-Q04 4:T-F020 |
| 195 (11:15) | 派生完成 | - | 1:T-F004 2:T-F016 3:T-Q04 4:T-F020 |
| 196 (11:16) | 52,53 | T-F004,T-F005 | 1:T-F016 2:T-Q04 3:T-F020 4:T-F003 |
| 197 (11:17) | 54 | - | 1:T-F007 2:T-F016 3:T-Q04 4:T-F020 5:T-F003 |
| 199 (11:19) | 55 | - | 1:T-F007 2:T-F016 3:T-Q04 4:T-F020 5:T-F003 6:T-F013 |
| 200 (11:20) | 56 | T-F016 | 1:T-F007 2:T-Q04 3:T-F020 4:T-F003 5:T-F013 |
| 207 (11:27) | 57 | T-F007 | 1:T-F018 2:T-Q04 3:T-F020 4:T-F003 5:T-F013 |
| 210 (11:30) | 58 | T-F018 | 1:T-Q04 2:T-F020 3:T-F003 4:T-F013 |
| 215 (11:35) | 派生完成 | T-F003 | 1:T-Q04 2:T-F020 3:T-F013 |
| 217 (11:37) | 59 | T-F023 | 1:T-Q04 2:T-F020 3:T-F013 |
| 222 (11:42) | 派生完成 | - | 1:T-Q04 2:T-F020 3:T-F013 |
| 225 (11:45) | 派生完成 | - | 1:T-Q04 2:T-F020 3:T-F013 |
| 229 (11:49) | 派生完成 | T-Q04 | 1:T-F020 2:T-F013 |
| 230 (11:50) | 派生完成 | T-F020 | 1:T-F013 |
| 232 (11:52) | 60 | T-F021 | 1:T-F013 |
| 238 (11:58) | 派生完成 | T-F013 | - |

## 排队依据留痕（锚点任务全部轮次）


### `T-A03`
- t=45：queue，rank_no=3，queue_position=1，waited=0，key=[-2, 0, 45, 'T-A03']；依据：排队等待：no_free_slot:CAP-MS；组合排序 rank_no=3，rank_key=[-2, 0, 45, 'T-A03']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=55：admit，rank_no=1，queue_position=-，waited=10，key=[-2, -10, 45, 'T-A03']；依据：立即调度至 INST-MS-B（能力覆盖 CAP-MS）；组合排序 rank_no=1，rank_key=[-2, -10, 45, 'T-A03']；优先级 P2->L2，已等待 10 分钟

### `T-B01`
- t=56：queue，rank_no=1，queue_position=1，waited=0，key=[-2, 0, 56, 'T-B01']；依据：排队等待：no_free_slot:CAP-MS；组合排序 rank_no=1，rank_key=[-2, 0, 56, 'T-B01']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=57：queue，rank_no=1，queue_position=1，waited=1，key=[-2, -1, 56, 'T-B01']；依据：排队等待：no_free_slot:CAP-MS；组合排序 rank_no=1，rank_key=[-2, -1, 56, 'T-B01']；优先级 P2->L2，已等待 1 分钟，按同一规则参与下一轮重排
- t=60：admit，rank_no=1，queue_position=-，waited=4，key=[-2, -4, 56, 'T-B01']；依据：立即调度至 INST-MS-A（能力覆盖 CAP-MS）；组合排序 rank_no=1，rank_key=[-2, -4, 56, 'T-B01']；优先级 P2->L2，已等待 4 分钟

### `T-B02`
- t=57：queue，rank_no=2，queue_position=2，waited=0，key=[-2, 0, 57, 'T-B02']；依据：排队等待：no_free_slot:CAP-MS；组合排序 rank_no=2，rank_key=[-2, 0, 57, 'T-B02']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=60：queue，rank_no=2，queue_position=1，waited=3，key=[-2, -3, 57, 'T-B02']；依据：排队等待：no_free_slot:CAP-MS；组合排序 rank_no=2，rank_key=[-2, -3, 57, 'T-B02']；优先级 P2->L2，已等待 3 分钟，按同一规则参与下一轮重排
- t=70：queue，rank_no=1，queue_position=1，waited=13，key=[-2, -13, 57, 'T-B02']；依据：排队等待：no_free_slot:CAP-MS；组合排序 rank_no=1，rank_key=[-2, -13, 57, 'T-B02']；优先级 P2->L2，已等待 13 分钟，按同一规则参与下一轮重排
- t=75：admit，rank_no=1，queue_position=-，waited=18，key=[-2, -18, 57, 'T-B02']；依据：立即调度至 INST-MS-A（能力覆盖 CAP-MS）；组合排序 rank_no=1，rank_key=[-2, -18, 57, 'T-B02']；优先级 P2->L2，已等待 18 分钟

### `T-G03`
- t=100：queue，rank_no=4，queue_position=2，waited=0，key=[-1, 0, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, 0, 100, 'T-G03']；优先级 P3->L1，已等待 0 分钟，按同一规则参与下一轮重排
- t=110：queue，rank_no=2，queue_position=2，waited=10，key=[-1, -10, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-1, -10, 100, 'T-G03']；优先级 P3->L1，已等待 10 分钟，按同一规则参与下一轮重排
- t=118：queue，rank_no=3，queue_position=3，waited=18，key=[-1, -18, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-1, -18, 100, 'T-G03']；优先级 P3->L1，已等待 18 分钟，按同一规则参与下一轮重排
- t=119：queue，rank_no=4，queue_position=4，waited=19，key=[-1, -19, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -19, 100, 'T-G03']；优先级 P3->L1，已等待 19 分钟，按同一规则参与下一轮重排
- t=125：queue，rank_no=4，queue_position=3，waited=25，key=[-1, -25, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -25, 100, 'T-G03']；优先级 P3->L1，已等待 25 分钟，按同一规则参与下一轮重排
- t=128：queue，rank_no=4，queue_position=4，waited=28，key=[-1, -28, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -28, 100, 'T-G03']；优先级 P3->L1，已等待 28 分钟，按同一规则参与下一轮重排
- t=130：queue，rank_no=4，queue_position=3，waited=30，key=[-1, -30, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -30, 100, 'T-G03']；优先级 P3->L1，已等待 30 分钟，按同一规则参与下一轮重排
- t=140：queue，rank_no=4，queue_position=4，waited=40，key=[-1, -40, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -40, 100, 'T-G03']；优先级 P3->L1，已等待 40 分钟，按同一规则参与下一轮重排
- t=142：queue，rank_no=5，queue_position=4，waited=42，key=[-1, -42, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=5，rank_key=[-1, -42, 100, 'T-G03']；优先级 P3->L1，已等待 42 分钟，按同一规则参与下一轮重排
- t=148：queue，rank_no=5，queue_position=5，waited=48，key=[-1, -48, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=5，rank_key=[-1, -48, 100, 'T-G03']；优先级 P3->L1，已等待 48 分钟，按同一规则参与下一轮重排
- t=150：queue，rank_no=5，queue_position=4，waited=50，key=[-1, -50, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=5，rank_key=[-1, -50, 100, 'T-G03']；优先级 P3->L1，已等待 50 分钟，按同一规则参与下一轮重排
- t=155：queue，rank_no=4，queue_position=3，waited=55，key=[-1, -55, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -55, 100, 'T-G03']；优先级 P3->L1，已等待 55 分钟，按同一规则参与下一轮重排
- t=156：queue，rank_no=5，queue_position=3，waited=56，key=[-1, -56, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=5，rank_key=[-1, -56, 100, 'T-G03']；优先级 P3->L1，已等待 56 分钟，按同一规则参与下一轮重排
- t=157：queue，rank_no=4，queue_position=4，waited=57，key=[-1, -57, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-1, -57, 100, 'T-G03']；优先级 P3->L1，已等待 57 分钟，按同一规则参与下一轮重排
- t=160：queue，rank_no=7，queue_position=6，waited=60，key=[-1, -60, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=7，rank_key=[-1, -60, 100, 'T-G03']；优先级 P3->L1，已等待 60 分钟，按同一规则参与下一轮重排
- t=161：queue，rank_no=7，queue_position=6，waited=61，key=[-1, -61, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=7，rank_key=[-1, -61, 100, 'T-G03']；优先级 P3->L1，已等待 61 分钟，按同一规则参与下一轮重排
- t=166：queue，rank_no=7，queue_position=7，waited=66，key=[-1, -66, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=7，rank_key=[-1, -66, 100, 'T-G03']；优先级 P3->L1，已等待 66 分钟，按同一规则参与下一轮重排
- t=170：queue，rank_no=7，queue_position=7，waited=70，key=[-1, -70, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=7，rank_key=[-1, -70, 100, 'T-G03']；优先级 P3->L1，已等待 70 分钟，按同一规则参与下一轮重排
- t=174：queue，rank_no=8，queue_position=8，waited=74，key=[-1, -74, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=8，rank_key=[-1, -74, 100, 'T-G03']；优先级 P3->L1，已等待 74 分钟，按同一规则参与下一轮重排
- t=175：queue，rank_no=9，queue_position=9，waited=75，key=[-1, -75, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=9，rank_key=[-1, -75, 100, 'T-G03']；优先级 P3->L1，已等待 75 分钟，按同一规则参与下一轮重排
- t=177：queue，rank_no=9，queue_position=8，waited=77，key=[-1, -77, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=9，rank_key=[-1, -77, 100, 'T-G03']；优先级 P3->L1，已等待 77 分钟，按同一规则参与下一轮重排
- t=178：queue，rank_no=9，queue_position=8，waited=78，key=[-1, -78, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=9，rank_key=[-1, -78, 100, 'T-G03']；优先级 P3->L1，已等待 78 分钟，按同一规则参与下一轮重排
- t=179：queue，rank_no=8，queue_position=7，waited=79，key=[-1, -79, 100, 'T-G03']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=8，rank_key=[-1, -79, 100, 'T-G03']；优先级 P3->L1，已等待 79 分钟，按同一规则参与下一轮重排
- t=180：admit，rank_no=7，queue_position=-，waited=80，key=[-1, -80, 100, 'T-G03']；依据：立即调度至 INST-GC-A（能力覆盖 CAP-GC）；组合排序 rank_no=7，rank_key=[-1, -80, 100, 'T-G03']；优先级 P3->L1，已等待 80 分钟

### `T-G04`
- t=118：queue，rank_no=2，queue_position=2，waited=0，key=[-2, 0, 118, 'T-G04']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-2, 0, 118, 'T-G04']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=119：queue，rank_no=2，queue_position=2，waited=1，key=[-2, -1, 118, 'T-G04']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-2, -1, 118, 'T-G04']；优先级 P2->L2，已等待 1 分钟，按同一规则参与下一轮重排
- t=125：admit，rank_no=2，queue_position=-，waited=7，key=[-2, -7, 118, 'T-G04']；依据：立即调度至 INST-GC-B（能力覆盖 CAP-GC）；组合排序 rank_no=2，rank_key=[-2, -7, 118, 'T-G04']；优先级 P2->L2，已等待 7 分钟

### `T-G05`
- t=119：queue，rank_no=3，queue_position=3，waited=0，key=[-2, 0, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, 0, 119, 'T-G05']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=125：queue，rank_no=3，queue_position=2，waited=6，key=[-2, -6, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -6, 119, 'T-G05']；优先级 P2->L2，已等待 6 分钟，按同一规则参与下一轮重排
- t=128：queue，rank_no=3，queue_position=3，waited=9，key=[-2, -9, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -9, 119, 'T-G05']；优先级 P2->L2，已等待 9 分钟，按同一规则参与下一轮重排
- t=130：queue，rank_no=3，queue_position=2，waited=11，key=[-2, -11, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -11, 119, 'T-G05']；优先级 P2->L2，已等待 11 分钟，按同一规则参与下一轮重排
- t=140：queue，rank_no=3，queue_position=3，waited=21，key=[-2, -21, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -21, 119, 'T-G05']；优先级 P2->L2，已等待 21 分钟，按同一规则参与下一轮重排
- t=142：queue，rank_no=4，queue_position=3，waited=23，key=[-2, -23, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-2, -23, 119, 'T-G05']；优先级 P2->L2，已等待 23 分钟，按同一规则参与下一轮重排
- t=148：queue，rank_no=4，queue_position=4，waited=29，key=[-2, -29, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-2, -29, 119, 'T-G05']；优先级 P2->L2，已等待 29 分钟，按同一规则参与下一轮重排
- t=150：queue，rank_no=4，queue_position=3，waited=31，key=[-2, -31, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-2, -31, 119, 'T-G05']；优先级 P2->L2，已等待 31 分钟，按同一规则参与下一轮重排
- t=155：queue，rank_no=3，queue_position=2，waited=36，key=[-2, -36, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -36, 119, 'T-G05']；优先级 P2->L2，已等待 36 分钟，按同一规则参与下一轮重排
- t=156：queue，rank_no=4，queue_position=2，waited=37，key=[-2, -37, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=4，rank_key=[-2, -37, 119, 'T-G05']；优先级 P2->L2，已等待 37 分钟，按同一规则参与下一轮重排
- t=157：queue，rank_no=2，queue_position=2，waited=38，key=[-2, -38, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-2, -38, 119, 'T-G05']；优先级 P2->L2，已等待 38 分钟，按同一规则参与下一轮重排
- t=160：queue，rank_no=3，queue_position=2，waited=41，key=[-2, -41, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -41, 119, 'T-G05']；优先级 P2->L2，已等待 41 分钟，按同一规则参与下一轮重排
- t=161：queue，rank_no=2，queue_position=2，waited=42，key=[-2, -42, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-2, -42, 119, 'T-G05']；优先级 P2->L2，已等待 42 分钟，按同一规则参与下一轮重排
- t=166：queue，rank_no=2，queue_position=2，waited=47，key=[-2, -47, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-2, -47, 119, 'T-G05']；优先级 P2->L2，已等待 47 分钟，按同一规则参与下一轮重排
- t=170：queue，rank_no=2，queue_position=2，waited=51，key=[-2, -51, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=2，rank_key=[-2, -51, 119, 'T-G05']；优先级 P2->L2，已等待 51 分钟，按同一规则参与下一轮重排
- t=174：queue，rank_no=3，queue_position=3，waited=55，key=[-2, -55, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -55, 119, 'T-G05']；优先级 P2->L2，已等待 55 分钟，按同一规则参与下一轮重排
- t=175：queue，rank_no=3，queue_position=3，waited=56，key=[-2, -56, 119, 'T-G05']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=3，rank_key=[-2, -56, 119, 'T-G05']；优先级 P2->L2，已等待 56 分钟，按同一规则参与下一轮重排
- t=177：admit，rank_no=3，queue_position=-，waited=58，key=[-2, -58, 119, 'T-G05']；依据：立即调度至 INST-GC-B（能力覆盖 CAP-GC）；组合排序 rank_no=3，rank_key=[-2, -58, 119, 'T-G05']；优先级 P2->L2，已等待 58 分钟

### `T-P0`
- t=128：queue，rank_no=1，queue_position=1，waited=0，key=[-4, 0, 128, 'T-P0']；依据：排队等待：no_free_slot:CAP-GC；组合排序 rank_no=1，rank_key=[-4, 0, 128, 'T-P0']；优先级 P0->L4，已等待 0 分钟，按同一规则参与下一轮重排
- t=130：admit，rank_no=1，queue_position=-，waited=2，key=[-4, -2, 128, 'T-P0']；依据：立即调度至 INST-GC-A（能力覆盖 CAP-GC）；组合排序 rank_no=1，rank_key=[-4, -2, 128, 'T-P0']；优先级 P0->L4，已等待 2 分钟

### `T-Q02`
- t=96：admit，rank_no=1，queue_position=-，waited=0，key=[-3, 0, 96, 'T-Q02']；依据：立即调度至 INST-NMR-A（能力覆盖 CAP-NMR）；组合排序 rank_no=1，rank_key=[-3, 0, 96, 'T-Q02']；优先级 P1->L3，已等待 0 分钟

### `T-Q03`
- t=97：queue，rank_no=1，queue_position=1，waited=0，key=[-2, 0, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, 0, 97, 'T-Q03']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=100：queue，rank_no=1，queue_position=1，waited=3，key=[-2, -3, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -3, 97, 'T-Q03']；优先级 P2->L2，已等待 3 分钟，按同一规则参与下一轮重排
- t=110：queue，rank_no=1，queue_position=1，waited=13，key=[-2, -13, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -13, 97, 'T-Q03']；优先级 P2->L2，已等待 13 分钟，按同一规则参与下一轮重排
- t=118：queue，rank_no=1，queue_position=1，waited=21，key=[-2, -21, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -21, 97, 'T-Q03']；优先级 P2->L2，已等待 21 分钟，按同一规则参与下一轮重排
- t=119：queue，rank_no=1，queue_position=1，waited=22，key=[-2, -22, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -22, 97, 'T-Q03']；优先级 P2->L2，已等待 22 分钟，按同一规则参与下一轮重排
- t=125：queue，rank_no=1，queue_position=1，waited=28，key=[-2, -28, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -28, 97, 'T-Q03']；优先级 P2->L2，已等待 28 分钟，按同一规则参与下一轮重排
- t=128：queue，rank_no=2，queue_position=2，waited=31，key=[-2, -31, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -31, 97, 'T-Q03']；优先级 P2->L2，已等待 31 分钟，按同一规则参与下一轮重排
- t=130：queue，rank_no=2，queue_position=1，waited=33，key=[-2, -33, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -33, 97, 'T-Q03']；优先级 P2->L2，已等待 33 分钟，按同一规则参与下一轮重排
- t=140：queue，rank_no=2，queue_position=2，waited=43，key=[-2, -43, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -43, 97, 'T-Q03']；优先级 P2->L2，已等待 43 分钟，按同一规则参与下一轮重排
- t=142：queue，rank_no=3，queue_position=2，waited=45，key=[-2, -45, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -45, 97, 'T-Q03']；优先级 P2->L2，已等待 45 分钟，按同一规则参与下一轮重排
- t=148：queue，rank_no=3，queue_position=3，waited=51，key=[-2, -51, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -51, 97, 'T-Q03']；优先级 P2->L2，已等待 51 分钟，按同一规则参与下一轮重排
- t=150：queue，rank_no=3，queue_position=2，waited=53，key=[-2, -53, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -53, 97, 'T-Q03']；优先级 P2->L2，已等待 53 分钟，按同一规则参与下一轮重排
- t=155：queue，rank_no=2，queue_position=1，waited=58，key=[-2, -58, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -58, 97, 'T-Q03']；优先级 P2->L2，已等待 58 分钟，按同一规则参与下一轮重排
- t=156：queue，rank_no=3，queue_position=1，waited=59，key=[-2, -59, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -59, 97, 'T-Q03']；优先级 P2->L2，已等待 59 分钟，按同一规则参与下一轮重排
- t=157：queue，rank_no=1，queue_position=1，waited=60，key=[-2, -60, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -60, 97, 'T-Q03']；优先级 P2->L2，已等待 60 分钟，按同一规则参与下一轮重排
- t=160：queue，rank_no=2，queue_position=1，waited=63，key=[-2, -63, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -63, 97, 'T-Q03']；优先级 P2->L2，已等待 63 分钟，按同一规则参与下一轮重排
- t=161：queue，rank_no=1，queue_position=1，waited=64，key=[-2, -64, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -64, 97, 'T-Q03']；优先级 P2->L2，已等待 64 分钟，按同一规则参与下一轮重排
- t=166：queue，rank_no=1，queue_position=1，waited=69，key=[-2, -69, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -69, 97, 'T-Q03']；优先级 P2->L2，已等待 69 分钟，按同一规则参与下一轮重排
- t=170：queue，rank_no=1，queue_position=1，waited=73，key=[-2, -73, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -73, 97, 'T-Q03']；优先级 P2->L2，已等待 73 分钟，按同一规则参与下一轮重排
- t=174：queue，rank_no=2，queue_position=2，waited=77，key=[-2, -77, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -77, 97, 'T-Q03']；优先级 P2->L2，已等待 77 分钟，按同一规则参与下一轮重排
- t=175：queue，rank_no=2，queue_position=2，waited=78，key=[-2, -78, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -78, 97, 'T-Q03']；优先级 P2->L2，已等待 78 分钟，按同一规则参与下一轮重排
- t=177：queue，rank_no=2，queue_position=2，waited=80，key=[-2, -80, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -80, 97, 'T-Q03']；优先级 P2->L2，已等待 80 分钟，按同一规则参与下一轮重排
- t=178：queue，rank_no=3，queue_position=2，waited=81，key=[-2, -81, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -81, 97, 'T-Q03']；优先级 P2->L2，已等待 81 分钟，按同一规则参与下一轮重排
- t=179：queue，rank_no=2，queue_position=2，waited=82，key=[-2, -82, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -82, 97, 'T-Q03']；优先级 P2->L2，已等待 82 分钟，按同一规则参与下一轮重排
- t=180：queue，rank_no=2，queue_position=2，waited=83，key=[-2, -83, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -83, 97, 'T-Q03']；优先级 P2->L2，已等待 83 分钟，按同一规则参与下一轮重排
- t=181：queue，rank_no=2，queue_position=1，waited=84，key=[-2, -84, 97, 'T-Q03']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -84, 97, 'T-Q03']；优先级 P2->L2，已等待 84 分钟，按同一规则参与下一轮重排
- t=188：admit，rank_no=1，queue_position=-，waited=91，key=[-2, -91, 97, 'T-Q03']；依据：立即调度至 INST-MULTI（能力覆盖 CAP-NMR）；组合排序 rank_no=1，rank_key=[-2, -91, 97, 'T-Q03']；优先级 P2->L2，已等待 91 分钟

### `T-Q04`
- t=160：queue，rank_no=6，queue_position=5，waited=0，key=[-2, 0, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=6，rank_key=[-2, 0, 160, 'T-Q04']；优先级 P2->L2，已等待 0 分钟，按同一规则参与下一轮重排
- t=161：queue，rank_no=5，queue_position=5，waited=1，key=[-2, -1, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=5，rank_key=[-2, -1, 160, 'T-Q04']；优先级 P2->L2，已等待 1 分钟，按同一规则参与下一轮重排
- t=166：queue，rank_no=5，queue_position=5，waited=6，key=[-2, -6, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=5，rank_key=[-2, -6, 160, 'T-Q04']；优先级 P2->L2，已等待 6 分钟，按同一规则参与下一轮重排
- t=170：queue，rank_no=5，queue_position=5，waited=10，key=[-2, -10, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=5，rank_key=[-2, -10, 160, 'T-Q04']；优先级 P2->L2，已等待 10 分钟，按同一规则参与下一轮重排
- t=174：queue，rank_no=6，queue_position=6，waited=14，key=[-2, -14, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=6，rank_key=[-2, -14, 160, 'T-Q04']；优先级 P2->L2，已等待 14 分钟，按同一规则参与下一轮重排
- t=175：queue，rank_no=6，queue_position=6，waited=15，key=[-2, -15, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=6，rank_key=[-2, -15, 160, 'T-Q04']；优先级 P2->L2，已等待 15 分钟，按同一规则参与下一轮重排
- t=177：queue，rank_no=6，queue_position=5，waited=17，key=[-2, -17, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=6，rank_key=[-2, -17, 160, 'T-Q04']；优先级 P2->L2，已等待 17 分钟，按同一规则参与下一轮重排
- t=178：queue，rank_no=6，queue_position=5，waited=18，key=[-2, -18, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=6，rank_key=[-2, -18, 160, 'T-Q04']；优先级 P2->L2，已等待 18 分钟，按同一规则参与下一轮重排
- t=179：queue，rank_no=5，queue_position=4，waited=19，key=[-2, -19, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=5，rank_key=[-2, -19, 160, 'T-Q04']；优先级 P2->L2，已等待 19 分钟，按同一规则参与下一轮重排
- t=180：queue，rank_no=4，queue_position=4，waited=20，key=[-2, -20, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=4，rank_key=[-2, -20, 160, 'T-Q04']；优先级 P2->L2，已等待 20 分钟，按同一规则参与下一轮重排
- t=181：queue，rank_no=4，queue_position=3，waited=21，key=[-2, -21, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=4，rank_key=[-2, -21, 160, 'T-Q04']；优先级 P2->L2，已等待 21 分钟，按同一规则参与下一轮重排
- t=188：queue，rank_no=3，queue_position=2，waited=28，key=[-2, -28, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -28, 160, 'T-Q04']；优先级 P2->L2，已等待 28 分钟，按同一规则参与下一轮重排
- t=190：queue，rank_no=2，queue_position=2，waited=30，key=[-2, -30, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -30, 160, 'T-Q04']；优先级 P2->L2，已等待 30 分钟，按同一规则参与下一轮重排
- t=191：queue，rank_no=2，queue_position=2，waited=31，key=[-2, -31, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -31, 160, 'T-Q04']；优先级 P2->L2，已等待 31 分钟，按同一规则参与下一轮重排
- t=193：queue，rank_no=2，queue_position=2，waited=33，key=[-2, -33, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -33, 160, 'T-Q04']；优先级 P2->L2，已等待 33 分钟，按同一规则参与下一轮重排
- t=194：queue，rank_no=3，queue_position=3，waited=34，key=[-2, -34, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -34, 160, 'T-Q04']；优先级 P2->L2，已等待 34 分钟，按同一规则参与下一轮重排
- t=195：queue，rank_no=3，queue_position=3，waited=35，key=[-2, -35, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -35, 160, 'T-Q04']；优先级 P2->L2，已等待 35 分钟，按同一规则参与下一轮重排
- t=196：queue，rank_no=4，queue_position=2，waited=36，key=[-2, -36, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=4，rank_key=[-2, -36, 160, 'T-Q04']；优先级 P2->L2，已等待 36 分钟，按同一规则参与下一轮重排
- t=197：queue，rank_no=3，queue_position=3，waited=37，key=[-2, -37, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -37, 160, 'T-Q04']；优先级 P2->L2，已等待 37 分钟，按同一规则参与下一轮重排
- t=199：queue，rank_no=3，queue_position=3，waited=39，key=[-2, -39, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -39, 160, 'T-Q04']；优先级 P2->L2，已等待 39 分钟，按同一规则参与下一轮重排
- t=200：queue，rank_no=3，queue_position=2，waited=40，key=[-2, -40, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -40, 160, 'T-Q04']；优先级 P2->L2，已等待 40 分钟，按同一规则参与下一轮重排
- t=207：queue，rank_no=3，queue_position=2，waited=47，key=[-2, -47, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=3，rank_key=[-2, -47, 160, 'T-Q04']；优先级 P2->L2，已等待 47 分钟，按同一规则参与下一轮重排
- t=210：queue，rank_no=2，queue_position=1，waited=50，key=[-2, -50, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -50, 160, 'T-Q04']；优先级 P2->L2，已等待 50 分钟，按同一规则参与下一轮重排
- t=215：queue，rank_no=1，queue_position=1，waited=55，key=[-2, -55, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -55, 160, 'T-Q04']；优先级 P2->L2，已等待 55 分钟，按同一规则参与下一轮重排
- t=217：queue，rank_no=2，queue_position=1，waited=57，key=[-2, -57, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=2，rank_key=[-2, -57, 160, 'T-Q04']；优先级 P2->L2，已等待 57 分钟，按同一规则参与下一轮重排
- t=222：queue，rank_no=1，queue_position=1，waited=62，key=[-2, -62, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -62, 160, 'T-Q04']；优先级 P2->L2，已等待 62 分钟，按同一规则参与下一轮重排
- t=225：queue，rank_no=1，queue_position=1，waited=65，key=[-2, -65, 160, 'T-Q04']；依据：排队等待：no_free_slot:CAP-NMR；组合排序 rank_no=1，rank_key=[-2, -65, 160, 'T-Q04']；优先级 P2->L2，已等待 65 分钟，按同一规则参与下一轮重排
- t=229：admit，rank_no=1，queue_position=-，waited=69，key=[-2, -69, 160, 'T-Q04']；依据：立即调度至 INST-NMR-A（能力覆盖 CAP-NMR）；组合排序 rank_no=1，rank_key=[-2, -69, 160, 'T-Q04']；优先级 P2->L2，已等待 69 分钟

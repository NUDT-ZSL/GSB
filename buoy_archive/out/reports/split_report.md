# 切分投喂一致性报告（split）

同一归档分别整卷投喂与按成员数 4/16/64 份切分、以及切点落在成员边界/成员内部的字节切点切分；各片经同一内核处理后合并成员事件并重算视图，与整卷逐条目语义比对。

| 方案 | 切分模式 | 分片数 | 差异条目数 | 结论 |
|---|---|--:|--:|:--:|
| r20_run2 | members_4 | 4 | 0 | PASS |
| r20_run2 | members_16 | 16 | 0 | PASS |
| r20_run2 | members_64 | 64 | 0 | PASS |
| r20_run2 | cuts_boundary | 4 | 0 | PASS |
| r20_run2 | cuts_internal | 4 | 0 | PASS |
| r50_run6 | members_4 | 4 | 0 | PASS |
| r50_run6 | members_16 | 16 | 0 | PASS |
| r50_run6 | members_64 | 64 | 0 | PASS |
| r50_run6 | cuts_boundary | 4 | 0 | PASS |
| r50_run6 | cuts_internal | 4 | 0 | PASS |

**总判定**：ALL PASS（差异条目数均为 0）

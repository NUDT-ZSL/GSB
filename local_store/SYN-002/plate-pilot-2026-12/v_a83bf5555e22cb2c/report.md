# 器官形态与术语核验报告

- 任务编号：`plate-pilot-2026-12`
- 输入版本：`v_a83bf5555e22cb2c`
- 物种：`SYN-002` / 窄叶新录种二号
- 复核阈值：85.000
- 结论：review_required

| 器官 | 术语 | 实测比例 | 允许区间 | 主脉相对长度 | 分支角(deg) | 得分 | 状态 |
|---|---|---|---|---|---|---|---|
| 叶 | LEAF_ELLIPTIC, LEAF_LANCEOLATE, VEN_PINNATE | 2.111 | [1.800, 2.600] | 0.879 | 64.589, 49.452, 53.041, 46.802, 57.025, 49.822 | 90.000 | review |
| 花瓣 | PETAL_OBOVATE | 1.556 | [1.200, 2.000] | 0.840 | NA | 100.000 | pass |
| 萼片 | UNRESOLVED | 3.636 | [] | 0.840 | NA | 0.000 | review |

## 失配明细

### 叶 (leaf)
- `LEAF_ELLIPTIC|LEAF_LANCEOLATE` `term_conflict`：实测 LEAF_ELLIPTIC / LEAF_LANCEOLATE，允许 单个互斥术语；同一器官出现互斥术语

### 萼片 (sepal)
- `UNLISTED:钻形` `term_alignment`：实测 钻形，允许 []；描述术语未收录于形态学术语表

## 人工复核清单

- 叶 (leaf)：得分 90.000；触发原因 exclusive_term_conflict；失配术语 LEAF_ELLIPTIC|LEAF_LANCEOLATE
  - `LEAF_ELLIPTIC|LEAF_LANCEOLATE` `term_conflict`：实测 LEAF_ELLIPTIC / LEAF_LANCEOLATE，允许 单个互斥术语；同一器官出现互斥术语
- 萼片 (sepal)：得分 0.000；触发原因 score_below_threshold, glossary_missing_term；失配术语 UNLISTED:钻形
  - `UNLISTED:钻形` `term_alignment`：实测 钻形，允许 []；描述术语未收录于形态学术语表

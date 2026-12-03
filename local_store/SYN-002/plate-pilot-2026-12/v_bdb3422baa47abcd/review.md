# 需人工复核的器官清单

- 任务编号：`plate-pilot-2026-12`
- 输入版本：`v_bdb3422baa47abcd`
- 物种：`SYN-002` / 窄叶新录种二号
- 复核器官数：2

- 叶 (leaf)：得分 90.000；触发原因 exclusive_term_conflict；术语 LEAF_ELLIPTIC|LEAF_LANCEOLATE；区域 无
  - `LEAF_ELLIPTIC|LEAF_LANCEOLATE` `term_conflict`：实测 LEAF_ELLIPTIC / LEAF_LANCEOLATE，允许 单个互斥术语；同一器官出现互斥术语
- 萼片 (sepal)：得分 0.000；触发原因 score_below_threshold, glossary_missing_term；术语 UNLISTED:钻形；区域 无
  - `UNLISTED:钻形` `term_alignment`：实测 钻形，允许 []；描述术语未收录于形态学术语表

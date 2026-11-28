# 迁移实验运行摘要

- 全量基准比对：通过
- 回滚续算后基准比对：通过
- 回滚续算 vs 全量迁移：通过
- 视图/位点一致性：通过
- 订单数：22，明细数：36，旁置行：2
- 状态哈希：`6e176525880461c131ef40adbcab894672ef15e5b967975e02f66a6c008a50b5`

详细结果见 `reports/verification_clean.json`、`reports/verification_resumed.json`、`reports/clean_vs_resumed.json`、`reports/rollback_resume.json` 与 `reports/write_attribution.jsonl`。

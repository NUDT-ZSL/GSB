# 偏好标注冲突报告

- 原始标注数：105
- 唯一偏好对数：96
- 冲突对数：9
- 消解方法：每个候选的 effective_weight = confidence * recency_factor；recency_factor 在组内按时间从 0.5 线性增至 1.0，以较大的加权支持决定偏好；完全平票时采用时间最新的标注。

| 偏好对 | 现象 | 候选 A | 候选 B | 加权支持 | 最终偏好 | 方法 |
| --- | --- | --- | --- | --- | --- | --- |
| P0001 | F001 | F001-S2 | F001-S3 | A=0.2600, B=0.9400 | F001-S3 | weighted_confidence_recency |
| P0008 | F002 | F002-S2 | F002-S4 | A=0.2600, B=0.9400 | F002-S4 | weighted_confidence_recency |
| P0020 | F004 | F004-S3 | F004-S4 | A=0.9400, B=0.2600 | F004-S3 | weighted_confidence_recency |
| P0032 | F006 | F006-S3 | F006-S4 | A=0.9400, B=0.2600 | F006-S3 | weighted_confidence_recency |
| P0044 | F008 | F008-S2 | F008-S3 | A=0.2600, B=0.9400 | F008-S3 | weighted_confidence_recency |
| P0056 | F010 | F010-S1 | F010-S4 | A=0.2600, B=0.9400 | F010-S4 | weighted_confidence_recency |
| P0068 | F012 | F012-S1 | F012-S4 | A=0.2600, B=0.9400 | F012-S4 | weighted_confidence_recency |
| P0080 | F014 | F014-S2 | F014-S3 | A=0.2600, B=0.9400 | F014-S3 | weighted_confidence_recency |
| P0092 | F016 | F016-S1 | F016-S3 | A=0.2600, B=0.9400 | F016-S3 | weighted_confidence_recency |

# 采样覆盖报告

- 目标职位数：16
- 带显式标记的目标数：16
- 未达固定预算的缺口槽位总数：21

## 标记计数

| 标记码 | 次数 | 含义 |
| --- | ---: | --- |
| `BUDGET_BELOW_MAX_DEGREE_SCALE` | 14 | 预算小于最大度桶候选规模，需降权配额防热门占位 |
| `BUDGET_SHORTFALL` | 2 | 候选规模小于预算，定长集合未填满 |
| `CANDIDATE_DEGENERATE` | 32 | 候选岗位特征范数过小，余弦按 0 分处理 |
| `PREFERENCE_DEGRADED` | 1 | 偏好范数低于阈值，输出零向量并降级传播 |
| `TYPE_MISSING_AFTER_SAMPLING` | 14 | 分桶采样后某边类型邻居数为零，使用零向量占位 |

## 预算缺口明细

| 目标 | 预算 | 候选数 | 实采数 | 缺口 | 原因 |
| --- | ---: | ---: | ---: | ---: | --- |
| `job:special_degenerate` | 12 | 1 | 1 | 11 | `pool_size_below_budget` |
| `job:special_sparse` | 12 | 2 | 2 | 10 | `pool_size_below_budget` |

## 逐目标标记

- `job:j002`: status=bucket_quota, pool=185, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j005`: status=bucket_quota, pool=115, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j008`: status=bucket_quota, pool=156, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 2, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j011`: status=bucket_quota, pool=163, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j014`: status=bucket_quota, pool=169, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j017`: status=bucket_quota, pool=246, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j020`: status=bucket_quota, pool=99, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j023`: status=bucket_quota, pool=204, selected=12, gap=0, channels={'job_skill': 2, 'skill_skill': 1, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j026`: status=bucket_quota, pool=139, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 2, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j029`: status=bucket_quota, pool=167, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j032`: status=bucket_quota, pool=185, selected=12, gap=0, channels={'job_skill': 2, 'skill_skill': 1, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j035`: status=bucket_quota, pool=139, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j038`: status=bucket_quota, pool=171, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j041`: status=bucket_quota, pool=186, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:special_degenerate`: status=full_pool, pool=1, selected=1, gap=11, channels={'job_skill': 1, 'skill_skill': 0, 'resume_skill': 0}, degraded=True, markers=['BUDGET_SHORTFALL', 'TYPE_MISSING_AFTER_SAMPLING', 'TYPE_MISSING_AFTER_SAMPLING', 'PREFERENCE_DEGRADED', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:special_sparse`: status=full_pool, pool=2, selected=2, gap=10, channels={'job_skill': 2, 'skill_skill': 0, 'resume_skill': 0}, degraded=False, markers=['BUDGET_SHORTFALL', 'TYPE_MISSING_AFTER_SAMPLING', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']

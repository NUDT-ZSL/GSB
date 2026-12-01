# 采样覆盖报告

- 目标职位数：16
- 带显式标记的目标数：16
- 未达固定预算的缺口槽位总数：8

## 标记计数

| 标记码 | 次数 | 含义 |
| --- | ---: | --- |
| `BUDGET_BELOW_MAX_DEGREE_SCALE` | 15 | 预算小于最大度桶候选规模，需降权配额防热门占位 |
| `BUDGET_SHORTFALL` | 1 | 候选规模小于预算，定长集合未填满 |
| `CANDIDATE_DEGENERATE` | 32 | 候选岗位特征范数过小，余弦按 0 分处理 |
| `TYPE_MISSING_AFTER_SAMPLING` | 11 | 分桶采样后某边类型邻居数为零，使用零向量占位 |

## 预算缺口明细

| 目标 | 预算 | 候选数 | 实采数 | 缺口 | 原因 |
| --- | ---: | ---: | ---: | ---: | --- |
| `job:special_skillonly` | 12 | 4 | 4 | 8 | `pool_size_below_budget` |

## 逐目标标记

- `job:j001`: status=bucket_quota, pool=98, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j004`: status=bucket_quota, pool=156, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j007`: status=bucket_quota, pool=204, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j010`: status=bucket_quota, pool=238, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 2, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j013`: status=bucket_quota, pool=153, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 2, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j016`: status=bucket_quota, pool=156, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j019`: status=bucket_quota, pool=154, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j022`: status=bucket_quota, pool=184, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j025`: status=bucket_quota, pool=169, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 2, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j028`: status=bucket_quota, pool=147, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 2, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j031`: status=bucket_quota, pool=216, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j034`: status=bucket_quota, pool=187, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j037`: status=bucket_quota, pool=151, selected=12, gap=0, channels={'job_skill': 1, 'skill_skill': 3, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j040`: status=bucket_quota, pool=184, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 3, 'resume_skill': 9}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:j043`: status=bucket_quota, pool=115, selected=12, gap=0, channels={'job_skill': 0, 'skill_skill': 4, 'resume_skill': 8}, degraded=False, markers=['BUDGET_BELOW_MAX_DEGREE_SCALE', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']
- `job:special_skillonly`: status=full_pool, pool=4, selected=4, gap=8, channels={'job_skill': 2, 'skill_skill': 2, 'resume_skill': 0}, degraded=False, markers=['BUDGET_SHORTFALL', 'TYPE_MISSING_AFTER_SAMPLING', 'CANDIDATE_DEGENERATE', 'CANDIDATE_DEGENERATE']

# 珠宝镶嵌件缺陷候选复检质量裁决报告

- 项目：`jewelry-defect-reinspection`
- 固定种子：`20261204`（所有合成与候选编号均由种子确定性派生）
- 样本图像：12 张；内嵌真值缺陷：35 个
- 候选总数：722；候选组：272
- 裁决结果：接受 52 / 拒绝 670
- 偏好配对：106 对；不可配对组：260 个
- 人工复检清单：78 组

## 1. 各类别候选接受率

| 缺陷类别 | 候选数 | 接受 | 拒绝 | 接受率 |
| --- | --- | --- | --- | --- |
| 崩边 (`chip`) | 16 | 1 | 15 | 6.2% |
| 划痕 (`scratch`) | 132 | 16 | 116 | 12.1% |
| 表面瑕疵 (`surface_flaw`) | 574 | 35 | 539 | 6.1% |

## 2. 拒绝理由分布

| 理由编号 | 含义 | 触发规则 | 违规证据出现次数 | 主理由次数 |
| --- | --- | --- | --- | --- |
| `REJ_LOW_CONFIDENCE` | 置信度低于下限 | R-CONF-01 | 116 | 116 |
| `REJ_CATEGORY_MISMATCH` | 候选类别与预标注参考类别不一致 | R-CAT-01 | 48 | 41 |
| `REJ_NO_REFERENCE` | 候选框位未匹配到任何预标注参考框 | R-CAT-01 | 609 | 509 |
| `REJ_BOX_OVERLAP_EXCEEDED` | 同组候选框位重叠超过类别上限 | R-IOU-01 | 72 | 4 |

> 同一候选可触发多条规则，因此“违规证据出现次数”之和可能大于拒绝候选数；“主理由次数”按配置规则顺序取第一条违反规则统计。

## 3. 逐规则通过情况

| 规则编号 | 规则内容 | 通过候选 | 违反候选 | 通过率 |
| --- | --- | --- | --- | --- |
| R-CONF-01 | 候选置信度下限（可按类别覆盖） | 606 | 116 | 83.9% |
| R-CAT-01 | 候选类别必须与预标注参考框类别一致 | 65 | 657 | 9.0% |
| R-IOU-01 | 同组候选框位交并比不得超过按类别设定的重叠上限 | 650 | 72 | 90.0% |

## 4. 组内一致性

- 多成员组：149；单成员组：123
- 存在类别矛盾的组：48；类别一致组：224
- 触发重叠上限违规的组：35；高重叠观察组（IoU≥0.45）：110
- 组内接受候选数分布：0 个接受=256 组，1 个接受=4 组，≥2 个接受=12 组
- 配对类型分布：{'same_category_evidence_ranking': 85, 'cross_category_divergence': 21}
- 不可配对原因分布：{'NO_ACCEPTED_CANDIDATE': 256, 'ONLY_ONE_ACCEPTED': 4}

## 5. 内嵌真值核对（验收口径）

- 接受候选中与同类别真值框 IoU≥0.4 的比例：96.15%
- 拒绝理由与真值/规则事实一致率：100.00%
- 内嵌真值 PNG tEXt 完整性：通过

| 真值类别 | 真值缺陷数 | 被接受候选覆盖 | 覆盖率 | 未覆盖真值 |
| --- | --- | --- | --- | --- |
| 崩边 | 11 | 1 | 9.1% | GEM-0001-D01, GEM-0002-D02, GEM-0003-D01, GEM-0004-D02, GEM-0006-D03, GEM-0008-D01, GEM-0008-D02, GEM-0008-D03, GEM-0011-D02, GEM-0012-D01 |
| 划痕 | 16 | 8 | 50.0% | GEM-0001-D02, GEM-0001-D03, GEM-0002-D01, GEM-0007-D03, GEM-0011-D01, GEM-0012-D02, GEM-0012-D03, GEM-0012-D04 |
| 表面瑕疵 | 8 | 8 | 100.0% | — |

## 6. 人工复检清单摘要

强制复检清单见 `reports/review_checklist.md` 与 `reports/review_checklist.json`，共 78 组（类别矛盾 48 组、重叠上限违规 35 组，可重叠）；另有 110 组达到高重叠观察阈值（IoU≥0.45），见 `reports/overlap_watch_list.json`。

| 清单编号 | 图像 | 候选组 | 触发原因 | 成员数 | 类别集合 | 最大 IoU |
| --- | --- | --- | --- | --- | --- | --- |
| REVIEW-GEM-0001-G01 | GEM-0001 | GEM-0001-G01 | category_contradiction | 4 | scratch/surface_flaw | 0.10 |
| REVIEW-GEM-0001-G06 | GEM-0001 | GEM-0001-G06 | category_contradiction | 2 | scratch/surface_flaw | 0.01 |
| REVIEW-GEM-0001-G09 | GEM-0001 | GEM-0001-G09 | category_contradiction | 15 | scratch/surface_flaw | 0.88 |
| REVIEW-GEM-0001-G10 | GEM-0001 | GEM-0001-G10 | category_contradiction, overlap_limit_violation | 4 | scratch/surface_flaw | 0.94 |
| REVIEW-GEM-0001-G11 | GEM-0001 | GEM-0001-G11 | overlap_limit_violation | 3 | surface_flaw | 0.93 |
| REVIEW-GEM-0001-G15 | GEM-0001 | GEM-0001-G15 | category_contradiction | 2 | scratch/surface_flaw | 0.01 |
| REVIEW-GEM-0002-G03 | GEM-0002 | GEM-0002-G03 | category_contradiction | 2 | scratch/surface_flaw | 0.45 |
| REVIEW-GEM-0002-G04 | GEM-0002 | GEM-0002-G04 | category_contradiction | 3 | scratch/surface_flaw | 0.52 |
| REVIEW-GEM-0002-G08 | GEM-0002 | GEM-0002-G08 | category_contradiction | 6 | scratch/surface_flaw | 0.38 |
| REVIEW-GEM-0002-G10 | GEM-0002 | GEM-0002-G10 | category_contradiction | 2 | scratch/surface_flaw | 0.04 |
| REVIEW-GEM-0002-G11 | GEM-0002 | GEM-0002-G11 | overlap_limit_violation | 4 | surface_flaw | 0.94 |
| REVIEW-GEM-0002-G15 | GEM-0002 | GEM-0002-G15 | category_contradiction, overlap_limit_violation | 8 | scratch/surface_flaw | 1.00 |
| REVIEW-GEM-0002-G16 | GEM-0002 | GEM-0002-G16 | overlap_limit_violation | 3 | surface_flaw | 0.94 |
| REVIEW-GEM-0002-G19 | GEM-0002 | GEM-0002-G19 | overlap_limit_violation | 4 | surface_flaw | 0.94 |
| REVIEW-GEM-0003-G02 | GEM-0003 | GEM-0003-G02 | overlap_limit_violation | 3 | surface_flaw | 0.94 |
| REVIEW-GEM-0003-G03 | GEM-0003 | GEM-0003-G03 | overlap_limit_violation | 3 | surface_flaw | 0.94 |
| REVIEW-GEM-0003-G04 | GEM-0003 | GEM-0003-G04 | overlap_limit_violation | 9 | surface_flaw | 0.94 |
| REVIEW-GEM-0003-G13 | GEM-0003 | GEM-0003-G13 | overlap_limit_violation | 3 | surface_flaw | 1.00 |
| REVIEW-GEM-0003-G15 | GEM-0003 | GEM-0003-G15 | category_contradiction | 7 | chip/scratch/surface_flaw | 0.89 |
| REVIEW-GEM-0003-G19 | GEM-0003 | GEM-0003-G19 | category_contradiction | 10 | chip/scratch/surface_flaw | 0.75 |

（仅展示前 20 组，其余 58 组见清单文件）

## 7. 固定种子重跑一致性

- 两次独立全流程重跑一致性结论：**完全一致**
  - candidate_ids：一致（A=722，B=722）
  - decisions：一致（A=722，B=722）
  - rejection_reasons：一致（A=722，B=722）
  - pair_relations：一致（A=106，B=106）
  - artifact_hashes：一致（A=60，B=60）
- 差异来源：
  - 未发现差异来源：固定种子下候选标识、裁决、拒绝理由与配对关系逐项完全一致。

## 8. 产物目录与追溯

- `data/images/GEM-*.png`：合成图像，PNG `tEXt` 块 `defect_truth` 内嵌真值。
- `data/ground_truth/GEM-*.json`：真值（类别、xyxy 框、严重程度、退化标记）。
- `data/reference/GEM-*.json`：预标注参考框目录（`ref_box_id` 供 R-CAT 证据回溯）。
- `outputs/candidates/`：候选池（JSON/JSONL/CSV）与检测诊断。
- `outputs/groups/candidate_groups.json`：候选组、成员、pair IoU 与类别矛盾标记。
- `outputs/rules/rule_matrix.json`、`rule_checks.json`：逐候选逐规则通过矩阵与证据。
- `outputs/adjudication/adjudications.json`：接受/拒绝、理由编号与证据。
- `outputs/dataset/`：偏好对（JSON/JSONL/CSV）、组内排名与不可配对标记。
- `outputs/reports/`：本报告、统计、GT 核对、人工复检清单。
- `outputs/consistency/`：固定种子双跑一致性核对报告与两次运行工作区。


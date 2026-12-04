# 内嵌真值核对报告

- 种子：`20261204`；匹配 IoU 阈值：`0.4`
- 图像 12 张，真值缺陷 35 个，候选 722 条
- 接受 52，其中匹配同类别真值 50；接受精确率 0.9615
- 拒绝 670，理由与事实一致 670；理由一致率 1.0

## 核对结论

- ✅ 通过：`embedded_truth_in_png_ok`
- ✅ 通过：`accepted_precision_ge_min`
- ✅ 通过：`rejection_reason_consistency_ge_min`
- ✅ 通过：`overall_pass`

## 逐候选核对明细（节选前 60 条）

| 候选 | 候选类别 | 裁决 | 主理由 | 同类别真值匹配 | 理由核对 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C001 | scratch | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C002 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C003 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C004 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C005 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C006 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C007 | surface_flaw | reject | REJ_LOW_CONFIDENCE | — | 一致 | 置信度 0.619 低于下限 0.62，且无同类真值匹配（弱簇/噪声） |
| GEM-0001-C008 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C009 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C010 | surface_flaw | reject | REJ_LOW_CONFIDENCE | — | 一致 | 置信度 0.593 低于下限 0.62，且无同类真值匹配（弱簇/噪声） |
| GEM-0001-C011 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C012 | scratch | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C013 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C014 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C015 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C016 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C017 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C018 | scratch | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C019 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C020 | scratch | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C021 | scratch | reject | REJ_CATEGORY_MISMATCH | — | 一致 | 候选类别 scratch 与参考框 GEM-0001-REF04 类别 surface_flaw |
| GEM-0001-C022 | scratch | reject | REJ_CATEGORY_MISMATCH | — | 一致 | 候选类别 scratch 与参考框 GEM-0001-REF04 类别 surface_flaw |
| GEM-0001-C023 | surface_flaw | accept | — | GEM-0001-D04(surface_flaw,IoU=0.116) | — |  |
| GEM-0001-C024 | surface_flaw | reject | REJ_LOW_CONFIDENCE | GEM-0001-D04(surface_flaw,IoU=0.0195) | 一致 | 置信度 0.609 低于下限 0.62；对应真值 GEM-0001-D04（退化标记 []） |
| GEM-0001-C025 | scratch | reject | REJ_CATEGORY_MISMATCH | — | 一致 | 候选类别 scratch 与参考框 GEM-0001-REF04 类别 surface_flaw |
| GEM-0001-C026 | surface_flaw | reject | REJ_LOW_CONFIDENCE | GEM-0001-D04(surface_flaw,IoU=0.0174) | 一致 | 置信度 0.605 低于下限 0.62；对应真值 GEM-0001-D04（退化标记 []） |
| GEM-0001-C027 | surface_flaw | accept | — | GEM-0001-D04(surface_flaw,IoU=0.0477) | — |  |
| GEM-0001-C028 | surface_flaw | accept | — | GEM-0001-D04(surface_flaw,IoU=0.0902) | — |  |
| GEM-0001-C029 | scratch | reject | REJ_BOX_OVERLAP_EXCEEDED | GEM-0001-D03(scratch,IoU=0.2497) | 一致 | 与对等候选 GEM-0001-C030 IoU=0.937 超过上限 0.92 |
| GEM-0001-C030 | scratch | reject | REJ_BOX_OVERLAP_EXCEEDED | GEM-0001-D03(scratch,IoU=0.2664) | 一致 | 与对等候选 GEM-0001-C029 IoU=0.937 超过上限 0.92 |
| GEM-0001-C031 | surface_flaw | accept | — | GEM-0001-D04(surface_flaw,IoU=0.0564) | — |  |
| GEM-0001-C032 | surface_flaw | accept | — | GEM-0001-D04(surface_flaw,IoU=0.0759) | — |  |
| GEM-0001-C033 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C034 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C035 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C036 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C037 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C038 | surface_flaw | reject | REJ_LOW_CONFIDENCE | — | 一致 | 置信度 0.590 低于下限 0.62，且无同类真值匹配（弱簇/噪声） |
| GEM-0001-C039 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C040 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C041 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C042 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C043 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C044 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C045 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C046 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C047 | scratch | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C048 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C049 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C050 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C051 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C052 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C053 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C054 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C055 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C056 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C057 | surface_flaw | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C058 | surface_flaw | reject | REJ_LOW_CONFIDENCE | — | 一致 | 置信度 0.612 低于下限 0.62，且无同类真值匹配（弱簇/噪声） |
| GEM-0001-C059 | scratch | reject | REJ_NO_REFERENCE | — | 一致 | 候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇 |
| GEM-0001-C060 | surface_flaw | reject | REJ_LOW_CONFIDENCE | — | 一致 | 置信度 0.581 低于下限 0.62，且无同类真值匹配（弱簇/噪声） |

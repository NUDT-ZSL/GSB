# 人工复检清单

共 78 个候选组需要人工复检（强制触发：组内类别矛盾，或候选触发 R-IOU-01 框位重叠上限违规）。
高重叠但未触硬上限的观察组见 `reports/overlap_watch_list.json`。

## REVIEW-GEM-0001-G01 · GEM-0001 · GEM-0001-G01

- 场景：`normal_mixed`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.099`
- 回溯图像：`data/images/GEM-0001.png`
- 真值文件：`data/ground_truth/GEM-0001.json`；参考文件：`data/reference/GEM-0001.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C001 | 划痕 | [332,66,397,119] | 0.959 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C003 | 表面瑕疵 | [388,109,410,130] | 0.770 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C004 | 表面瑕疵 | [401,119,427,144] | 0.909 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C009 | 表面瑕疵 | [419,133,438,150] | 0.689 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0001-REF01 | 崩边 | [257,58,301,82] |
| GEM-0001-REF02 | 划痕 | [297,238,325,307] |
| GEM-0001-REF03 | 划痕 | [281,261,385,280] |
| GEM-0001-REF04 | 表面瑕疵 | [180,212,248,273] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0001-G06 · GEM-0001 · GEM-0001-G06

- 场景：`normal_mixed`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.009`
- 回溯图像：`data/images/GEM-0001.png`
- 真值文件：`data/ground_truth/GEM-0001.json`；参考文件：`data/reference/GEM-0001.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C012 | 划痕 | [33,172,76,351] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C033 | 表面瑕疵 | [68,260,77,269] | 0.654 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0001-REF01 | 崩边 | [257,58,301,82] |
| GEM-0001-REF02 | 划痕 | [297,238,325,307] |
| GEM-0001-REF03 | 划痕 | [281,261,385,280] |
| GEM-0001-REF04 | 表面瑕疵 | [180,212,248,273] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0001-G09 · GEM-0001 · GEM-0001-G09

- 场景：`normal_mixed`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.875`
- 回溯图像：`data/images/GEM-0001.png`
- 真值文件：`data/ground_truth/GEM-0001.json`；参考文件：`data/reference/GEM-0001.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C018 | 划痕 | [190,197,221,219] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C019 | 表面瑕疵 | [203,198,217,212] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C020 | 划痕 | [190,203,224,220] | 0.942 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C021 | 划痕 | [179,213,237,243] | 0.975 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0001-C022 | 划痕 | [181,215,252,281] | 0.980 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0001-C023 | 表面瑕疵 | [228,220,253,248] | 0.980 | color_blob | 接受 | — | — |
| GEM-0001-C024 | 表面瑕疵 | [192,226,201,235] | 0.609 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0001-C025 | 划痕 | [193,229,251,283] | 0.980 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0001-C026 | 表面瑕疵 | [211,233,220,241] | 0.605 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0001-C027 | 表面瑕疵 | [178,234,189,252] | 0.678 | balanced_cue | 接受 | — | — |
| GEM-0001-C028 | 表面瑕疵 | [183,234,200,256] | 0.696 | color_blob | 接受 | — | — |
| GEM-0001-C031 | 表面瑕疵 | [185,250,198,268] | 0.686 | balanced_cue | 接受 | — | — |
| GEM-0001-C032 | 表面瑕疵 | [185,250,200,271] | 0.686 | color_blob | 接受 | — | — |
| GEM-0001-C036 | 表面瑕疵 | [222,270,238,284] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C037 | 表面瑕疵 | [223,270,237,284] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0001-REF01 | 崩边 | [257,58,301,82] |
| GEM-0001-REF02 | 划痕 | [297,238,325,307] |
| GEM-0001-REF03 | 划痕 | [281,261,385,280] |
| GEM-0001-REF04 | 表面瑕疵 | [180,212,248,273] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0001-G10 · GEM-0001 · GEM-0001-G10

- 场景：`normal_mixed`
- 触发原因：`category_contradiction, overlap_limit_violation`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.937`
- 回溯图像：`data/images/GEM-0001.png`
- 真值文件：`data/ground_truth/GEM-0001.json`；参考文件：`data/reference/GEM-0001.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C029 | 划痕 | [275,240,384,314] | 0.980 | color_blob | 拒绝 | REJ_BOX_OVERLAP_EXCEEDED | R-IOU-01 |
| GEM-0001-C030 | 划痕 | [275,242,383,312] | 0.980 | balanced_cue | 拒绝 | REJ_BOX_OVERLAP_EXCEEDED | R-IOU-01 |
| GEM-0001-C039 | 表面瑕疵 | [322,278,341,296] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C040 | 表面瑕疵 | [326,279,340,292] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0001-REF01 | 崩边 | [257,58,301,82] |
| GEM-0001-REF02 | 划痕 | [297,238,325,307] |
| GEM-0001-REF03 | 划痕 | [281,261,385,280] |
| GEM-0001-REF04 | 表面瑕疵 | [180,212,248,273] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0001-G11 · GEM-0001 · GEM-0001-G11

- 场景：`normal_mixed`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.933`
- 回溯图像：`data/images/GEM-0001.png`
- 真值文件：`data/ground_truth/GEM-0001.json`；参考文件：`data/reference/GEM-0001.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C034 | 表面瑕疵 | [266,265,281,279] | 0.915 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0001-C035 | 表面瑕疵 | [266,265,280,279] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0001-C038 | 表面瑕疵 | [288,274,297,283] | 0.590 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0001-REF01 | 崩边 | [257,58,301,82] |
| GEM-0001-REF02 | 划痕 | [297,238,325,307] |
| GEM-0001-REF03 | 划痕 | [281,261,385,280] |
| GEM-0001-REF04 | 表面瑕疵 | [180,212,248,273] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0001-G15 · GEM-0001 · GEM-0001-G15

- 场景：`normal_mixed`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.012`
- 回溯图像：`data/images/GEM-0001.png`
- 真值文件：`data/ground_truth/GEM-0001.json`；参考文件：`data/reference/GEM-0001.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0001-C047 | 划痕 | [353,317,475,458] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0001-C066 | 表面瑕疵 | [392,391,406,406] | 0.701 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0001-REF01 | 崩边 | [257,58,301,82] |
| GEM-0001-REF02 | 划痕 | [297,238,325,307] |
| GEM-0001-REF03 | 划痕 | [281,261,385,280] |
| GEM-0001-REF04 | 表面瑕疵 | [180,212,248,273] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G03 · GEM-0002 · GEM-0002-G03

- 场景：`scratch_near_facet_edge`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.455`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C003 | 表面瑕疵 | [220,140,248,151] | 0.686 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C005 | 划痕 | [209,142,245,149] | 0.706 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G04 · GEM-0002 · GEM-0002-G04

- 场景：`scratch_near_facet_edge`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.517`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C004 | 表面瑕疵 | [266,141,293,152] | 0.686 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C006 | 划痕 | [262,143,290,150] | 0.706 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C008 | 表面瑕疵 | [285,169,294,178] | 0.596 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G08 · GEM-0002 · GEM-0002-G08

- 场景：`scratch_near_facet_edge`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.377`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C011 | 划痕 | [223,204,248,256] | 0.845 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C012 | 划痕 | [248,236,295,259] | 0.903 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C014 | 表面瑕疵 | [253,242,277,259] | 0.704 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C016 | 表面瑕疵 | [241,252,252,263] | 0.694 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C019 | 划痕 | [246,261,266,301] | 0.744 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C028 | 表面瑕疵 | [260,296,272,316] | 0.690 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G10 · GEM-0002 · GEM-0002-G10

- 场景：`scratch_near_facet_edge`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.039`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C017 | 划痕 | [176,257,243,288] | 0.964 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C018 | 表面瑕疵 | [208,257,217,266] | 0.590 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G11 · GEM-0002 · GEM-0002-G11

- 场景：`scratch_near_facet_edge`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.938`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C020 | 表面瑕疵 | [362,271,369,289] | 0.689 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C022 | 表面瑕疵 | [376,285,391,301] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C023 | 表面瑕疵 | [376,285,392,301] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C024 | 表面瑕疵 | [377,286,391,300] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G15 · GEM-0002 · GEM-0002-G15

- 场景：`scratch_near_facet_edge`
- 触发原因：`category_contradiction, overlap_limit_violation`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C030 | 划痕 | [273,328,291,363] | 0.796 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C031 | 表面瑕疵 | [274,334,292,363] | 0.694 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C032 | 表面瑕疵 | [260,343,279,362] | 0.936 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C033 | 表面瑕疵 | [262,345,278,360] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C040 | 表面瑕疵 | [240,368,263,376] | 0.685 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C042 | 表面瑕疵 | [232,385,248,401] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C043 | 表面瑕疵 | [233,386,247,400] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C044 | 表面瑕疵 | [233,386,247,400] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G16 · GEM-0002 · GEM-0002-G16

- 场景：`scratch_near_facet_edge`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.938`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C034 | 表面瑕疵 | [326,349,342,365] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C035 | 表面瑕疵 | [327,349,342,365] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C036 | 表面瑕疵 | [327,350,341,364] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0002-G19 · GEM-0002 · GEM-0002-G19

- 场景：`scratch_near_facet_edge`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.941`
- 回溯图像：`data/images/GEM-0002.png`
- 真值文件：`data/ground_truth/GEM-0002.json`；参考文件：`data/reference/GEM-0002.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0002-C045 | 表面瑕疵 | [338,411,354,427] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C046 | 表面瑕疵 | [338,411,354,428] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0002-C047 | 表面瑕疵 | [339,412,353,426] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0002-C048 | 表面瑕疵 | [355,434,372,451] | 0.698 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0002-REF01 | 划痕 | [162,59,201,140] |
| GEM-0002-REF02 | 崩边 | [25,232,55,293] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G02 · GEM-0003 · GEM-0003-G02

- 场景：`tiny_chip`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.938`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C002 | 表面瑕疵 | [364,109,380,124] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C003 | 表面瑕疵 | [364,109,380,125] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C004 | 表面瑕疵 | [365,110,379,124] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G03 · GEM-0003 · GEM-0003-G03

- 场景：`tiny_chip`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.941`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C005 | 表面瑕疵 | [169,132,185,148] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C006 | 表面瑕疵 | [169,132,185,149] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C007 | 表面瑕疵 | [170,133,184,147] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G04 · GEM-0003 · GEM-0003-G04

- 场景：`tiny_chip`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.938`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C008 | 表面瑕疵 | [389,134,405,155] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C009 | 表面瑕疵 | [390,134,405,150] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C010 | 表面瑕疵 | [390,135,404,149] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C011 | 表面瑕疵 | [382,157,398,173] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C012 | 表面瑕疵 | [383,157,397,172] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C013 | 表面瑕疵 | [383,158,397,172] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C019 | 表面瑕疵 | [361,168,376,184] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C020 | 表面瑕疵 | [361,168,377,184] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C021 | 表面瑕疵 | [362,169,376,183] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G13 · GEM-0003 · GEM-0003-G13

- 场景：`tiny_chip`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C029 | 表面瑕疵 | [76,237,92,253] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C030 | 表面瑕疵 | [76,237,92,253] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0003-C031 | 表面瑕疵 | [77,238,91,252] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G15 · GEM-0003 · GEM-0003-G15

- 场景：`tiny_chip`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.888`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C035 | 崩边 | [286,258,336,310] | 0.889 | edge_texture | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0003-C036 | 表面瑕疵 | [302,259,319,267] | 0.680 | balanced_cue | 接受 | — | — |
| GEM-0003-C038 | 划痕 | [290,261,331,306] | 0.966 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0003-C040 | 划痕 | [292,263,331,305] | 0.972 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0003-C041 | 表面瑕疵 | [307,263,333,285] | 0.890 | color_blob | 接受 | — | — |
| GEM-0003-C043 | 表面瑕疵 | [324,273,336,299] | 0.678 | color_blob | 接受 | — | — |
| GEM-0003-C044 | 表面瑕疵 | [326,274,334,296] | 0.680 | balanced_cue | 接受 | — | — |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G19 · GEM-0003 · GEM-0003-G19

- 场景：`tiny_chip`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.754`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C045 | 划痕 | [182,280,263,345] | 0.980 | color_blob | 接受 | — | — |
| GEM-0003-C046 | 划痕 | [171,282,262,353] | 0.980 | balanced_cue | 接受 | — | — |
| GEM-0003-C050 | 崩边 | [170,332,192,354] | 0.956 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0003-C052 | 表面瑕疵 | [218,340,227,349] | 0.605 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0003-C055 | 表面瑕疵 | [219,362,244,376] | 0.711 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C056 | 表面瑕疵 | [221,364,242,382] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C058 | 表面瑕疵 | [226,367,240,381] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C065 | 表面瑕疵 | [211,392,226,407] | 0.685 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C066 | 表面瑕疵 | [213,394,232,411] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C067 | 表面瑕疵 | [217,396,231,410] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0003-G21 · GEM-0003 · GEM-0003-G21

- 场景：`tiny_chip`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.080`
- 回溯图像：`data/images/GEM-0003.png`
- 真值文件：`data/ground_truth/GEM-0003.json`；参考文件：`data/reference/GEM-0003.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0003-C048 | 划痕 | [354,315,469,445] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C049 | 表面瑕疵 | [437,316,446,325] | 0.583 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0003-C051 | 表面瑕疵 | [420,336,443,360] | 0.863 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C053 | 划痕 | [398,352,429,384] | 0.970 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0003-C064 | 表面瑕疵 | [390,375,409,393] | 0.703 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0003-REF01 | 崩边 | [447,188,462,205] |
| GEM-0003-REF02 | 划痕 | [173,279,259,350] |
| GEM-0003-REF03 | 表面瑕疵 | [290,258,335,305] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G05 · GEM-0004 · GEM-0004-G05

- 场景：`reflection_covers_scratch`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C006 | 表面瑕疵 | [334,132,343,141] | 0.614 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0004-C008 | 表面瑕疵 | [315,151,331,167] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C009 | 表面瑕疵 | [316,152,330,166] | 0.936 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C010 | 表面瑕疵 | [316,152,330,166] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C011 | 表面瑕疵 | [332,163,341,172] | 0.592 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G08 · GEM-0004 · GEM-0004-G08

- 场景：`reflection_covers_scratch`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C014 | 表面瑕疵 | [81,220,97,236] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C015 | 表面瑕疵 | [82,221,96,235] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C016 | 表面瑕疵 | [82,221,96,235] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C021 | 表面瑕疵 | [83,234,92,243] | 0.596 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G09 · GEM-0004 · GEM-0004-G09

- 场景：`reflection_covers_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.311`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C017 | 表面瑕疵 | [237,223,252,243] | 0.694 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C022 | 划痕 | [262,237,292,258] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C023 | 崩边 | [247,240,265,263] | 0.760 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C024 | 表面瑕疵 | [269,241,283,255] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G10 · GEM-0004 · GEM-0004-G10

- 场景：`reflection_covers_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.229`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C018 | 划痕 | [143,225,165,311] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C019 | 表面瑕疵 | [144,232,158,263] | 0.691 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C026 | 表面瑕疵 | [172,267,180,275] | 0.614 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G15 · GEM-0004 · GEM-0004-G15

- 场景：`reflection_covers_scratch`
- 触发原因：`category_contradiction, overlap_limit_violation`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C029 | 划痕 | [257,275,355,417] | 0.980 | color_blob | 接受 | — | — |
| GEM-0004-C030 | 划痕 | [233,277,353,416] | 0.980 | balanced_cue | 接受 | — | — |
| GEM-0004-C038 | 表面瑕疵 | [259,324,275,340] | 0.980 | edge_texture | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0004-C039 | 表面瑕疵 | [260,325,274,339] | 0.936 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01, R-IOU-01 |
| GEM-0004-C040 | 表面瑕疵 | [260,325,274,339] | 0.712 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01, R-IOU-01 |
| GEM-0004-C041 | 表面瑕疵 | [321,327,341,351] | 0.840 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0004-C042 | 崩边 | [322,329,339,350] | 0.980 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G21 · GEM-0004 · GEM-0004-G21

- 场景：`reflection_covers_scratch`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.938`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C044 | 表面瑕疵 | [140,352,156,368] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C045 | 表面瑕疵 | [141,352,156,368] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C046 | 表面瑕疵 | [141,353,155,367] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G23 · GEM-0004 · GEM-0004-G23

- 场景：`reflection_covers_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.032`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C048 | 划痕 | [254,363,288,412] | 0.980 | color_blob | 接受 | — | — |
| GEM-0004-C056 | 表面瑕疵 | [282,401,291,410] | 0.589 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0004-G24 · GEM-0004 · GEM-0004-G24

- 场景：`reflection_covers_scratch`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.933`
- 回溯图像：`data/images/GEM-0004.png`
- 真值文件：`data/ground_truth/GEM-0004.json`；参考文件：`data/reference/GEM-0004.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0004-C049 | 表面瑕疵 | [365,363,381,379] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0004-C050 | 表面瑕疵 | [366,364,380,379] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0004-C051 | 表面瑕疵 | [366,364,380,378] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0004-REF01 | 划痕 | [265,280,356,414] |
| GEM-0004-REF02 | 崩边 | [229,447,293,467] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0005-G01 · GEM-0005 · GEM-0005-G01

- 场景：`contradiction_chip_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.113`
- 回溯图像：`data/images/GEM-0005.png`
- 真值文件：`data/ground_truth/GEM-0005.json`；参考文件：`data/reference/GEM-0005.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0005-C001 | 表面瑕疵 | [334,89,346,106] | 0.696 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C002 | 表面瑕疵 | [325,100,341,120] | 0.697 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C003 | 划痕 | [303,101,340,168] | 0.970 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0005-REF01 | 崩边 | [67,313,116,344] |
| GEM-0005-REF02 | 划痕 | [168,316,248,335] |
| GEM-0005-REF03 | 表面瑕疵 | [279,193,352,255] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0005-G06 · GEM-0005 · GEM-0005-G06

- 场景：`contradiction_chip_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.735`
- 回溯图像：`data/images/GEM-0005.png`
- 真值文件：`data/ground_truth/GEM-0005.json`；参考文件：`data/reference/GEM-0005.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0005-C011 | 划痕 | [305,171,357,230] | 0.980 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0005-C012 | 表面瑕疵 | [299,188,313,195] | 0.525 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0005-C014 | 划痕 | [321,192,353,226] | 0.980 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0005-C016 | 表面瑕疵 | [281,195,316,219] | 0.945 | edge_texture | 接受 | — | — |
| GEM-0005-C018 | 表面瑕疵 | [288,199,302,213] | 0.712 | color_blob | 接受 | — | — |
| GEM-0005-C019 | 表面瑕疵 | [288,200,300,212] | 0.712 | balanced_cue | 接受 | — | — |
| GEM-0005-C022 | 表面瑕疵 | [279,213,290,231] | 0.649 | edge_texture | 接受 | — | — |
| GEM-0005-C024 | 表面瑕疵 | [319,216,330,226] | 0.658 | edge_texture | 接受 | — | — |
| GEM-0005-C027 | 表面瑕疵 | [280,226,292,241] | 0.534 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0005-C028 | 划痕 | [300,228,354,254] | 0.980 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0005-C029 | 表面瑕疵 | [298,230,307,239] | 0.614 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0005-C032 | 划痕 | [262,243,309,267] | 0.943 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0005-C033 | 表面瑕疵 | [248,254,271,274] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C039 | 表面瑕疵 | [290,267,298,276] | 0.605 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0005-REF01 | 崩边 | [67,313,116,344] |
| GEM-0005-REF02 | 划痕 | [168,316,248,335] |
| GEM-0005-REF03 | 表面瑕疵 | [279,193,352,255] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0005-G09 · GEM-0005 · GEM-0005-G09

- 场景：`contradiction_chip_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.502`
- 回溯图像：`data/images/GEM-0005.png`
- 真值文件：`data/ground_truth/GEM-0005.json`；参考文件：`data/reference/GEM-0005.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0005-C023 | 表面瑕疵 | [378,215,393,226] | 0.698 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C025 | 崩边 | [362,219,381,232] | 0.709 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C026 | 崩边 | [351,223,369,236] | 0.871 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C030 | 划痕 | [346,233,364,306] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C031 | 划痕 | [347,233,362,277] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C040 | 表面瑕疵 | [347,271,359,300] | 0.746 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C042 | 表面瑕疵 | [346,295,356,309] | 0.695 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0005-REF01 | 崩边 | [67,313,116,344] |
| GEM-0005-REF02 | 划痕 | [168,316,248,335] |
| GEM-0005-REF03 | 表面瑕疵 | [279,193,352,255] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0005-G15 · GEM-0005 · GEM-0005-G15

- 场景：`contradiction_chip_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, surface_flaw`；最大成对 IoU：`0.000`
- 回溯图像：`data/images/GEM-0005.png`
- 真值文件：`data/ground_truth/GEM-0005.json`；参考文件：`data/reference/GEM-0005.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0005-C045 | 崩边 | [57,305,128,348] | 0.980 | color_blob | 接受 | — | — |
| GEM-0005-C049 | 表面瑕疵 | [129,327,136,336] | 0.636 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0005-REF01 | 崩边 | [67,313,116,344] |
| GEM-0005-REF02 | 划痕 | [168,316,248,335] |
| GEM-0005-REF03 | 表面瑕疵 | [279,193,352,255] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0005-G17 · GEM-0005 · GEM-0005-G17

- 场景：`contradiction_chip_scratch`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, surface_flaw`；最大成对 IoU：`0.790`
- 回溯图像：`data/images/GEM-0005.png`
- 真值文件：`data/ground_truth/GEM-0005.json`；参考文件：`data/reference/GEM-0005.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0005-C050 | 崩边 | [175,329,202,356] | 0.720 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0005-C051 | 表面瑕疵 | [175,329,199,353] | 0.701 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0005-REF01 | 崩边 | [67,313,116,344] |
| GEM-0005-REF02 | 划痕 | [168,316,248,335] |
| GEM-0005-REF03 | 表面瑕疵 | [279,193,352,255] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G01 · GEM-0006 · GEM-0006-G01

- 场景：`overlap_flaw_crack`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C001 | 表面瑕疵 | [241,59,257,75] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0006-C002 | 表面瑕疵 | [241,59,257,75] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0006-C003 | 表面瑕疵 | [242,60,256,74] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C005 | 表面瑕疵 | [257,85,266,94] | 0.628 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G08 · GEM-0006 · GEM-0006-G08

- 场景：`overlap_flaw_crack`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.288`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C016 | 划痕 | [287,227,323,248] | 0.893 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C017 | 划痕 | [249,228,331,258] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C025 | 表面瑕疵 | [256,242,282,257] | 0.694 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C027 | 崩边 | [242,249,252,263] | 0.717 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G09 · GEM-0006 · GEM-0006-G09

- 场景：`overlap_flaw_crack`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.941`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C018 | 表面瑕疵 | [121,230,137,247] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C019 | 表面瑕疵 | [120,231,136,248] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0006-C020 | 表面瑕疵 | [120,232,136,248] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G10 · GEM-0006 · GEM-0006-G10

- 场景：`overlap_flaw_crack`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.403`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C021 | 划痕 | [331,234,355,313] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C022 | 表面瑕疵 | [333,235,348,253] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C023 | 划痕 | [341,236,356,275] | 0.957 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C024 | 表面瑕疵 | [329,238,343,256] | 0.706 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C040 | 表面瑕疵 | [333,286,350,314] | 0.968 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G14 · GEM-0006 · GEM-0006-G14

- 场景：`overlap_flaw_crack`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.781`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C030 | 划痕 | [246,259,272,332] | 0.966 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C038 | 表面瑕疵 | [252,284,266,307] | 0.694 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C045 | 表面瑕疵 | [233,301,254,323] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C046 | 表面瑕疵 | [234,302,253,321] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G15 · GEM-0006 · GEM-0006-G15

- 场景：`overlap_flaw_crack`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.765`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C032 | 表面瑕疵 | [133,272,142,281] | 0.632 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C033 | 表面瑕疵 | [156,274,173,287] | 0.705 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C034 | 表面瑕疵 | [148,275,171,289] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C039 | 划痕 | [103,286,140,300] | 0.717 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C041 | 表面瑕疵 | [102,287,111,297] | 0.595 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0006-C042 | 表面瑕疵 | [171,288,180,297] | 0.604 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0006-C043 | 表面瑕疵 | [146,289,166,309] | 0.861 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C044 | 表面瑕疵 | [148,289,166,306] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G16 · GEM-0006 · GEM-0006-G16

- 场景：`overlap_flaw_crack`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C047 | 表面瑕疵 | [281,323,297,339] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C048 | 表面瑕疵 | [282,324,296,338] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0006-C049 | 表面瑕疵 | [282,324,296,338] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0006-C050 | 表面瑕疵 | [266,327,278,352] | 0.688 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G17 · GEM-0006 · GEM-0006-G17

- 场景：`overlap_flaw_crack`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.880`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C051 | 表面瑕疵 | [183,328,204,348] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C052 | 表面瑕疵 | [184,329,202,346] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0006-C054 | 表面瑕疵 | [146,341,155,349] | 0.581 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0006-C055 | 划痕 | [153,344,203,405] | 0.980 | color_blob | 接受 | — | — |
| GEM-0006-C056 | 划痕 | [151,346,201,406] | 0.980 | balanced_cue | 接受 | — | — |
| GEM-0006-C057 | 表面瑕疵 | [176,350,192,372] | 0.712 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0006-C060 | 表面瑕疵 | [143,372,159,387] | 0.678 | balanced_cue | 接受 | — | — |
| GEM-0006-C061 | 表面瑕疵 | [140,380,158,401] | 0.700 | color_blob | 接受 | — | — |
| GEM-0006-C062 | 表面瑕疵 | [141,381,156,401] | 0.708 | balanced_cue | 接受 | — | — |
| GEM-0006-C063 | 划痕 | [135,393,151,425] | 0.808 | color_blob | 接受 | — | — |
| GEM-0006-C065 | 表面瑕疵 | [179,396,190,412] | 0.689 | balanced_cue | 接受 | — | — |
| GEM-0006-C066 | 表面瑕疵 | [178,397,191,414] | 0.687 | color_blob | 接受 | — | — |
| GEM-0006-C067 | 表面瑕疵 | [169,407,187,423] | 0.696 | color_blob | 接受 | — | — |
| GEM-0006-C068 | 表面瑕疵 | [170,408,186,422] | 0.697 | balanced_cue | 接受 | — | — |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0006-G19 · GEM-0006 · GEM-0006-G19

- 场景：`overlap_flaw_crack`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.933`
- 回溯图像：`data/images/GEM-0006.png`
- 真值文件：`data/ground_truth/GEM-0006.json`；参考文件：`data/reference/GEM-0006.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0006-C058 | 表面瑕疵 | [219,364,233,379] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0006-C059 | 表面瑕疵 | [219,364,233,378] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0006-REF01 | 划痕 | [135,353,198,469] |
| GEM-0006-REF02 | 表面瑕疵 | [144,375,191,440] |
| GEM-0006-REF03 | 崩边 | [337,422,366,444] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G01 · GEM-0007 · GEM-0007-G01

- 场景：`multiple_scratches`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C001 | 表面瑕疵 | [232,119,248,135] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C002 | 表面瑕疵 | [233,120,247,134] | 0.819 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0007-C003 | 表面瑕疵 | [233,120,247,134] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G03 · GEM-0007 · GEM-0007-G03

- 场景：`multiple_scratches`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.522`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C006 | 划痕 | [221,150,244,188] | 0.976 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C007 | 表面瑕疵 | [214,153,227,165] | 0.680 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C008 | 划痕 | [229,154,246,190] | 0.697 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C010 | 表面瑕疵 | [205,160,217,171] | 0.678 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G06 · GEM-0007 · GEM-0007-G06

- 场景：`multiple_scratches`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`scratch`；最大成对 IoU：`0.944`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C014 | 划痕 | [174,172,268,257] | 0.980 | color_blob | 拒绝 | REJ_BOX_OVERLAP_EXCEEDED | R-IOU-01 |
| GEM-0007-C015 | 划痕 | [175,173,267,255] | 0.980 | balanced_cue | 拒绝 | REJ_BOX_OVERLAP_EXCEEDED | R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G07 · GEM-0007 · GEM-0007-G07

- 场景：`multiple_scratches`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.859`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C016 | 划痕 | [148,189,170,278] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C017 | 划痕 | [148,190,172,283] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C024 | 表面瑕疵 | [123,225,139,241] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C027 | 表面瑕疵 | [124,226,138,238] | 0.712 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C028 | 表面瑕疵 | [124,226,138,240] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G08 · GEM-0007 · GEM-0007-G08

- 场景：`multiple_scratches`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.929`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C018 | 表面瑕疵 | [280,195,296,211] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C019 | 表面瑕疵 | [281,196,295,210] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0007-C020 | 表面瑕疵 | [281,197,295,210] | 0.712 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G09 · GEM-0007 · GEM-0007-G09

- 场景：`multiple_scratches`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.796`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C021 | 表面瑕疵 | [371,198,380,207] | 0.608 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0007-C022 | 表面瑕疵 | [348,214,358,228] | 0.699 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C026 | 表面瑕疵 | [348,225,362,246] | 0.694 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C029 | 划痕 | [350,227,363,301] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C030 | 表面瑕疵 | [354,230,365,252] | 0.694 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C031 | 表面瑕疵 | [334,235,348,249] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C032 | 表面瑕疵 | [334,237,347,249] | 0.712 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C034 | 划痕 | [349,245,364,316] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C045 | 崩边 | [347,296,359,314] | 0.708 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C046 | 表面瑕疵 | [370,297,379,306] | 0.621 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C049 | 表面瑕疵 | [351,318,360,327] | 0.586 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G10 · GEM-0007 · GEM-0007-G10

- 场景：`multiple_scratches`
- 触发原因：`category_contradiction, overlap_limit_violation`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.939`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C023 | 划痕 | [258,224,353,256] | 0.979 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0007-C025 | 划痕 | [259,225,355,256] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0007-C040 | 表面瑕疵 | [290,262,299,271] | 0.586 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G12 · GEM-0007 · GEM-0007-G12

- 场景：`multiple_scratches`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.854`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C035 | 划痕 | [251,246,285,349] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C038 | 划痕 | [253,252,286,348] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C048 | 表面瑕疵 | [281,312,290,321] | 0.581 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0007-C050 | 表面瑕疵 | [300,319,309,328] | 0.583 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G13 · GEM-0007 · GEM-0007-G13

- 场景：`multiple_scratches`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`scratch`；最大成对 IoU：`0.922`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C036 | 划痕 | [156,248,257,282] | 0.978 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0007-C037 | 划痕 | [157,248,256,280] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0007-G18 · GEM-0007 · GEM-0007-G18

- 场景：`multiple_scratches`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.546`
- 回溯图像：`data/images/GEM-0007.png`
- 真值文件：`data/ground_truth/GEM-0007.json`；参考文件：`data/reference/GEM-0007.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0007-C051 | 划痕 | [202,337,245,356] | 0.817 | color_blob | 接受 | — | — |
| GEM-0007-C052 | 划痕 | [204,339,269,355] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0007-C053 | 表面瑕疵 | [243,345,270,357] | 0.692 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0007-REF01 | 划痕 | [147,317,235,375] |
| GEM-0007-REF02 | 划痕 | [164,168,212,217] |
| GEM-0007-REF03 | 划痕 | [180,176,269,256] |
| GEM-0007-REF04 | 划痕 | [84,312,221,346] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0008-G05 · GEM-0008 · GEM-0008-G05

- 场景：`chip_cluster`
- 触发原因：`category_contradiction, overlap_limit_violation`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0008.png`
- 真值文件：`data/ground_truth/GEM-0008.json`；参考文件：`data/reference/GEM-0008.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0008-C014 | 表面瑕疵 | [230,194,245,219] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C015 | 表面瑕疵 | [229,195,245,214] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C016 | 表面瑕疵 | [234,205,247,221] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C018 | 表面瑕疵 | [210,211,219,220] | 0.589 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0008-C021 | 表面瑕疵 | [242,221,254,239] | 0.693 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C023 | 表面瑕疵 | [248,234,264,261] | 0.695 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C026 | 划痕 | [270,242,308,263] | 0.693 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C028 | 表面瑕疵 | [257,259,269,269] | 0.695 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C030 | 表面瑕疵 | [263,267,275,285] | 0.695 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C032 | 划痕 | [213,268,251,289] | 0.693 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C033 | 表面瑕疵 | [269,280,285,307] | 0.692 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C034 | 表面瑕疵 | [212,289,226,303] | 0.840 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0008-C035 | 表面瑕疵 | [212,289,226,303] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0008-C038 | 表面瑕疵 | [279,302,295,329] | 0.691 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0008-REF01 | 崩边 | [445,227,469,269] |
| GEM-0008-REF02 | 崩边 | [449,211,475,250] |
| GEM-0008-REF03 | 崩边 | [452,195,473,231] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0008-G09 · GEM-0008 · GEM-0008-G09

- 场景：`chip_cluster`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.933`
- 回溯图像：`data/images/GEM-0008.png`
- 真值文件：`data/ground_truth/GEM-0008.json`；参考文件：`data/reference/GEM-0008.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0008-C022 | 表面瑕疵 | [385,233,401,249] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C024 | 表面瑕疵 | [385,234,400,248] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0008-C025 | 表面瑕疵 | [386,234,400,248] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0008-REF01 | 崩边 | [445,227,469,269] |
| GEM-0008-REF02 | 崩边 | [449,211,475,250] |
| GEM-0008-REF03 | 崩边 | [452,195,473,231] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0008-G11 · GEM-0008 · GEM-0008-G11

- 场景：`chip_cluster`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.773`
- 回溯图像：`data/images/GEM-0008.png`
- 真值文件：`data/ground_truth/GEM-0008.json`；参考文件：`data/reference/GEM-0008.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0008-C029 | 划痕 | [154,265,174,309] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C031 | 划痕 | [156,268,173,308] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C036 | 表面瑕疵 | [165,299,183,311] | 0.690 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C039 | 表面瑕疵 | [160,312,179,329] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C040 | 表面瑕疵 | [158,314,177,332] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0008-C042 | 表面瑕疵 | [159,317,173,331] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0008-REF01 | 崩边 | [445,227,469,269] |
| GEM-0008-REF02 | 崩边 | [449,211,475,250] |
| GEM-0008-REF03 | 崩边 | [452,195,473,231] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0009-G06 · GEM-0009 · GEM-0009-G06

- 场景：`surface_flaws`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.790`
- 回溯图像：`data/images/GEM-0009.png`
- 真值文件：`data/ground_truth/GEM-0009.json`；参考文件：`data/reference/GEM-0009.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0009-C009 | 表面瑕疵 | [279,97,288,106] | 0.599 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0009-C011 | 表面瑕疵 | [265,109,283,127] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0009-C012 | 表面瑕疵 | [254,110,263,119] | 0.655 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0009-C013 | 表面瑕疵 | [266,110,282,126] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0009-C014 | 表面瑕疵 | [267,111,281,125] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0009-C018 | 划痕 | [259,139,299,157] | 0.963 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0009-C020 | 划痕 | [249,142,318,193] | 0.969 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0009-C021 | 划痕 | [282,147,319,192] | 0.980 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0009-C023 | 表面瑕疵 | [261,150,290,165] | 0.722 | color_blob | 接受 | — | — |
| GEM-0009-C024 | 表面瑕疵 | [244,152,253,161] | 0.599 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0009-C025 | 表面瑕疵 | [247,153,269,181] | 0.890 | color_blob | 接受 | — | — |
| GEM-0009-C027 | 表面瑕疵 | [269,160,278,169] | 0.583 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0009-C029 | 划痕 | [248,168,268,198] | 0.755 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0009-C031 | 划痕 | [250,170,302,207] | 0.959 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0009-C034 | 表面瑕疵 | [272,173,279,182] | 0.543 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0009-C035 | 表面瑕疵 | [260,180,276,198] | 0.703 | color_blob | 接受 | — | — |
| GEM-0009-C036 | 划痕 | [267,189,301,208] | 0.771 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0009-REF01 | 表面瑕疵 | [224,132,293,200] |
| GEM-0009-REF02 | 表面瑕疵 | [242,141,311,207] |
| GEM-0009-REF03 | 划痕 | [179,259,198,329] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0009-G13 · GEM-0009 · GEM-0009-G13

- 场景：`surface_flaws`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.941`
- 回溯图像：`data/images/GEM-0009.png`
- 真值文件：`data/ground_truth/GEM-0009.json`；参考文件：`data/reference/GEM-0009.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0009-C037 | 表面瑕疵 | [107,235,123,251] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0009-C038 | 表面瑕疵 | [107,235,124,251] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0009-C039 | 表面瑕疵 | [108,236,122,250] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0009-REF01 | 表面瑕疵 | [224,132,293,200] |
| GEM-0009-REF02 | 表面瑕疵 | [242,141,311,207] |
| GEM-0009-REF03 | 划痕 | [179,259,198,329] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0009-G16 · GEM-0009 · GEM-0009-G16

- 场景：`surface_flaws`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.890`
- 回溯图像：`data/images/GEM-0009.png`
- 真值文件：`data/ground_truth/GEM-0009.json`；参考文件：`data/reference/GEM-0009.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0009-C043 | 划痕 | [168,250,202,334] | 0.980 | color_blob | 接受 | — | — |
| GEM-0009-C044 | 划痕 | [170,251,201,333] | 0.980 | balanced_cue | 接受 | — | — |
| GEM-0009-C045 | 表面瑕疵 | [171,259,188,277] | 0.765 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0009-C050 | 表面瑕疵 | [185,297,202,315] | 0.797 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0009-REF01 | 表面瑕疵 | [224,132,293,200] |
| GEM-0009-REF02 | 表面瑕疵 | [242,141,311,207] |
| GEM-0009-REF03 | 划痕 | [179,259,198,329] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G01 · GEM-0010 · GEM-0010-G01

- 场景：`reflection_noise_only`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C001 | 表面瑕疵 | [254,96,263,105] | 0.640 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C009 | 表面瑕疵 | [244,110,260,126] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0010-C010 | 表面瑕疵 | [244,110,260,126] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0010-C011 | 表面瑕疵 | [245,111,259,125] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G03 · GEM-0010 · GEM-0010-G03

- 场景：`reflection_noise_only`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.941`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C003 | 表面瑕疵 | [304,103,321,119] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0010-C004 | 表面瑕疵 | [305,103,321,119] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0010-C005 | 表面瑕疵 | [306,104,320,118] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C006 | 表面瑕疵 | [284,106,299,128] | 0.704 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C007 | 表面瑕疵 | [279,107,297,125] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C008 | 表面瑕疵 | [279,108,293,122] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G07 · GEM-0010 · GEM-0010-G07

- 场景：`reflection_noise_only`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.106`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C019 | 划痕 | [341,221,350,249] | 0.705 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C024 | 表面瑕疵 | [344,244,352,264] | 0.684 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C026 | 表面瑕疵 | [346,259,354,278] | 0.684 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G08 · GEM-0010 · GEM-0010-G08

- 场景：`reflection_noise_only`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.941`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C020 | 表面瑕疵 | [86,238,102,254] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0010-C021 | 表面瑕疵 | [86,238,102,255] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0010-C022 | 表面瑕疵 | [87,239,101,253] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G09 · GEM-0010 · GEM-0010-G09

- 场景：`reflection_noise_only`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.483`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C023 | 表面瑕疵 | [231,239,239,247] | 0.608 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0010-C025 | 划痕 | [217,258,250,280] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C027 | 表面瑕疵 | [226,262,246,281] | 0.915 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G11 · GEM-0010 · GEM-0010-G11

- 场景：`reflection_noise_only`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.204`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C029 | 划痕 | [355,312,458,453] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C034 | 划痕 | [417,324,444,358] | 0.951 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C036 | 表面瑕疵 | [407,356,422,371] | 0.704 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C043 | 表面瑕疵 | [401,365,415,381] | 0.696 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C045 | 表面瑕疵 | [393,377,408,392] | 0.700 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C046 | 表面瑕疵 | [386,383,403,401] | 0.699 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C047 | 表面瑕疵 | [381,393,396,408] | 0.703 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C050 | 表面瑕疵 | [363,414,381,435] | 0.705 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0010-G16 · GEM-0010 · GEM-0010-G16

- 场景：`reflection_noise_only`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.021`
- 回溯图像：`data/images/GEM-0010.png`
- 真值文件：`data/ground_truth/GEM-0010.json`；参考文件：`data/reference/GEM-0010.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0010-C038 | 划痕 | [65,359,200,461] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0010-C049 | 表面瑕疵 | [128,401,146,417] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G02 · GEM-0011 · GEM-0011-G02

- 场景：`degenerate_combo`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C003 | 表面瑕疵 | [180,99,187,107] | 0.608 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0011-C009 | 表面瑕疵 | [162,119,178,135] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C010 | 表面瑕疵 | [163,120,177,134] | 0.872 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0011-C011 | 表面瑕疵 | [163,120,177,134] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G03 · GEM-0011 · GEM-0011-G03

- 场景：`degenerate_combo`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`0.929`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C004 | 表面瑕疵 | [245,105,261,121] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C005 | 表面瑕疵 | [246,106,259,120] | 0.808 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0011-C006 | 表面瑕疵 | [246,106,260,120] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G04 · GEM-0011 · GEM-0011-G04

- 场景：`degenerate_combo`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C007 | 表面瑕疵 | [317,116,331,130] | 0.872 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0011-C008 | 表面瑕疵 | [317,116,331,130] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0011-C012 | 表面瑕疵 | [323,121,337,141] | 0.694 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G09 · GEM-0011 · GEM-0011-G09

- 场景：`degenerate_combo`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C023 | 表面瑕疵 | [125,161,141,177] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C024 | 表面瑕疵 | [126,162,140,176] | 0.819 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0011-C025 | 表面瑕疵 | [126,162,140,176] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G13 · GEM-0011 · GEM-0011-G13

- 场景：`degenerate_combo`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, surface_flaw`；最大成对 IoU：`0.025`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C029 | 崩边 | [405,211,430,223] | 0.716 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C033 | 表面瑕疵 | [416,222,425,230] | 0.612 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G15 · GEM-0011 · GEM-0011-G15

- 场景：`degenerate_combo`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.051`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C032 | 划痕 | [362,220,400,236] | 0.700 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C034 | 表面瑕疵 | [355,229,367,238] | 0.699 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C037 | 表面瑕疵 | [356,237,367,260] | 0.691 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G16 · GEM-0011 · GEM-0011-G16

- 场景：`degenerate_combo`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.875`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C035 | 划痕 | [260,231,358,268] | 0.977 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0011-C042 | 表面瑕疵 | [310,256,333,271] | 0.690 | color_blob | 接受 | — | — |
| GEM-0011-C044 | 崩边 | [310,257,332,269] | 0.710 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0011-C047 | 表面瑕疵 | [332,265,349,282] | 0.692 | color_blob | 接受 | — | — |
| GEM-0011-C049 | 划痕 | [294,266,324,304] | 0.951 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0011-C050 | 划痕 | [333,266,349,301] | 0.960 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0011-C051 | 划痕 | [292,267,325,306] | 0.950 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0011-C052 | 表面瑕疵 | [279,272,295,286] | 0.776 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C053 | 表面瑕疵 | [279,272,293,286] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C054 | 表面瑕疵 | [346,275,361,294] | 0.655 | color_blob | 接受 | — | — |
| GEM-0011-C058 | 表面瑕疵 | [315,280,324,289] | 0.646 | edge_texture | 接受 | — | — |
| GEM-0011-C059 | 表面瑕疵 | [333,282,349,303] | 0.691 | color_blob | 接受 | — | — |
| GEM-0011-C060 | 表面瑕疵 | [306,285,317,295] | 0.566 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0011-C063 | 表面瑕疵 | [319,293,339,307] | 0.686 | color_blob | 接受 | — | — |
| GEM-0011-C064 | 表面瑕疵 | [319,294,338,306] | 0.685 | balanced_cue | 接受 | — | — |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G18 · GEM-0011 · GEM-0011-G18

- 场景：`degenerate_combo`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.766`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C038 | 表面瑕疵 | [198,244,214,260] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C039 | 表面瑕疵 | [199,245,213,259] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C040 | 表面瑕疵 | [200,247,211,259] | 0.712 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C045 | 划痕 | [160,261,256,307] | 0.978 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C046 | 划痕 | [164,261,258,297] | 0.978 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G22 · GEM-0011 · GEM-0011-G22

- 场景：`degenerate_combo`
- 触发原因：`overlap_limit_violation`
- 组内类别集合：`surface_flaw`；最大成对 IoU：`1.000`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工合并过度重叠的重复框，确认唯一框位与来源。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C055 | 表面瑕疵 | [95,278,111,294] | 0.980 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C056 | 表面瑕疵 | [96,279,110,293] | 0.947 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |
| GEM-0011-C057 | 表面瑕疵 | [96,279,110,293] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01, R-IOU-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0011-G26 · GEM-0011 · GEM-0011-G26

- 场景：`degenerate_combo`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.351`
- 回溯图像：`data/images/GEM-0011.png`
- 真值文件：`data/ground_truth/GEM-0011.json`；参考文件：`data/reference/GEM-0011.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0011-C068 | 表面瑕疵 | [209,352,239,365] | 0.691 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C069 | 划痕 | [211,352,285,369] | 0.980 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C070 | 表面瑕疵 | [230,355,264,368] | 0.692 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C071 | 表面瑕疵 | [284,356,298,371] | 0.695 | balanced_cue | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C072 | 表面瑕疵 | [255,358,286,371] | 0.691 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0011-C074 | 表面瑕疵 | [270,375,279,383] | 0.613 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |
| GEM-0011-C075 | 表面瑕疵 | [272,399,281,408] | 0.586 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01, R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0011-REF01 | 划痕 | [343,304,462,373] |
| GEM-0011-REF02 | 崩边 | [444,308,459,330] |
| GEM-0011-REF03 | 表面瑕疵 | [293,252,356,307] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0012-G03 · GEM-0012 · GEM-0012-G03

- 场景：`normal_mixed_2`
- 触发原因：`category_contradiction`
- 组内类别集合：`chip, scratch, surface_flaw`；最大成对 IoU：`0.800`
- 回溯图像：`data/images/GEM-0012.png`
- 真值文件：`data/ground_truth/GEM-0012.json`；参考文件：`data/reference/GEM-0012.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0012-C004 | 表面瑕疵 | [200,182,214,196] | 0.712 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0012-C005 | 划痕 | [193,185,225,210] | 0.978 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C006 | 表面瑕疵 | [225,185,246,210] | 0.830 | color_blob | 接受 | — | — |
| GEM-0012-C007 | 划痕 | [194,187,249,249] | 0.977 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C009 | 表面瑕疵 | [260,188,269,197] | 0.624 | edge_texture | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0012-C012 | 划痕 | [201,191,249,233] | 0.974 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C015 | 表面瑕疵 | [217,206,225,214] | 0.597 | edge_texture | 拒绝 | REJ_LOW_CONFIDENCE | R-CONF-01 |
| GEM-0012-C018 | 划痕 | [231,215,250,249] | 0.948 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C020 | 划痕 | [193,229,236,266] | 0.965 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C021 | 划痕 | [199,230,237,267] | 0.969 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C022 | 表面瑕疵 | [197,231,217,253] | 0.980 | edge_texture | 接受 | — | — |
| GEM-0012-C024 | 表面瑕疵 | [201,236,215,250] | 0.712 | color_blob | 接受 | — | — |
| GEM-0012-C025 | 表面瑕疵 | [203,238,213,248] | 0.712 | balanced_cue | 接受 | — | — |
| GEM-0012-C027 | 崩边 | [215,261,242,282] | 0.980 | color_blob | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |
| GEM-0012-C028 | 表面瑕疵 | [209,262,240,283] | 0.980 | balanced_cue | 拒绝 | REJ_CATEGORY_MISMATCH | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0012-REF01 | 崩边 | [405,135,429,166] |
| GEM-0012-REF02 | 划痕 | [142,205,186,337] |
| GEM-0012-REF03 | 划痕 | [240,325,265,453] |
| GEM-0012-REF04 | 划痕 | [183,253,281,348] |
| GEM-0012-REF05 | 表面瑕疵 | [175,193,257,274] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

## REVIEW-GEM-0012-G14 · GEM-0012 · GEM-0012-G14

- 场景：`normal_mixed_2`
- 触发原因：`category_contradiction`
- 组内类别集合：`scratch, surface_flaw`；最大成对 IoU：`0.088`
- 回溯图像：`data/images/GEM-0012.png`
- 真值文件：`data/ground_truth/GEM-0012.json`；参考文件：`data/reference/GEM-0012.json`
- 建议动作：人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。

| 候选标识 | 类别 | 框位 xyxy | 置信度 | 来源剖面 | 裁决 | 主理由编号 | 违反规则 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GEM-0012-C041 | 划痕 | [36,319,149,455] | 0.980 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0012-C044 | 表面瑕疵 | [61,341,84,366] | 0.879 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0012-C045 | 表面瑕疵 | [74,357,98,382] | 0.913 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |
| GEM-0012-C049 | 表面瑕疵 | [87,373,111,399] | 0.936 | color_blob | 拒绝 | REJ_NO_REFERENCE | R-CAT-01 |

预标注参考框：

| 参考框标识 | 类别 | 框位 xyxy |
| --- | --- | --- |
| GEM-0012-REF01 | 崩边 | [405,135,429,166] |
| GEM-0012-REF02 | 划痕 | [142,205,186,337] |
| GEM-0012-REF03 | 划痕 | [240,325,265,453] |
| GEM-0012-REF04 | 划痕 | [183,253,281,348] |
| GEM-0012-REF05 | 表面瑕疵 | [175,193,257,274] |

- [ ] 质检员确认真实类别与框位
- [ ] 记录最终采信候选与处理结论

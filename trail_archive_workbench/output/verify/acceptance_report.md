# 验收核对报告（合成真值）

总体结论：✅ 通过
核心指标/错误码门禁：通过；复核工作流门禁：通过

## 逐页真值核对

| 页面 | 场景 | 版本 | 印章IoU | 印章Prec | 印章Rec | 文字Recall | 覆盖笔画Recall | 章外笔画Recall | 交叉归属Recall | 章内误判文字px | 背景MAE | 复核 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P01_seal_on_stroke | seal_covers_stroke | v1 | 0.9959 | 0.9959 | 1.0000 | 0.9954 | 0.9041 | 1.0000 | 0.7697 | 787 | 5.74 | 否 |
| P02_seal_blank | seal_blank_only | v1 | 0.9964 | 0.9964 | 1.0000 | 1.0000 | 0.0000 | 1.0000 | 0.0000 | 0 | 11.333 | 否 |
| P03_crease_through_seal | crease_through_seal | v1 | 0.9965 | 0.9965 | 1.0000 | 1.0000 | 0.0000 | 1.0000 | 0.0000 | 0 | 4.93 | 否 |
| P04_whole_stroke_hidden | whole_stroke_covered_review | v1 | 0.9956 | 0.9956 | 1.0000 | 0.9942 | 0.6711 | 0.9997 | 0.5099 | 139 | 4.188 | 是 |
| P05_two_stroke_crossing | two_strokes_under_seal | v1 | 0.9961 | 0.9961 | 1.0000 | 0.9880 | 0.8820 | 0.9998 | 0.7085 | 2152 | 8.41 | 否 |

## 检查项

| 检查 | 结果 | 明细 |
|---|---|---|
| P01_seal_on_stroke:seal_iou_min | PASS | seal_iou_min=0.9959 gate seal_iou_min 0.9 |
| P01_seal_on_stroke:text_recall_min | PASS | text_recall_min=0.9954 gate text_recall_min 0.9 |
| P01_seal_on_stroke:covered_recall_min | PASS | covered_recall_min=0.9041 gate covered_recall_min 0.8 |
| P02_seal_blank:seal_iou_min | PASS | seal_iou_min=0.9964 gate seal_iou_min 0.9 |
| P02_seal_blank:text_recall_min | PASS | text_recall_min=1.0000 gate text_recall_min 0.97 |
| P02_seal_blank:false_text_in_seal_max | PASS | false_text_in_seal_max=0.0000 gate false_text_in_seal_max 500.0 |
| P03_crease_through_seal:seal_iou_min | PASS | seal_iou_min=0.9965 gate seal_iou_min 0.9 |
| P03_crease_through_seal:text_recall_min | PASS | text_recall_min=1.0000 gate text_recall_min 0.97 |
| P03_crease_through_seal:crease_reduction_min | PASS | crease_reduction_min=0.7121 gate crease_reduction_min 0.5 |
| P03_crease_through_seal:bg_red_residual_max | PASS | bg_red_residual_max=8.6150 gate bg_red_residual_max 12.0 |
| P05_two_stroke_crossing:seal_iou_min | PASS | seal_iou_min=0.9961 gate seal_iou_min 0.9 |
| P05_two_stroke_crossing:text_recall_min | PASS | text_recall_min=0.9880 gate text_recall_min 0.9 |
| P05_two_stroke_crossing:covered_recall_min | PASS | covered_recall_min=0.8820 gate covered_recall_min 0.78 |
| E_DECODE_corrupt_image | PASS | E_DECODE: E_DECODE: 扫描图像无法解码: UnidentifiedImageError: cannot identify image file '/home/liang/feedback/uid42a8691e-default-943/trail_archive_workbench/data/bad_ |
| E_SCHEMA_missing_page_id | PASS | E_SCHEMA field=manifest.pages[0].page_id page=None |
| E_SCHEMA_missing_meta_field | PASS | E_SCHEMA page=BAD_META field=meta.page_id |
| error_list_sorted_by_page_id | PASS | ['P01_seal_on_stroke', 'P02_seal_blank', 'P03_crease_through_seal', 'P04_whole_stroke_hidden', 'P05_two_stroke_crossing'] |
| P04_flagged_for_review | PASS | MISSING_STROKE;LOW_CROSS_CONF;HIGH_AMBIGUITY |
| verdicts_stable_sorted | PASS | 2 条裁决，台账 verdicts_sorted.json |
| P04_reject_bound_to_current_version | PASS | current=v1, verdicts=[('reject', 'v1')] |
| search_library_excludes_rejected_P04 | PASS | admitted=['P01_seal_on_stroke', 'P02_seal_blank', 'P03_crease_through_seal', 'P05_two_stroke_crossing'] |

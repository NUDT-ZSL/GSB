# 器官形态与术语核验报告

- 任务编号：`plate-pilot-2026-12`
- 输入版本：`v_45e4ccaf677366f0`
- 物种：`SYN-001` / 密脉新录种一号
- 复核阈值：85.000
- 结论：review_required

| 器官 | 术语 | 实测比例 | 允许区间 | 主脉相对长度 | 分支角(deg) | 得分 | 状态 |
|---|---|---|---|---|---|---|---|
| 叶 | LEAF_OVATE, MARGIN_ENTIRE, VEN_PINNATE | 1.717 | [1.200, 1.800] | 0.879 | 52.577, 42.350, 54.764, 35.788, 58.019, 46.370 | 100.000 | pass |
| 花瓣 | PETAL_OBOVATE | 2.143 | [1.200, 2.000] | 0.840 | NA | 78.571 | review |
| 萼片 | SEPAL_TRIANGULAR | 2.500 | [0.800, 2.500] | 0.840 | NA | 100.000 | pass |

## 失配明细

### 花瓣 (petal)
- `PETAL_OBOVATE` `length_width_ratio`：实测 2.143，允许 [1.200, 2.000]；尺寸越过术语允许区间（偏大）

## 人工复核清单

- 花瓣 (petal)：得分 78.571；触发原因 score_below_threshold, size_outside_term_interval；失配术语 PETAL_OBOVATE
  - `PETAL_OBOVATE` `length_width_ratio`：实测 2.143，允许 [1.200, 2.000]；尺寸越过术语允许区间（偏大）

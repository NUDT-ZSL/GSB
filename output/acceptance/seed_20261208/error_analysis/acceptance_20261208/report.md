# 牙冠形态分析报告：acceptance_20261208

- 输入目录：`/home/liang/feedback/uid42a8691e-default-1101/output/acceptance/seed_20261208/view_error_case`
- 输入指纹：`f095e4ee2b8575a41f82f81ab4233e62543fec6e4962f2dd0801a9a000d266a3`
- 视角：8，有效 7
- 待补全区段：3
- 状态：`partial_view_errors`

## 视角校验

- `V03`：`E_VIEW`，calibration/image dimension mismatch: calibration=701x420, actual=700x420

## 缺牙区建议

| 区域 | 牙位 | 分类 | 置信度 | 覆盖率缺口 | 预测残差 | 源视角与权重 | 源匹配残差 |
|---|---|---|---|---|---|---|---|
| `site_11` | 11 | 必须重新取模 (`remold_required`) | 0.3523 | 0.9593 | 0.0799 | V01=0.2165, V02=0.1068, V04=0.2279, V05=0.2276, V06=0.1095, V07=0.1117 | V01=0.0185, V02=0.0242, V04=0.0178, V05=0.0085, V06=0.0303, V07=0.0193 |
| `site_22` | 22 | 需人工补画 (`manual_inpaint`) | 0.7015 | 0.3961 | 0.0799 | V01=0.2165, V02=0.1068, V04=0.2279, V05=0.2276, V06=0.1095, V07=0.1117 | V01=0.0185, V02=0.0242, V04=0.0178, V05=0.0085, V06=0.0303, V07=0.0193 |
| `site_25` | 25 | 可自动补全 (`auto_complete`) | 0.9286 | 0.0000 | 0.1127 | V00=0.2011, V01=0.0976, V02=0.0942, V04=0.3088, V06=0.2048, V07=0.0934 | V00=0.0237, V01=0.0342, V02=0.0250, V04=0.0311, V06=0.0187, V07=0.0458 |

## 分类清单

- `auto_complete`：site_25
- `manual_inpaint`：site_22
- `remold_required`：site_11

## 重跑一致性

- 状态：`same_input_field_mismatch`
- 输入是否变化：`False`
- 关键字段是否一致：`False`

## 输出

- `view_features.csv` / `features.json`：逐视角特征点表
- `matching.json` / `cross_view_matches.csv`：跨视角对应点与残差
- `coverage.json` / `coverage_union.png`：像素级覆盖清单与覆盖图
- `design_regions.json`：待补全区段与邻接边界走向
- `predictions.json` / `morphology_map.png`：预测边界、咬合接触与置信度
- `recommendations.json` / `recommendations.csv`：互斥三类建议与源视角依据
- `readback_snapshot.json`：SQLite 回读快照

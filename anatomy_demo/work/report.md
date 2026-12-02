# 解剖层级交互演示报告

- 固定种子: `20261203`；层级版本: `27c45ad15b6a0c82`
- 采样密度 step=0.25；冲突阈值=0.5；视点=[0.0, 0.0, 14.0]
- 操作步数: 14；业务错误: 0；结束版本: v10

## 步骤 1 · v1 · `select`

- 输入: `{"op": "select", "id": "O01"}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.85 | 0.850 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.425 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.383 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.383 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.383 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.425 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.425 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.383 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.383 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.383 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.680 |

- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (12/12)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=1.0000 (12/12)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (12/12)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.25（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 无；受影响遮挡对 无

## 步骤 2 · v2 · `opacity`

- 输入: `{"op": "opacity", "id": "O01", "value": 0.5}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (12/12)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=1.0000 (12/12)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (12/12)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O01, O12, O06, O09, O08, O07, O02, O10, O05, O04, O03；受影响遮挡对 O01|O02, O01|O03, O01|O04, O01|O05, O01|O06, O01|O07, O01|O08, O01|O09, O01|O10, O01|O12, O02|O03, O02|O04, O02|O05, O02|O06, O02|O07, O02|O08, O02|O09, O02|O10, O02|O12, O03|O04, O03|O05, O03|O06, O03|O07, O03|O08, O03|O09, O03|O10, O03|O12, O04|O05, O04|O06, O04|O07, O04|O08, O04|O09, O04|O10, O04|O12, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12, O06|O07, O06|O08, O06|O09, O06|O10, O06|O12, O07|O08, O07|O09, O07|O10, O07|O12, O08|O09, O08|O10, O08|O12, O09|O10, O09|O12, O10|O12

## 步骤 3 · v3 · `clip`

- 输入: `{"op": "clip", "target": "O07", "normal": [0.0, 1.0, 0.0], "offset": -1.5}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O07`: **命中**，面积 1.30703625，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (12/12)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (43/43)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=1.0000 (12/12)
  - `O06` → `O07` ratio=1.0000 (43/43)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (12/12)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O07；受影响遮挡对 O01|O07, O02|O07, O03|O07, O04|O07, O05|O07, O06|O07, O07|O08, O07|O09, O07|O10, O07|O12

## 步骤 4 · v4 · `clip`

- 输入: `{"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 4.0}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **未命中** — 平面整体偏出包围盒 (`plane_outside_bbox`)
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (12/12)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=1.0000 (12/12)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (12/12)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S11** [reposition_plane] 把剖切平面沿法向反向移动 2.750 至 O05 包围盒中心（依据: clip_miss:O05:plane_outside_bbox，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O05；受影响遮挡对 O01|O05, O01|O07, O02|O05, O02|O07, O03|O05, O03|O07, O04|O05, O04|O07, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12, O06|O07, O07|O08, O07|O09, O07|O10, O07|O12

## 步骤 5 · v5 · `clip`

- 输入: `{"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.8}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **未命中** — 仅擦到边界 (`grazing_boundary`)
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (12/12)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=1.0000 (12/12)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (12/12)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=1.0000，覆盖面 1）
  - **S11** [reposition_plane] 把擦边剖切平面向 O05 实体内部平移 0.550（新偏移 1.250）（依据: clip_miss:O05:grazing_boundary，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O05；受影响遮挡对 O01|O05, O02|O05, O03|O05, O04|O05, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12

## 步骤 6 · v6 · `hide`

- 输入: `{"op": "hide", "id": "O02"}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 否 | 否 | O02 | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 否 | O02 | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 否 | O02 | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 否 | O02 | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 否 | O02 | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **未命中** — 目标被祖先隐藏不可见 (`target_hidden`)
- 遮挡冲突清单:
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 5）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 5）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S04** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S06** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S07** [expand_ancestors] 按祖先链先展开隐藏节点 ['O02']，再剖切 O05（依据: clip_miss:O05:target_hidden，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O02, O10, O05, O04, O03；受影响遮挡对 O01|O02, O01|O03, O01|O04, O01|O05, O01|O10, O02|O03, O02|O04, O02|O05, O02|O06, O02|O07, O02|O08, O02|O09, O02|O10, O02|O12, O03|O04, O03|O05, O03|O06, O03|O07, O03|O08, O03|O09, O03|O10, O03|O12, O04|O05, O04|O06, O04|O07, O04|O08, O04|O09, O04|O10, O04|O12, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12, O06|O10, O07|O10, O08|O10, O09|O10, O10|O12

## 步骤 7 · v7 · `clip`

- 输入: `{"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.2}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 否 | 否 | O02 | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 否 | O02 | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 否 | O02 | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 否 | O02 | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 否 | O02 | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **未命中** — 目标被祖先隐藏不可见 (`target_hidden`)
- 遮挡冲突清单:
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 5）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 5）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S04** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S06** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S07** [expand_ancestors] 按祖先链先展开隐藏节点 ['O02']，再剖切 O05（依据: clip_miss:O05:target_hidden，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O05；受影响遮挡对 无

## 步骤 8 · v8 · `show`

- 输入: `{"op": "show", "id": "O02"}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **命中**，面积 0.54667909，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (20/20)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=0.9000 (18/20)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (20/20)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O02, O10, O05, O04, O03；受影响遮挡对 O01|O02, O01|O03, O01|O04, O01|O05, O01|O10, O02|O03, O02|O04, O02|O05, O02|O06, O02|O07, O02|O08, O02|O09, O02|O10, O02|O12, O03|O04, O03|O05, O03|O06, O03|O07, O03|O08, O03|O09, O03|O10, O03|O12, O04|O05, O04|O06, O04|O07, O04|O08, O04|O09, O04|O10, O04|O12, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12, O06|O10, O07|O10, O08|O10, O09|O10, O10|O12

## 步骤 9 · v9 · `clip`

- 输入: `{"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.2}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **命中**，面积 0.54667909，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (20/20)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=0.9000 (18/20)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (20/20)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O05；受影响遮挡对 O01|O05, O02|O05, O03|O05, O04|O05, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12

## 步骤 10 · v10 · `opacity`

- 输入: `{"op": "opacity", "id": "O03", "value": 0.2}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.20 | 0.050 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **命中**，面积 0.54667909，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (20/20)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=0.9000 (18/20)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (20/20)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O03；受影响遮挡对 O01|O03, O02|O03, O03|O04, O03|O05, O03|O06, O03|O07, O03|O08, O03|O09, O03|O10, O03|O12

## 步骤 11 · v7 · `rollback`

- 输入: `{"op": "rollback", "version": 7}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 否 | 否 | O02 | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 否 | O02 | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 否 | O02 | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 否 | O02 | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 否 | O02 | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **未命中** — 目标被祖先隐藏不可见 (`target_hidden`)
- 遮挡冲突清单:
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 5）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 5）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S04** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S06** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S07** [expand_ancestors] 按祖先链先展开隐藏节点 ['O02']，再剖切 O05（依据: clip_miss:O05:target_hidden，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O01, O02, O03, O04, O05, O10, O06, O07, O08, O09, O12；受影响遮挡对 O01|O06, O01|O07, O01|O08, O01|O09, O01|O12, O06|O07, O06|O08, O06|O09, O06|O12, O07|O08, O07|O09, O07|O12, O08|O09, O08|O12, O09|O12

## 步骤 12 · v8 · `show`

- 输入: `{"op": "show", "id": "O02"}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **命中**，面积 0.54667909，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (20/20)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=0.9000 (18/20)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (20/20)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O02, O10, O05, O04, O03；受影响遮挡对 O01|O02, O01|O03, O01|O04, O01|O05, O01|O10, O02|O03, O02|O04, O02|O05, O02|O06, O02|O07, O02|O08, O02|O09, O02|O10, O02|O12, O03|O04, O03|O05, O03|O06, O03|O07, O03|O08, O03|O09, O03|O10, O03|O12, O04|O05, O04|O06, O04|O07, O04|O08, O04|O09, O04|O10, O04|O12, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12, O06|O10, O07|O10, O08|O10, O09|O10, O10|O12

## 步骤 13 · v9 · `clip`

- 输入: `{"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.2}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **命中**，面积 0.54667909，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (20/20)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=0.9000 (18/20)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (20/20)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 O05；受影响遮挡对 O01|O05, O02|O05, O03|O05, O04|O05, O05|O06, O05|O07, O05|O08, O05|O09, O05|O10, O05|O12

## 步骤 14 · v10 · `select`

- 输入: `{"op": "select", "id": "O05"}`

| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |
| --- | --- | --- | --- | --- | --- | --- |
| O01 | 躯干 | 是 | 是 | — | 0.50 | 0.500 |
| O02 | 胸腔 | 是 | 是 | — | 0.50 | 0.250 |
| O03 | 左肺 | 是 | 是 | — | 0.90 | 0.225 |
| O04 | 右肺 | 是 | 是 | — | 0.90 | 0.225 |
| O05 | 心脏 | 是 | 是 | — | 0.90 | 0.225 |
| O10 | 胸骨 | 是 | 是 | — | 1.00 | 0.250 |
| O06 | 腹腔 | 是 | 是 | — | 0.50 | 0.250 |
| O07 | 肝脏 | 是 | 是 | — | 0.90 | 0.225 |
| O08 | 胃 | 是 | 是 | — | 0.90 | 0.225 |
| O09 | 肾脏 | 是 | 是 | — | 0.90 | 0.225 |
| O12 | 膈肌 | 是 | 是 | — | 0.80 | 0.400 |

- 剖切 `O05`: **命中**，面积 0.54667909，命中三角形 24
- 遮挡冲突清单:
  - `O01` → `O02` ratio=1.0000 (143/143)
  - `O01` → `O03` ratio=1.0000 (32/32)
  - `O01` → `O04` ratio=1.0000 (32/32)
  - `O01` → `O05` ratio=1.0000 (20/20)
  - `O01` → `O06` ratio=1.0000 (156/156)
  - `O01` → `O07` ratio=1.0000 (24/24)
  - `O01` → `O08` ratio=1.0000 (20/20)
  - `O01` → `O09` ratio=1.0000 (6/6)
  - `O01` → `O10` ratio=1.0000 (14/14)
  - `O01` → `O12` ratio=1.0000 (13/13)
  - `O10` → `O05` ratio=0.9000 (18/20)
  - `O06` → `O07` ratio=1.0000 (24/24)
  - `O06` → `O08` ratio=1.0000 (20/20)
  - `O06` → `O09` ratio=1.0000 (6/6)
  - `O02` → `O03` ratio=1.0000 (32/32)
  - `O02` → `O04` ratio=1.0000 (32/32)
  - `O02` → `O05` ratio=1.0000 (20/20)
  - `O08` → `O09` ratio=1.0000 (6/6)
- 调整建议:
  - **S01** [hide_upper] 隐藏上层遮挡器官 O01 躯干（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S02** [lower_opacity] 降低上层器官 O01 躯干 的透明度至 0.17（依据: conflict:O01->O02:ratio=1.0000, conflict:O01->O03:ratio=1.0000, conflict:O01->O04:ratio=1.0000, conflict:O01->O05:ratio=1.0000, conflict:O01->O06:ratio=1.0000, conflict:O01->O07:ratio=1.0000, conflict:O01->O08:ratio=1.0000, conflict:O01->O09:ratio=1.0000, conflict:O01->O10:ratio=1.0000, conflict:O01->O12:ratio=1.0000，覆盖面 10）
  - **S03** [hide_upper] 隐藏上层遮挡器官 O02 胸腔（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S04** [hide_upper] 隐藏上层遮挡器官 O06 腹腔（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S05** [lower_opacity] 降低上层器官 O02 胸腔 的透明度至 0.17（依据: conflict:O02->O03:ratio=1.0000, conflict:O02->O04:ratio=1.0000, conflict:O02->O05:ratio=1.0000，覆盖面 3）
  - **S06** [lower_opacity] 降低上层器官 O06 腹腔 的透明度至 0.17（依据: conflict:O06->O07:ratio=1.0000, conflict:O06->O08:ratio=1.0000, conflict:O06->O09:ratio=1.0000，覆盖面 3）
  - **S07** [hide_upper] 隐藏上层遮挡器官 O08 胃（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S08** [hide_upper] 隐藏上层遮挡器官 O10 胸骨（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
  - **S09** [lower_opacity] 降低上层器官 O08 胃 的透明度至 0.25（依据: conflict:O08->O09:ratio=1.0000，覆盖面 1）
  - **S10** [lower_opacity] 降低上层器官 O10 胸骨 的透明度至 0.25（依据: conflict:O10->O05:ratio=0.9000，覆盖面 1）
- 局部重算核对: 全部一致；受影响器官 无；受影响遮挡对 无

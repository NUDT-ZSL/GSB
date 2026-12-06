# 部件族适配关系完整性报告

裁决：`COMMIT_ALL`；回滚族：无。

汇总：4 个族、10 个部件、12 条适配；缺失反查 8 件、悬空外键 0 条、循环成员 0 个、唯一冲突 0 组。

| 部件族 | 处置 | 部件数 | 适配数 | 缺失反查部件 | 悬空适配 | 循环成员 | 唯一冲突 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `F-BRAKE` 制动族 | committed | 3 | 3 | 3 | 0 | 0 | 0 |
| `F-ELECTRIC` 电动族 | committed | 2 | 2 | 2 | 0 | 0 | 0 |
| `F-ENGINE` 发动机族 | committed | 3 | 4 | 1 | 0 | 0 | 0 |
| `F-STEER` 转向族 | committed | 2 | 3 | 2 | 0 | 0 | 0 |

## F-BRAKE 制动族（committed）

- 缺失反查关系的部件：
  - `P-BRK-01` 前制动片组件：no_reverse_pointer：部件未填写反查主适配关系
  - `P-BRK-02` 制动卡钳活塞：no_reverse_pointer：部件未填写反查主适配关系
  - `P-BRK-03` 电子驻车执行器：no_reverse_pointer：部件未填写反查主适配关系

## F-ELECTRIC 电动族（committed）

- 缺失反查关系的部件：
  - `P-ELE-01` 高压线束总成：no_reverse_pointer：部件未填写反查主适配关系
  - `P-ELE-02` 驱动电机逆变器：no_reverse_pointer：部件未填写反查主适配关系

## F-ENGINE 发动机族（committed）

- 缺失反查关系的部件：
  - `P-ENG-02` 涡轮增压器密封圈：no_reverse_pointer：部件未填写反查主适配关系

## F-STEER 转向族（committed）

- 缺失反查关系的部件：
  - `P-STR-01` 转向助力泵：no_reverse_pointer：部件未填写反查主适配关系
  - `P-STR-02` 方向机拉杆球头：no_reverse_pointer：部件未填写反查主适配关系

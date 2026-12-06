# 部件族适配关系完整性报告

裁决：`PARTIAL_COMMIT`；回滚族：`F-BAD`。

汇总：5 个族、10 个部件、15 条适配；缺失反查 7 件、悬空外键 1 条、循环成员 5 个、唯一冲突 1 组。

| 部件族 | 处置 | 部件数 | 适配数 | 缺失反查部件 | 悬空适配 | 循环成员 | 唯一冲突 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `F-BAD` 隔离复核族（构造冲突样本） | family_rolled_back | 2 | 6 | 0 | 1 | 5 | 1 |
| `F-BRAKE` 制动族 | committed | 2 | 2 | 2 | 0 | 0 | 0 |
| `F-ELECTRIC` 电动族 | committed | 2 | 2 | 2 | 0 | 0 | 0 |
| `F-ENGINE` 发动机族 | committed | 2 | 3 | 1 | 0 | 0 | 0 |
| `F-STEER` 转向族 | committed | 2 | 2 | 2 | 0 | 0 | 0 |

## F-BAD 隔离复核族（构造冲突样本）（family_rolled_back）

- 缺失反查关系的部件：无
- 外键悬空的适配记录：
  - `fitments:FT-ORPHAN` [fitments.part_id -> parts.part_id] 缺失 `P-GHOST-404`（语句序号 33）
- 仍处于循环引用中的成员（5）：`fitments:FT-CYC-A`, `fitments:FT-CYC-B`, `fitments:FT-CYC-C`, `parts:P-BAD-01`, `parts:P-BAD-02`
  - 循环组：`CYC-001`
- 唯一冲突：
  - `UQ-001` fitments.(part_id+vehicle_model) 键=['P-BAD-01', '重复适配车型-DUP'] 发生序号=[31, 32]

## F-BRAKE 制动族（committed）

- 缺失反查关系的部件：
  - `P-BRK-01` 前制动片组件：no_reverse_pointer：部件未填写反查主适配关系
  - `P-BRK-02` 制动卡钳活塞：no_reverse_pointer：部件未填写反查主适配关系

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

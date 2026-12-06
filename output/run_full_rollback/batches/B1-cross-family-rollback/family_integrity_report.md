# 部件族适配关系完整性报告

裁决：`FULL_ROLLBACK`；回滚族：无。

汇总：2 个族、3 个部件、6 条适配；缺失反查 1 件、悬空外键 1 条、循环成员 4 个、唯一冲突 1 组。

| 部件族 | 处置 | 部件数 | 适配数 | 缺失反查部件 | 悬空适配 | 循环成员 | 唯一冲突 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `F-CROSS-A` 跨族循环样本-A | transaction_rolled_back | 2 | 4 | 1 | 1 | 2 | 1 |
| `F-CROSS-B` 跨族循环样本-B | transaction_rolled_back | 1 | 2 | 0 | 0 | 2 | 0 |

## F-CROSS-A 跨族循环样本-A（transaction_rolled_back）

- 缺失反查关系的部件：
  - `P-CRA-02` 跨族孤儿族部件：no_reverse_pointer：部件未填写反查主适配关系
- 外键悬空的适配记录：
  - `fitments:FT-XORPH` [fitments.part_id -> parts.part_id] 缺失 `P-GHOST-X`（语句序号 9）
- 仍处于循环引用中的成员（2）：`fitments:FT-CR-A`, `parts:P-CRA-01`
  - 循环组：`CYC-001`
- 唯一冲突：
  - `UQ-001` fitments.(part_id+vehicle_model) 键=['P-CRA-01', '跨族重复车型'] 发生序号=[7, 8]

## F-CROSS-B 跨族循环样本-B（transaction_rolled_back）

- 缺失反查关系的部件：无
- 仍处于循环引用中的成员（2）：`fitments:FT-CR-B`, `parts:P-CRB-01`
  - 循环组：`CYC-001`

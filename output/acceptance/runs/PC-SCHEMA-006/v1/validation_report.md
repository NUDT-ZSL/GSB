# 展开图校验错误清单：PC-SCHEMA-006

错误 3 项，警告 0 项；已拒绝进入三维生成流程。

| 错误编号 | 代码 | 元素类型 | 元素编号 | 原因 |
| --- | --- | --- | --- | --- |
| E-001 | `ANGLE_RANGE_REVERSED` | connection | `E-HR` | 连接边 E-HR 的折叠角度范围上下限颠倒：[120, 80]，应为下限 <= 上限。 |
| E-002 | `ANGLE_RANGE_DEGENERATE` | connection | `E-HT` | 连接边 E-HT 的折叠角度范围退化：上下限均为 90，区间宽度必须大于 0。 |
| E-003 | `CONNECTION_ID_DUPLICATE` | connection | `E-HL` | 连接边编号 E-HL 重复；编号必须唯一。 |

- `E-001` [ANGLE_RANGE_REVERSED] connection `E-HR`：连接边 E-HR 的折叠角度范围上下限颠倒：[120, 80]，应为下限 <= 上限。
- `E-002` [ANGLE_RANGE_DEGENERATE] connection `E-HT`：连接边 E-HT 的折叠角度范围退化：上下限均为 90，区间宽度必须大于 0。
- `E-003` [CONNECTION_ID_DUPLICATE] connection `E-HL`：连接边编号 E-HL 重复；编号必须唯一。

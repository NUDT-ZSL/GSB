# 展开图校验错误清单：PC-REF-002

错误 4 项，警告 0 项；已拒绝进入三维生成流程。

| 清单编号 | 代码 | 元素类型 | 元素编号 | 原因 |
| --- | --- | --- | --- | --- |
| V-001 | `CONNECTION_FACE_REF_OUT_OF_RANGE` | connection | `E-HL` | 连接边 E-HL 引用的折面下标 9 不存在（折面下标范围 0..5）。 |
| V-002 | `ENDPOINT_PAIR_FACE_B_MISMATCH` | connection | `E-HL` | 连接边 E-HL 的 B 侧端点 V1_1 不属于折面下标 9。 |
| V-003 | `ENDPOINT_PAIR_FACE_B_MISMATCH` | connection | `E-HL` | 连接边 E-HL 的 B 侧端点 V1_2 不属于折面下标 9。 |
| V-004 | `FOLD_GRAPH_DISCONNECTED` | connection | `PC-REF-002` | 以折线连接关系构建的折叠图未覆盖折面下标：1；无法从根折面逐级生成。 |

- `E-001` [CONNECTION_FACE_REF_OUT_OF_RANGE] connection `E-HL`：连接边 E-HL 引用的折面下标 9 不存在（折面下标范围 0..5）。
- `E-002` [ENDPOINT_PAIR_FACE_B_MISMATCH] connection `E-HL`：连接边 E-HL 的 B 侧端点 V1_1 不属于折面下标 9。
- `E-003` [ENDPOINT_PAIR_FACE_B_MISMATCH] connection `E-HL`：连接边 E-HL 的 B 侧端点 V1_2 不属于折面下标 9。
- `E-004` [FOLD_GRAPH_DISCONNECTED] connection `PC-REF-002`：以折线连接关系构建的折叠图未覆盖折面下标：1；无法从根折面逐级生成。

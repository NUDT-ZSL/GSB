# ESR1 刺绣针迹复核协议（v1）

题面描述了业务字段与验收口径，但没有给出字节偏移和文件编码。本工程将本地输入契约
固定为可复现的 **ESR1（Embroidery Stitch Record 1）**：定宽 40 字节小端记录流，
配套纯文本编号清单、整数 tick 边界和十进制标度定义。C++ 内核、Python 生成器和
独立 Python oracle 均按本文档实现；验收器直接从二进制字节重算参考值。

## 1. 定宽记录布局

每条记录固定 40 字节，无 magic、无填充、无换行；多文件按命令行顺序拼接后参与同一批
归约，最终结果只依赖记录多重集合。

| 偏移 | 宽度 | 字段 | 类型/编码 | 业务含义 |
|---:|---:|---|---|---|
| 0 | 4 | `station_id` | 小端 `int32` | 工位号，必须出现在 `stations.txt` |
| 4 | 4 | `color_segment_id` | 小端 `uint32` | 颜色区段号，必须出现在 `colors.txt` |
| 8 | 4 | `stitch_index` | 小端 `uint32` | 工位内针序号；同一工位内按它重建针序 |
| 12 | 4 | `x_fixed` | 小端 `int32` | X 针位定点整数，单位为 raw tick |
| 16 | 4 | `y_fixed` | 小端 `int32` | Y 针位定点整数，单位为 raw tick |
| 20 | 2 | `scale_code` | 小端 `uint16` | 针距标度定义编号 |
| 22 | 2 | `flags` | 小端 `uint16` | 保留标志，当前为 0 |
| 24 | 8 | `timestamp_ns` | 小端 `uint64` | 时间戳，仅用于确定性排序的平局项 |
| 32 | 8 | `reserved` | 字节 | 保留字节，当前生成器写零 |

文件长度必须是 40 的整数倍；否则 CLI 报 `TRUNCATED_RECORD_STREAM`，不会静默吞掉尾部。

## 2. 配套定义文件

### 工位与颜色清单

`stations.txt` 与 `colors.txt` 每行一个十进制编号；`#`、`//` 和空行被忽略，也接受
CSV 首列或 JSON 整数数组。加载后排序并去重。

输出单元是两个合法清单的**完整笛卡尔积**：

```text
station_count × color_count
```

因此没有任何记录的工位仍有全部颜色单元；没有针迹的 `(station, color)` 单元也会输出
零计数，不会被丢弃或并入相邻单元。

### 允许针位边界

`boundary.properties` 使用 raw tick 整数和闭区间：

```properties
x_min=-180000
x_max=180000
y_min=-180000
y_max=180000
```

也可用 `station.<station_id>.<field>=...` 为单个工位提供覆盖边界；未提供时使用全局边界。

越界判定在定点整数域直接完成：

```text
x_min <= x_fixed <= x_max 且 y_min <= y_fixed <= y_max
```

该比较不经过浮点或标度乘法，`int32` 极值和边界值不会因换算精度被误判。

### 针距标度

`scales.properties` 将 `scale_code` 映射为每个 raw tick 对应的毫米数：

```properties
default_mm_per_tick=0.0010000000
scale.0=0.0010000000
scale.1=0.0012500000
scale.2=0.0008000000
```

相邻同色针迹的物理间距为：

```text
d_mm = hypot(x_current - x_previous, y_current - y_previous)
       * scale_mm_per_tick[current.scale_code]
```

坐标差平方先在 GCC `__int128` 中计算，再转换到 `long double`；C++ 累加使用 Kahan
补偿。Python oracle 使用 `math.hypot` 与浮点 Kahan 求和，因此两侧差异保持在机器精度
量级，远低于题面 `1e-7` 上限。

## 3. 去重与确定性顺序

同一物理针迹的业务身份是：

```text
(station_id, stitch_index)
```

重复工位上报通常是整条记录或同一针迹的多次副本。内核先按
`(station_id, stitch_index, color, x, y, scale_code, flags, timestamp)` 排序，再按
业务身份相邻去重；相同身份的重复行只保留排序后的第一条。输入行数与唯一针迹数之差
记入 `duplicate_records_removed`。

该规则使以下变化完全不影响统计：

- 原始记录到达顺序被打乱；
- 同一文件被重新分片为多个 `.bin`；
- 多个分片以不同命令行顺序提交；
- 同一批记录被复制后重新洗牌。

## 4. 颜色连续段与平均针距

去重后，按工位内 `stitch_index` 升序扫描全局针序。对每个工位维护上一针颜色：

- 当前针颜色与上一针不同时，当前 `(station, color)` 单元的
  `color_segment_count` 加一；
- 第一针也产生一个连续段；
- 同一颜色 ID 多次出现的不同游程分别计数。

例如颜色序列 `A A B B A` 中，颜色 A 有 2 个连续段，颜色 B 有 1 个。

平均针距只累加**同一颜色连续游程内部**的相邻针距：只有当前针与上一针同工位且同颜色
时才计入该颜色单元。颜色切换处的跨色连接不混入任一颜色区段的平均针距。每个长度为
`k` 的同色游程贡献 `k-1` 个间距，因此对一个单元有：

```text
distance_gap_count = stitch_count - color_segment_count
```

口径边界：

- 单元针迹数为 0：`average_stitch_distance_mm = null`，状态 `empty_unit`；
- 单元有针迹但所有游程都是单点：均值为 `null`，状态
  `single_point_runs_without_internal_gap`；
- 至少有一个内部间距：输出 Kahan/`long double` 平均毫米值，状态
  `same_color_adjacent_gaps`。

主验收语料保证每个主要颜色单元都有长游程；边缘语料专门覆盖空单元、单针批次和密集
单色点游程。

## 5. 送机结论与退回范围

一个单元被判定为不通，当且仅当：

```text
out_of_bounds_count > 0
```

整批结论：

- 所有合法单元均无越界：`SENDABLE` / `can_send_to_machine`，`reason_codes=[]`，
  `return_scope=[]`；
- 任一单元存在越界：`RETURN_REQUIRED` / `return_for_reexport`，原因码固定为
  `OUT_OF_BOUNDS`，`return_scope` 按工位、颜色编号排序，只包含被判定不通的
  `(station, color)`。

每个退回单元都直接携带 `stitch_count`、`out_of_bounds_count`、
`color_segment_count`、`distance_gap_count` 和平均针距，机绣组可只重导对应
工位×颜色区段。零针迹单元是合法配置中的未使用单元，作为信息保留但不构成越界退回。

## 6. 输出

- JSON 报告：`embroidery-review-report/v1`，包含配置、总量、裁定、全部单元和计时/
  RSS；
- CSV 单元台账：每行一个合法工位×颜色单元，列包括四项核心指标、间距数、平均针距、
  状态和 `blocked`；
- Python oracle 参考：`embroidery-reference/v1`，字段与 C++ 报告逐项对应。

CLI 不把墙钟时间写入会影响语义比较的单元字段；报告中的 `timing` 仅用于资源验收。

## 7. 资源与扩展

内核只保存紧凑的 32 字节 `Stitch` 数组和极小的单元聚合数组，不保存逐记录统计历史。
排序为 `O(N log N)`，扫描为 `O(N)`；不做全量二次扫描，也不通过跳过边界或降低精度
换性能。当前固定语料实测见 `README.md` 与
`artifacts/acceptance/acceptance-report.json`。

# 报文协议与业务口径

## 1. 文档边界

输入是无统一分帧头的连续字节流。以下任一形态开始一份文档：

- `<?xml ...?>` 声明；
- 顶层根元素的 `<`；
- 可选的 UTF-8 BOM（计入文档相对偏移）。

根元素闭合即结束当前文档。下一份文档可紧接在任意空白后，也可直接紧接。若当前文档尚未闭合又出现新的 `<?xml ...?>` 声明，内核把前一份文档未闭合的业务片段按 `structure_unclosed` 交出，然后从新声明重新同步；此前已经完整接纳的作业段不撤销。

## 2. 节点与别名

节点名和属性名大小写不敏感；`-`、`_`、`.`、空格和命名空间前缀会被归一化。

| 业务对象 | 规范名 | 常见别名 |
| --- | --- | --- |
| 作业段 | `work-section` | `work-section-node`、`worksegment`、`section`、`job-section`、`segment`、`record type="section"`、`作业段`、`施工段` |
| 车站 | `station` | `station-node`、`车站`、`变电所`、`站` |
| 车站区间 | `interval` | `station-interval`、`section-interval`、`power-arm`、`arm`、`车站区间`、`供电臂` |
| 撤销 | `cancel` | `revoke`、`revocation`、`remove`、`delete`、`撤销`、`record type="cancel"` |
| 更正 | `correction` | `correct`、`amend`、`revision`、`update`、`更正`、`record type="correction"` |

`<record type="...">`、`<event action="...">` 和 `<item kind="...">` 可用 `type`、`kind`、`action` 或 `event` 属性指定业务对象。

## 3. 字段

字段可写成属性，也可写成作业段内的子元素。

| 字段 | 属性/子元素别名 |
| --- | --- |
| 标识 | `id`、`uid`、`work-id`、`work-section-id`、`section-id`、`job-id`、`segment-id`、`code`、`作业段标识` |
| 车站名 | `station`、`station-name`、`车站`、`站名`、`所辖车站` |
| 区间 | `interval`、`interval-id`、`station-interval-id`、`section-interval`、`power-arm`、`区间`、`供电臂` |
| 开始 | `start`、`start-time`、`begin`、`begin-at`、`开始`、`起始时间` |
| 结束 | `end`、`end-time`、`finish`、`end-at`、`结束`、`终止时间` |
| 状态 | `status`、`state`、`phase`、`状态` |
| 预算占用 | `budget`、`budget-value`、`cost`、`load`、`occupancy`、`预算`、`占用` |

示例：

```xml
<work-section id="S-2" budget="6">
  <station>西站</station>
  <interval>I-7</interval>
  <start>2026-12-11T03:00:00+08:00</start>
  <end>2026-12-11T04:00:00+08:00</end>
  <status>planned</status>
</work-section>
```

车站和区间的继承规则：

- 段自身字段优先；
- 否则继承最近的祖先 `<station>`、`<interval>`；
- 段内嵌套 `<station>` / `<interval>` 在段闭合前补齐缺失字段；
- 子作业段可继续继承段内嵌套上下文。

## 4. 长度校验

长度可写成属性或作业段直接子元素。规范语义：

- `length`、`len`、`bytes`、`byte-length`、`content-length`、`payload-length`、`size`、`区段长度`、`长度`：片段载荷字节数；
- `total-length`、`full-length`、`frame-length`：含起止标记的完整片段字节数。

为兼容老站，任一长度字段只要精确等于载荷或完整片段字节之一即视为一致；否则该片段输出 `length_mismatch`。注释、CDATA 和嵌套标记都计入原始字节。单个长度异常不会使父文档内其它兄弟片段失效。

长度字段值不是十进制无符号整数时同样按 `length_mismatch` 拒绝。

## 5. 字符集

声明可能是 `GB18030`、`GBK` 或 `UTF-8`，但实现不以声明替代实际字节：

1. 对每个完整属性值或文本值，先做严格 UTF-8 校验；
2. 若有非 ASCII 且 UTF-8 合法，直接使用 UTF-8；
3. 否则做严格 GB18030 校验并转换；
4. 两者都不能无替换解码时，只拒绝所属片段。

因此同一文档内不同站名可分别为 GB18030 和 UTF-8。`declared GB18030 / actual UTF-8` 的值会被正常接纳。站名、标识等写入有效集合前均不含 U+FFFD。

XML 实体 `&amp;`、`&lt;`、`&gt;`、`&quot;`、`&apos;` 和数字字符引用可出现在值中。

## 6. 撤销与更正

- 撤销成功后在状态表中留下终止墓碑，并立即从有效集合移除、扣减区间预算。
- 撤销之后的更正、普通段上报均只写审计，不进入有效集合。
- 撤销之前的更正会合并到有效段，最后再被撤销。
- 撤销目标从未出现时输出 `cancel_target_missing`，不创建墓碑；之后正常上报同标识仍可生效。
- 更正目标不存在也使用 `cancel_target_missing` 类别的“目标不存在”语义。
- 段自身 `status` 为 `canceled`、`cancelled`、`revoked`、`deleted`、`撤销`、`已撤销`、`取消`、`作废` 时按撤销处理。

## 7. 拒绝定位

每个拒绝记录包含：

```json
{
  "category": "length_mismatch",
  "category_zh": "长度字段与实际字节不符",
  "document": 1,
  "document_id": "doc-1",
  "offset": 128,
  "relative_offset": 128,
  "fault_offset": 151,
  "tag": "work-section",
  "detail": "declared length does not match the fragment bytes"
}
```

- `offset` / `relative_offset`：文档起点到被拒业务片段起点的字节距离；
- `fault_offset`：更精确的故障属性值或坏字节位置；
- 文档相对偏移在每份新文档开始时归零，BOM 属于文档。

## 8. 快照

在线输出和 `final-snapshot.json` 的业务字段一致：

```json
{
  "documents": 1,
  "active_sections": [
    {
      "id": "S-1",
      "station": "东站",
      "interval": "I-1",
      "start": "01:00",
      "end": "02:00",
      "status": "planned",
      "budget": 12,
      "document": 1,
      "basis": "section_reported"
    }
  ],
  "interval_budgets": [
    {
      "station": "东站",
      "interval": "I-1",
      "occupied": 12,
      "sections": 1
    }
  ],
  "rejects": [],
  "stats": {
    "input_bytes": 512,
    "documents": 1,
    "events": 1,
    "accepted_sections": 1,
    "corrected_sections": 0,
    "canceled_sections": 0,
    "rejected_fragments": 0,
    "recovered_charset_values": 0
  }
}
```

`active_sections` 按作业段首次进入集合的顺序输出，`interval_budgets` 按车站/区间稳定键排序。同一字节流无论怎样分块都产生相同的业务内容与顺序。

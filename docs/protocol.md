# Control Network Markup Stream Protocol

## 1. Stream framing

输入是一个 UTF-8 字节流，由多份自包含 XML 文档首尾拼接而成。每份文档以行首
XML 声明开始：

```xml
<?xml version="1.0" encoding="UTF-8"?>
```

文档之间允许一个换行或空白字节。解析器在“行首 `<?xml` 且后随空白或 `?`”处切分
下一文档；因此前一份畸形文档未闭合的标签、引号或注释不能吞掉后一份文档。

文档区间为 `[declaration_start, last_non_whitespace_before_next_declaration + 1)`。
所有明细区间均为流内绝对左闭右开字节区间。

## 2. Namespaces

控制网 URI：

```text
urn:gsb:control:network
```

站名/元数据 URI：

```text
urn:gsb:control:station
urn:gsb:control:station:aux
```

测试语料另含旧网 URI，用于验证“同一本地名、不同 URI”不会被误归并：

```text
urn:gsb:control:network:legacy
```

身份键为 `{uri}local-name`。前缀不进入身份键，所以下面两个标记身份相同：

```xml
<cn:edge xmlns:cn="urn:gsb:control:network" .../>
<n:edge  xmlns:n="urn:gsb:control:network" .../>
```

同一前缀在不同文档或不同元素作用域中可绑定不同 URI，此时身份不同。默认命名空间
声明、继承和 `xmlns=""` 取消均按 XML Namespaces 作用域处理。

## 3. Control points

控制点元素位于控制网 URI，支持以下本地名（改名元素）：

```text
controlPoint  point  控制点
```

点号取以下属性中的第一个：

```text
code  pointCode  id  点号  编号
```

示例：

```xml
<cn:控制点 code="CP-00001-0001"
          点号="CP-00001-0001"
          x="100001" y="200002" 类型="导线点" 有效="1"/>
```

## 4. Measurement edges

连边元素同样位于控制网 URI，支持：

```text
edge  measurementEdge  连边  测量连边
```

端点与观测属性：

```text
from/start/source/起点/始点
to/end/target/终点/止点
observation/value/观测值/观测
weight/权/权重
```

示例：

```xml
<cn:连边 from="CP-00001-0001" to="CP-00001-0007"
         observation="381244" weight="5"/>
```

只有控制网 URI 下的这些元素进入控制点/连边投影。其他命名空间中的同名 `edge`
仍产生独立标记身份，但不会被记成控制连边。

## 5. Marker record

每个开始元素产生一条标记账：

```json
{
  "document": 7,
  "ordinal": 23,
  "depth": 2,
  "path": "/{urn:gsb:control:network}controlNetwork[1]/{urn:gsb:control:network}edge[4]",
  "qname": "cn:edge",
  "prefix": "cn",
  "local_name": "edge",
  "namespace_uri": "urn:gsb:control:network",
  "canonical_name": "{urn:gsb:control:network}edge",
  "open_range": [1421, 1542],
  "close_range": null,
  "whole_range": [1421, 1542],
  "self_closing": true,
  "namespace_declarations": [],
  "attributes": [
    {
      "qname": "from",
      "local_name": "from",
      "namespace_uri": "",
      "value": "CP-00001-0001",
      "raw_range": [1448, 1464]
    }
  ]
}
```

空元素没有独立结束标记，`close_range` 为 `null`，`whole_range` 等于开始标记区间。

## 6. Document acceptance

每份文档独立判定。合法文档的状态为 `accepted`。Expat 语法错误、未定义实体、非法
标记、截断根等只拒绝当前文档：

```json
{
  "document": 97,
  "range": [1162745, 1163037],
  "status": "rejected",
  "rejection_reason": "end_tag_mismatch",
  "error_byte": 1163023,
  "error_range": [1163023, 1163024],
  "missing_range": [1163023, 1163037],
  "next_accepted_document": 98,
  "open_fragments": []
}
```

`range` 不包含下一文档的任何字节。`error_byte` 被钳制在本文档区间内，保证拒绝记录
可直接定位。错误前已完成的标记作为 `partial_markers`/`partial_points`/
`partial_edges` 留在拒绝证据中，但不进入采信账。

## 7. Pending fragments

每个切块边界维护活跃片段集合：

```text
tag_name  attr_name  attr_value  entity_ref  utf8_char
comment   cdata      pi          doctype
```

片段 ID：

```text
P-<kind>-<absolute_start>
```

活跃片段跨多个边界保持同一 ID；离开活跃集合时只收束一次。流尾仍未收束的片段记录
`unresolved_at_eof`，其 `range` 为源字节流中的 `[start,end)`。

历史明细默认最多保留 200,000 条，防止逐字节长流把内存推高；打开数、收束数、重复
定稿数和丢失数始终全量精确。`--pending-trace` 输出逐边界快照，`--pending-trace-limit`
可调整快照上限。

## 8. Lookup

`lookup.tsv` 列为：

```text
document  accepted  code  canonical_name  begin  end  path
continued_by_document  rejection_reason
```

拒绝文档中已解析出的点号会标明 `accepted=0`、拒绝原因和后继采信文档序号。索引
只保留可回查字段，不留存完整标记文本，单批基准/三倍档留存分别约 24/72 MiB。

## 9. Entity references

属性值、文本和 CDATA 按 XML 规则处理。预定义实体与字符引用在 Expat 中解码，原始
字节区间仍指向源流。XML 1.0 不允许实体引用出现在 QName 词法位置；此类输入按畸形
文档隔离，不会被静默改写成相邻元素名。

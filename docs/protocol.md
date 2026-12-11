# NightArchive 定宽归档协议与验收口径

本文档是 C++ 内核、独立 Python oracle、语料生成器和验收器的共同事实源。

## 1. 格式说明文件

格式说明是 UTF-8 行文本。首个非注释行必须是
`nightwatch-fixed-width-spec/v1`，随后为 `key=value`：

```text
nightwatch-fixed-width-spec/v1
spec_id=NW-FW-2026.12
platform_version=NightWatch 7.4.2
line_width=72
allow_crlf=true
allow_blank=false
field=view_id|1|8|uint|preserve|right
field=observed_at|9|18|uint|preserve|right
field=target_brightness|27|18|decimal|preserve|right
field=sky_background|45|18|decimal|preserve|right
field=detection_count|63|10|uint|preserve|right
grade=very_bright|-10
grade=bright|-5
grade=normal|0
grade=faint|5
grade=very_faint|+inf
```

字段语法为 `name|start|width|type|format|align`，列号从 1 开始。`type`
支持 `uint`、`int`、`decimal`、`text`；`format` 支持 `preserve`、`plain`、
`scientific`、`auto`；`align` 支持 `left`、`right`。字段可连续，也可保留
列间空格；不允许重叠或越过 `line_width`。

五个业务字段名固定为 `view_id`、`observed_at`、`target_brightness`、
`sky_background`、`detection_count`。其中视场编号、时刻、探测计数为 `uint`，
亮度和背景为 `decimal`。

## 2. 十进制语法与回写

接受的十进制文本：

```text
[+-]? ( digits [ "." digits? ] | "." digits ) [ ("e"|"E") [+-]? digits ]?
```

至少有一个尾数数字；指数绝对值上限为 `100000000`。不接受空白、`NaN`、
`Inf`、十六进制或小数点外的标点。

回写模式：

- `preserve`：默认。原样保留去空白后的源拼写，包括 `-0` 的符号、指数记号、
  小数位数与系数末位。
- `plain`：保留系数数字与符号，用定点写法输出。例如
  `001.2300e+02 -> 123.00`。
- `scientific`：保留系数数字与符号，用规范指数写法输出。例如
  `001.2300e+02 -> 1.2300e+2`。
- `auto`：在同样保留系数数字的前提下，取 `plain`/`scientific` 中较短者；
  平局取 `plain`。

若规范写法的长度超过字段宽度，回退到仍能容纳的合法源拼写；绝不截断、四舍五入
末位或越界写入。若连源拼写也不满足字段宽度，整行报错，不安装输出归档。负零在
所有模式下保留符号；零的规范写法为 `-0` / `0`（科学计数为
`-0e+0` / `0e+0`）。

逐字段往返口径定义为：

```text
原始列字节 -> 去外层空格 -> 独立语法解析 -> 该字段声明的回写格式
           -> 宽度校验 -> 对齐补位
```

oracle 在 Python 中独立实现同一规则，不引用 C++ 对象或输出。

## 3. 行与列

- 输入按 `\n` 分行；`allow_crlf=true` 时去掉行尾单个 `\r`。
- 每行（去 CR 后）字节数必须恰好等于 `line_width`。
- 每个字段严格取 `[start-1, start-1+width)`；字段间空隙只允许空格。
- 回写行同样为 `line_width` 字节，字段右/左对齐后总宽不变。
- 阅读器语法使用同一字段表和十进制语法；验收逐行重新解析回写归档。

## 4. 重算摘要

归档数值不经过二进制浮点往返。逐行从字段中取出：

- `view_id`：视场分组键；
- `observed_at`：时刻最小/最大值；
- `detection_count`：探测计数和、非零行数；
- `target_brightness`：按格式说明的 `grade` 上界分级。

分级使用精确十进制比较，负零与显式指数均按数值语义参与比较。摘要按
`view_id` 升序输出，包含全批与逐视场：

```text
records, detected_rows, detection_sum,
min_observed_at, max_observed_at, brightness_grade_counts
```

## 5. 版本标注

成功处理结束、输出归档关闭后，摘要原子写入：

```json
{
  "schema": "nightwatch-process-summary/v1",
  "versions": {
    "platform_version": "NightWatch 7.4.2",
    "format_spec_id": "NW-FW-2026.12",
    "format_spec_sha256": "...",
    "layout_sha256": "...",
    "input_sha256": "...",
    "output_sha256": "...",
    "reader_compatibility": "nightwatch-fixed-width-reader/v1"
  }
}
```

- `input_sha256` 覆盖本轮实际读取的原始字节；
- `output_sha256` 覆盖本轮实际安装的回写归档；
- `format_spec_sha256` 与 `platform_version` 来自本轮实际加载的格式说明；
- 失败或中途退出时摘要临时文件被删除，不产生“已处理”标注。

## 6. 差异清单

`nightarchive reconcile` 按行号和字段表顺序比较期望/实际归档。每个差异作为
一条 JSONL 记录流式写出：

```json
{"schema":"nightwatch-field-diff/v1","line":42,
 "field":"target_brightness","field_index":2,
 "column_start":27,"column_end":44,
 "expected":" -1.234567890e+300",
 "actual":"  1.234567890e+300"}
```

- `expected`/`actual` 是完整定宽单元文本；
- 行宽不符写 `__line_width__`，单边缺行写 `__record__`；
- 记录完整写出，不设条目丢弃上限；
- 常驻内存仅保存各字段计数，因此异常字段增多时内存有界；
- 同一输入与顺序下，改变读取/对账分块不会改变差异清单字节。

## 7. 分块确定性

读取器把任意 `--chunk-size` 的字节流重新拼成行，语义只依赖行边界。排序键、
分级规则、字段格式和输出顺序均与分块无关。验收对 `7/4093/1048576` 字节三种
切分比较回写归档 SHA-256 与原始字节，对差异清单比较原始 JSONL 字节。

## 8. 内存与聚合

- 输入行缓冲上限 4 MiB，超限显式报错；
- 输入/输出各使用固定缓冲；
- 逐视场聚合在 32,768 个键时排序落盘为 run，最后 k 路归并输出升序摘要；
- 分片位于输出归档同目录，处理结束自动删除；
- 峰值 RSS 读取 `/proc/self/status` 的 `VmHWM`。

验收使用 40,000 个唯一视场的 4 万/16 万行批次，要求两档峰值均不超过
192 MiB，且四倍行数峰值不超过原档 1.3 倍。

## 9. 性能口径

`nightarchive_bench` 在同一进程、同一输入顺序下运行：

- 快速路径：生产内核，保留格式时直通校验；
- 参考路径：每字段独立 `stringstream` 解析、数值往返、字段串流回写，并按旧
  流程重复六轮；
- 两路径均生成同样归档文本，摘要不一致时基准返回非零。

统计项：

- `throughput_ratio = reference_seconds / fast_seconds`，使用整批墙钟；
- `fast_p95_ns` / `reference_p95_ns`：预热后逐行墙钟 p95；
- `fast_batch_p95_ns` / `fast_batch_max_ns`：每 1024 行一次批次调用的 p95/最长
  墙钟，对应用户侧“单次调用”尾耗时；
- CPU 时间 p95/max 另行记录，用于区分共享宿主调度尖峰；
- 验收要求吞吐 `>= 12`、逐行 p95 比值 `>= 5`、批次 p95 与 max 比值均 `>= 5`；
  极端批次快速路径 p95 相对常规不超过 `1.5` 倍。

## 10. 错误与原子性

- 格式说明缺失、重叠、越界、重复字段、未知键或非法分级边界：退出 `2`；
- 任意行宽/字段/十进制错误：整批退出 `2`，不安装输出归档与摘要；
- 对账存在字段差异：退出 `3`，但仍完整写出差异 JSONL 与摘要；
- 对账完全一致：退出 `0`，差异文件为空。

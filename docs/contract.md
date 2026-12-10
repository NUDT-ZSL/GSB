# GSB 流式航道几何接入契约

## 输入

输入为任意块边界的 UTF-8 字节流。流中可以首尾直接拼接多份 XML 文档；每份文档
通常带一条 XML 声明，但接入器不依赖声明来保持块边界一致。解析器按绝对文件字节
位置给出区间，区间均为左闭右开 `[begin,end)`。

文档允许：

- 普通元素、自闭合元素、空元素；
- 单引号或双引号属性；
- 属性值中的字面 `<`、`>` 和 XML 实体；
- 文本、CDATA、注释和处理指令；
- 根元素与子元素同名；
- 同一文档内重复的 `id` 属性。

文本实体支持五个预定义实体和十进制/十六进制字符引用。UTF-8 代理区数值引用会
被拒绝；合法的补充平面字符按 UTF-8 原样定稿。组合字符不做归一化。

## 文本归属

- `element_text`：元素开始标签之后、首个元素子节点之前的字符数据。
- `tail_text`：某元素结束标签之后、下一元素节点或父元素结束之前的字符数据。
- `cdata`：CDATA 中的字符数据；同时用 `cdata=true` 标记。
- `comment`：注释账目；不并入任何字符文本。

自闭合或显式空元素的 `text` 恒为空。其后的文字进入该元素的 `tail_text`，
不会并入 `element_text`。注释前后的文字仍分别归属原来的元素文本或尾随文本。

## 元素记录

`Element` 至少包含：

- `doc_index`、`ordinal`；
- `path`（根为 `/name`，子节点为 `/root/name[n]`）；
- `name`、`id`、`duplicate_id`、`id_occurrence`；
- `empty`、`self_closing`；
- `range`、`start_tag_range`、`end_tag_range`、`text_range`、`tail_range`；
- `text`、`tail`、`attributes`、`text_segments`、`tail_segments`。

重复 `id` 不合并节点：每个节点仍按自己的位置路径给出记录，并同时标记
`duplicate_id=true` 和从 1 开始的 `id_occurrence`。

## 拒绝账目

固定原因类别：

- `attribute_quote_unclosed`
- `illegal_element_name`
- `illegal_text_character`
- `element_unclosed`

每条 `Reject` 写明 `doc_index`、元素尝试路径、原因、`stopped` 字节区间和
可选说明。被拒元素不产生完整元素记录，但同一文档内其后可独立定稿的兄弟元素
仍会输出。文档根非法或根未闭合时，整份文档状态为 `rejected`；仅局部元素非法
时为 `partial`；无拒绝时为 `complete`。

## 文档账目与续接

`DocumentAudit` 写明文档序号、起止字节、状态、元素数、拒绝数、拒绝原因集合，
并在流完成后补全：

- `resume_doc_index`：后续第一个含可定稿元素的文档序号；若无则为 0；
- `resume_path`：该文档首个可定稿元素的路径；若无则为空。

挂起事件通过 `StreamParser::pending()` 快照读取，至少包含文档序号、当前路径、
词法阶段和起始字节。流结束时仍未收束的元素以 `element_unclosed` 记入拒绝账目，
不会作为完整元素输出。

## CLI 输出

`gsb parse` 默认向 stdout 输出 JSON Lines：

- `element`：完整元素及文本分段；
- `text`：与元素记录同源的逐段文本账目；
- `reject`：拒绝账目。

文档审计通过 `--audit FILE` 写出 JSON。`gsb bench --discard` 不生成元素 JSON，
用于吞吐和块尾时延测量。

# 四类边界输入裁决记录

固定种子：`20261209`；总判定：通过

| 用例 | 字节数 | 整块裁决 | 逐字节裁决 | 裁决一致 | 事件一致 | 重复运行一致 |
|---|---:|---|---|---|---|---|
| 文档间隔仅空白 | 1957 | `closed` | `closed` | True | True | True |
| 文档中间截断 | 805 | `truncated_doc` | `truncated_doc` | True | True | True |
| 单个文档 | 650 | `single_doc` | `single_doc` | True | True | True |
| 零文档/仅空白 | 7 | `empty_stream` | `empty_stream` | True | True | True |

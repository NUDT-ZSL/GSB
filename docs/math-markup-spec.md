# 数学题库导入标记与裁定口径 v1

本工程不依赖外部题库或线上服务。`scripts/generate-corpus.ts` 生成确定性的 60/240 条语料；运行时页面只加载 `public/data/entries-060.json` 与 `public/data/entries-240.json`，独立 Oracle 保存在 `data/oracle/`。

## 条目结构

每条条目包含：

- `id`：批次内稳定条目 ID，如 `MB-0001`。
- `questionNumber` / `questionUrl`：站内题目编号及其规范去向，默认 `/questions/<题号>`。
- `analysisUrl`：解析去向，默认 `/questions/<题号>/analysis`。
- `sourceUrl`：题库来源 HTTP(S) 地址；渲染锚点保留该去向，但页面渲染期不请求该主机。
- `blocks[]`：公式卡片、题干、解析或段落文本块。
- `attributes?`：协作方额外属性；除少量生成元数据白名单外，任何自定义属性都会触发属性名退回。

## 合法受控标记

| 形态 | 写法 | 渲染结构 |
| --- | --- | --- |
| 加粗 | `**重点**` | `<strong>重点</strong>` |
| 行内公式 | `$x^2+\\frac{1}{2}$` | `<span class="math">` 内的语义树 |
| 上标 | `x^{2}` 或 `x^2` | `<sup>` |
| 下标 | `y_{1}` 或 `y_1` | `<sub>` |
| 分式 | `\\frac{分子}{分母}` | `.fraction > .fraction-numerator + .fraction-denominator`，支持嵌套 |
| 根号 | `\\sqrt{2}` | `.radical` 语义结构 |
| 常用符号 | `\\pi \\alpha \\leq \\neq \\times \\sum` 等 | Unicode 可见字符 |
| 站内题号 | `[[q:Q-1001]]` | `/questions/Q-1001` 链接 |
| 站内解析 | `[[a:Q-1001]]` | `/questions/Q-1001/analysis` 链接 |
| 普通链接 | `[解析](/questions/Q-1001/analysis)` | 白名单协议与角色链接 |
| 本地图片 | `![图](/images/fraction-card.svg)` | 同源 `/images/` 或安全 `data:image/...` |
| 空公式段 | `$ $` | 空数学节点，可见公式文字为空 |
| 单字符 | `e` 或 `$x$` | 普通文本或单字符数学节点 |

所有内容都通过 `document.createTextNode` 和白名单元素构建，不使用 `innerHTML`、`dangerouslySetInnerHTML`、内联事件或 `eval`。

## 退回类别与位置

每条退回至少包含一个 `AuditIssue`：

1. `ATTRIBUTE_NAME`（属性名解释）
   - 混写大小写，如 `Data_Source`、`DaTa-Source`。
   - 带前缀或命名空间，如 `x-data-level`、`qk.dataSource`、`x-on:click`。
   - 零散分隔符，如 `data.source`、`data:source`、`data--source`、`data - source`。
   - 不可见/易混字符、HTML/XML 标签、`{: ...}` 属性指令、事件属性。
   - 位置包含 `field`、JSON `path`、字符偏移、行号、列号和命中 token。

2. `REFERENCE_DESTINATION`（引用去向）
   - 题号、解析、来源链接与结构化规范字段不一致。
   - `[[q:...]]` / `[[a:...]]` 编号和条目题号不一致。
   - `javascript:`、`vbscript:`、`data:text/html` 等不安全协议。
   - 远程主机图片、协议相对图片、路径穿越图片或非 `/images/` 图片。
   - 位置定位到链接目标或结构化 URL 字段。

3. `CONTENT_DEGRADATION`（可见内容退化）
   - 未闭合的 `**`、`$`、`[...](...)`、图片括号。
   - 花括号失衡、分式缺分子/分母、上下标缺操作数。
   - 不支持的数学命令。
   - 空加粗或无可呈现内容。
   - 位置定位到解析器错误区间或退化标记区间。

## 裁定确定性

裁定内核是纯函数：不读取时间、随机数或网络。批量处理只按输入顺序映射；同一 ID 在任意提交次序下的 `verdict`、类别、偏移和路径一致。页面和 CLI 均输出完整台账，`accepted + rejected === total`，每条 rejected 都有可提供方执行的 `providerHint`。

## 验收口径

- `npm test`：11 个 Node 测试，覆盖解析树、边界、对抗形态、60/240 Oracle、误退回比例和乱序一致性。
- `npm run bench`：240 条连续裁定，输出 p95/max 与 Node RSS。
- `npm run acceptance`：构建、单测、基准后启动本地静态服务和真实 Chromium，执行桌面 1280×800、平板 820×1180、常规与 64 KiB/s 限速矩阵，并写入 `artifacts/acceptance-report.json` 和截图。
- 浏览器验收逐条比较 DOM 回读树与 `data/oracle` 期望树、头部三类链接去向、网络请求主机、脚本元素、事件属性、CSP/页面错误和渲染进程 RSS。

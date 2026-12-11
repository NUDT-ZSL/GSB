# 物种简介片段净化与三处承载归属台

面向科普图鉴站点的本地静态工作台。每条物种简介片段先经过容错解析、多层实体解码、
白名单重建与安全裁定，再分别生成三个承载位置：

- 编辑端预览 `editor`
- 发布页条目正文 `entry`
- 识别键说明嵌入容器 `embed`

每条片段给出结构化净化树、可见文字、图片替代文本、链接目标、承载适用性，以及
`可发布 / 需改写 / 退回重写` 三档结论。被退回或需改写的片段都带命中类别、片段内
行号、列号、字符偏移与修正建议。

## 快速运行

```bash
npm install
npm run generate      # 生成 1000 / 3000 条语料与独立 Oracle
npm run typecheck
npm test              # 内核、语料、三处承载、乱序与深度收紧测试
npm run build         # 生成语料 + tsc + Vite 生产构建，关闭 source map
npm run bench         # Node 内核 p95 / max / RSS
npm run audit         # 全量 Oracle 比对、乱序、深度收紧、问题定位审计
npm run audit:dist    # 公开产物内部模块名/源路径/资料目录线索审计
npm run serve         # http://127.0.0.1:4197/
npm run acceptance    # build + test + bench + audit + dist audit + 真实 Chromium 矩阵
```

`npm run acceptance` 会启动本地静态服务，使用本机缓存的 Playwright Chromium，
覆盖桌面/平板、常规/受限网络、基准/三倍规模，并把结果写入：

- `artifacts/acceptance-report.json`
- `artifacts/acceptance-report.md`
- `artifacts/audit-report.json`
- `artifacts/core-bench.json`
- `artifacts/dist-audit.json`
- `artifacts/fragment-ledger-base.json`
- `artifacts/fragment-ledger-triple.json`
- `artifacts/adjudication-base.json`
- `artifacts/adjudication-triple.json`
- `artifacts/screenshots/*.png`

## 语料与判定口径

`scripts/corpus-content.ts` 是确定性语料工厂，基准档 1000 条，三倍档 3000 条。
语料覆盖单层行内标记、多层嵌套、双层/三层实体编码、空片段、纯文本、站内链接、
图片替代文本、内嵌 SVG 图标、合法样式、截断片段，以及四类对抗形态：

| 类别 | 示例 | 结论 |
| --- | --- | --- |
| `link-protocol` | `javascript:`、`vbscript:`、`data:text/html`、站外链接、协议相对图片 | 危险协议退回；站外/不支持协议需改写 |
| `attribute-boundary` | 事件属性、未闭合引号、无引号属性越界、重复属性、固定定位样式 | 按可利用程度退回或需改写 |
| `inline-vector` | SVG 内脚本、`foreignObject`、外部 `use/image`、错误命名空间、外部绘制资源 | 退回 |
| `text-attribution` | 孤立闭合标记、跨层错位闭合 | 需改写，可见文字保留在本片段 |

合法内嵌 SVG 图标本身不退回：编辑端与发布页可承载，识别键嵌入容器标为
“位置不适用”，可见文字与图片替代文本仍照常核对。深度上限收紧只会改变
“位置适用/不适用”，不会把可发布片段改判成不可发布。

判定规则：

- `release`：无问题命中，可直接发布；具体位置是否适用由承载策略决定。
- `rewrite`：片段当前可被安全净化，但源片段仍需志愿者修正链接、属性边界或闭合关系。
- `reject`：含活动内容、危险协议或不可恢复边界，片段只在审计区显示安全降级结果。

`release + rewrite + reject` 恒等于本批片段总数。基准档合法片段误退为 `0`，
对抗语料不可发布片段漏放为 `0`。

详细片段格式、问题代码、三处承载策略与调试接口见
[`docs/fragment-format.md`](docs/fragment-format.md)。

## 三处承载

| 位置 | 支持内容 | 默认深度 | 不适用处理 |
| --- | --- | ---: | --- |
| 编辑端预览 | 受控行内标记、站内链接、图片、内嵌 SVG、安全内联样式 | 64 | 超深片段展开为文字/图片叶节点，不整条退回 |
| 发布页正文 | 与编辑端共享净化树 | 8 | 超深片段标“位置不适用”，文字/替代文本/链接不变 |
| 识别键嵌入容器 | 文字、强调、站内链接、图片替代文本 | 5 | 去除 SVG 与内联样式并标“位置不适用”，不整条退回 |

每张卡片同时展示三个承载 pane。页面只渲染当前页 24 条以控制常驻内存；
`window.__SPECIES_DESK__` 提供全量逐片段读取与三处承载矩阵核对接口。

## 安全与产物边界

- 片段永远不通过 `innerHTML` 进入页面；净化树由 `createElement` /
  `createElementNS` 逐节点构建。
- 链接只允许站内绝对路径、相对路径、锚点或空目标；`javascript:`、
  `vbscript:`、`data:text/html`、`file:` 与站外主机被阻断。
- 图片只保留站内 `src` 或内嵌位图 `data:image/*`；站外图片被移除但替代文本保留。
- SVG 只允许静态形状与受控文本；脚本、外部 `use/image`、`foreignObject`、
  动画/事件属性与外部 `url()` 绘制资源被阻断。
- 所有片段容器互相独立，闭合标记不会跨片段借用；孤立/错位闭合标记会命中
  `text-attribution`，而不是让图片替代文本串到相邻片段。

对外公开产物只包含 `dist/` 下的 HTML、压缩 JS/CSS 与公开语料。
`data/oracle/`、源文件、脚本、测试、source map 和资料目录均不进入 `dist/`。
`npm run audit:dist` 对公开产物逐文件扫描 source map、`sourceMappingURL`、
模块名、源路径与 Oracle 路径线索。

## 最新验收结果

本机最近一次 `npm run acceptance` 为 `pass: true`。关键数字：

| 指标 | 基准 1000 条 | 三倍 3000 条 | 界限 |
| --- | ---: | ---: | ---: |
| 三处承载文字/替代文本/链接口径偏差 | 0 | 0 | 0 |
| 三处承载矩阵 DOM 偏差 | 0 | 0 | 0 |
| 站外请求 / 片段脚本 / 事件属性 | 0 / 0 / 0 | 0 / 0 / 0 | 0 |
| 合法误退 | 0 | 0 | ≤2 |
| 不可发布漏放 | 0 | 0 | 0 |
| 乱序翻转 / 深度收紧翻转 | 0 / 0 | 0 / 0 | 0 |
| 浏览器逐片段裁定 p95 | ≈0.1 ms | ≈0.1 ms | ≤120 ms（≤60 ms 组合亦可） |
| 页面渲染进程峰值 RSS | 约 207–215 MiB | 约 257–281 MiB | ≤384 MiB（≤512 MiB 组合亦可） |
| 公开产物内部映射线索 | 0 | 0 | 0 |

受限网络三倍档同样为 0 外联、0 口径偏差，多次本机验收 p95 均为 `0.1 ms`、
渲染进程峰值约 `257–281 MiB`。桌面 1280×800 与平板 820×1180 两档均通过。

## 工程结构

- `src/core/entities.ts`：有界多层实体解码，保留解码字符到原始偏移的映射。
- `src/core/tokenizer.ts`：保留位置的容错标签/属性扫描器，可处理截断与未闭合引号。
- `src/core/security.ts`：URL 协议分级、样式声明边界检查。
- `src/core/sanitize.ts`：白名单树重建、三处承载转换、深度展开、问题草稿。
- `src/core/adjudicate.ts`：三档裁定、承载结论与片段指纹。
- `src/core/dom.ts`：净化树 DOM 渲染、DOM 结构复核、站外/脚本证据收集。
- `src/app.ts`：三 pane 工作台、筛选分页、深度收紧、全量矩阵调试 API。
- `scripts/generate-corpus.ts`：运行时语料、独立 Oracle、生成自检与清单。
- `scripts/audit-cli.ts`：全量 Oracle 比对、乱序、深度收紧与定位审计。
- `scripts/acceptance.mjs`：真实 Chromium 的桌面/平板、常规/受限网络验收。

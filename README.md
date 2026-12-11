# 舞台灯光提示卡双态复核台

本工程从空工作区交付一套可在本地运行的双态裁定台：外部回填片段先以 `inert`
状态进入预览承载区，裁定后才进入提示卡片区。逐片段核对焦点顺序、指针命中与提示
交互范围，并把隐藏焦点、残留外部引用、内嵌矢量承载与多层实体编码定位到源码位置。

## 运行命令

```bash
npm install
npm run generate   # 生成 1000 / 3000 条语料与独立 Oracle
npm run typecheck
npm test           # 内核、语料、双态范围、重复回填、顺序无关测试
npm run build      # tsc + Vite 生产构建
npm run bench      # Node 内核 p95 / max / RSS
npm run serve      # http://127.0.0.1:4197/
npm run acceptance # build + test + bench + 真实 Chromium 双态验收
```

`npm run acceptance` 自动启动本地静态服务与 Playwright Chromium，输出
`artifacts/core-bench.json`、`artifacts/acceptance-report.json` 和两档截图。

## 语料与裁定

- `data/corpus/base.json` / `triple.json`：片段源语料。
- `public/data/base.json` / `triple.json`：页面运行时语料，不含 Oracle。
- `data/oracle/base.json` / `triple.json`：逐片段独立核定的双态生效范围。
- `data/manifest.json`：语料计数、哈希与文件位置。

基准档 1000 条，三倍档 3000 条，嵌套深度同步扩至三倍。覆盖空片段、纯文本、
仅 `tabindex` 元素、截断、深层嵌套与重复回填。基准档裁定为放行 800、改写 100、
退回 100；三倍档为放行 2400、改写 300、退回 300，四类问题各占四分之一，未裁定
条目与合法误退回均为 0。

片段标记、问题类别、取回接口与双态口径见 `docs/fragment-format.md`。

## 架构

- `src/core/tokenizer.ts`：保留源码位置的容错片段解析器，合法处理截断与深层嵌套。
- `src/core/security.ts`：检查隐藏焦点、站外引用/事件属性、矢量外来承载与多层实体。
- `src/core/sanitize.ts`：按标签/属性白名单重建 DOM，计算焦点、命中与提示 token。
- `src/core/adjudicate.ts`：给出 `release / rewrite / reject` 与两种承载状态的独立结论。
- `src/core/batch.ts`：批次统计、p95、签名和同编号重复回填的首次裁定复用。
- `src/app.ts`：虚拟化预览承载区、激活卡片区、真实 `inert`/指针抑制与调试 API。
- `scripts/acceptance.mjs`：逐条浏览器焦点探测、`elementFromPoint` 命中、hover/focus
  提示、真实 Tab/点击、网络/脚本观测、内存与耗时组合验收。

## 验收结果

最近一次本机验收 `pass: true`，29 项检查全部通过。关键结果：

| 指标 | 基准 1000 条 | 三倍 3000 条 | 界限 |
| --- | ---: | ---: | ---: |
| 激活态焦点/命中/提示偏差 | 0 | 0 | 0 |
| 预览态生效片段 | 0 | 0 | 0 |
| 站外请求 / 片段脚本执行 | 0 / 0 | 0 / 0 | 0 / 0 |
| 合法误退回 | 0 / 800 | 0 / 2400 | ≤2% / ≤3% |
| 浏览器逐片段裁定 p95 | 0.2 ms | 0.3 ms | 45 ms（≤180 MiB 时 60 ms）/ 90 ms |
| 页面进程峰值 RSS | 209.68 MiB | 242.75 MiB | 240 MiB / 360 MiB |

基准档峰值 RSS 位于 180–240 MiB 组合，因此采用更严格的 45 ms p95 上限并通过；
三倍档适用 90 ms 上限。两档的第 1 至第 3 项结论均未因资源组合放宽。

页面进程 RSS 取样窗口为页面 `ready` 标记之后到一次代表性片段激活完成；逐条全量
焦点/命中探测在内存取样结束后继续执行，避免把验收探针自身的 DOM 抖动计入业务内存。

# 墨匣漫画 · 分镜注记合稿台（comic-merge-adjudication-studio）

连载漫画工作室的外包分镜注记片段合并工作台：在统一合稿页内完成片段采信裁定、
气泡着重号 / 拟声标注 / 外框标注 / 跨页箭头锚点 / 参考图引用的安全呈现，
以及越界报告的类目归并与逐条退回指引；责编据此给出「可送印」或「需退回作画团队」结论。

本工程从零建立，语料由 `scripts/generate-corpus.ts` 按固定种子确定性生成
（等效于外包协调组统一提供的带核定数据语料），每条记录都带片段编号、
期望可见文字、参考图链接落点与对抗类别标注。

## 一键验收（推荐）

```bash
npm install          # 依赖已随本机缓存可离线安装；Playwright 使用本机 Chromium 1259
npm run acceptance   # 生成语料 + 类型检查 + 构建 + 真实 Chromium 全套契约/性能/网络/内存验收
```

`npm run acceptance` 退出码非 0 即有检查失败；成功后产出：

- `artifacts/acceptance-report.json`：33 项检查的完整机器可读报告（含每数据集计数、 mismatch、网络/脚本事件、性能、内存）
- `artifacts/acceptance-summary.md`：中文验收摘要与 PASS/FAIL 清单
- `artifacts/bench-report.json`：Node 侧逐片段 P50/P95/P99/Max 基准
- `artifacts/merged-base.png`、`artifacts/category-report.png`、`artifacts/restricted-base.png`：真实浏览器截图

平台脚本化复验也可直接运行 `node scripts/smoke.mjs`（先构建再执行同一验收器）。

其他常用命令：

```bash
npm run generate     # 重新生成 public/data/*.json 与 public/ref/*.svg 参考图
npm run typecheck    # tsc --noEmit（含 src/scripts/tests/playwright 配置）
npm test             # Vitest：1842 条语料的裁定/等价三形态/乱序/安全原语单测（9 项）
npm run build        # generate + tsc + vite build（产物 dist/，约 38 KiB JS+CSS）
npm run serve        # 本地静态服务 127.0.0.1:43210（带 CSP 等安全头与 /__health）
npm run e2e          # Playwright Test 4 个真实浏览器用例（自动构建并起服务）
npm run verify       # typecheck + unit tests + acceptance
```

验收器自身会在 `127.0.0.1:43219` 启动 `scripts/serve.mjs` 并在结束后清理；
E2E 使用 `43210`。Chromium 路径与库路径在 `src/core/browser-config.ts` 集中配置，
并自动生成收录本机 Noto CJK 字体目录的 fontconfig，保证中文截图可读。

## 语料与契约

| 数据集 | 条数 | 合法 / 对抗 | 单条最大字符 | 归并类目 | 用途 |
| --- | --- | --- | --- | --- | --- |
| `corpus-base-300` | 300 | 228 / 72 | 145 | 13 | 基准规模、首屏与逐项呈现核对 |
| `corpus-ext-600` | 600 | 498 / 102 | 144 | 13 | 600 扩展规模类目/覆盖 |
| `stress-300` | 300 | 270 / 30 | 3877 | 9 | 4000 字符长片段性能档 |
| `stress-600` | 600 | 540 / 60 | 3899 | 9 | 600 × 4000 字符扩展性能/内存 |
| `equiv-triples` | 42 | 42 / 0 | 222 | 0 | 14 组 × 三形态等价一致性 |

每条语料记录结构见 `src/core/types.ts` 的 `CorpusFragment`：
`raw` 为提交原文，`expect.visibleText` 为核定可见文字，`expect.refs` 为参考图落点
（全部指向合稿页同源 `/ref/ref-XXX.svg`，由静态服务实际托管），
对抗片段带 `attackClass` 与 `categoryKey` 作为独立 oracle。

四种法定越界类别（需求 8）与 13 个可判读归并类目（需求 2，≤20 上限内）：

- 属性注入 `attribute-injection`：`attr-quote-breakout`（引号突破）、`attr-event-handler`（on* 事件）、`attr-tag-embed`（标签嵌入）
- 链接协议变体 `protocol-variant`：`proto-js-scheme`（javascript/vbscript/data）、`proto-obfuscated-scheme`（大小写/空白混淆）、`proto-unauthorized-host`（授权外主机）、`proto-nonauthorized-local`（本机端口/链路本地）
- 转义后插入 `escaped-insertion`：`escape-entity`（HTML 实体）、`escape-unicode`（`\uXXXX`/`\xXX`）、`escape-percent`（%XX）
- 嵌套引用 `nested-reference`：`nested-marker-in-field`（字段内嵌标记）、`nested-url-in-param`（参数内嵌链接）、`nested-deep-reference`（多层嵌套）

同一期内同一 `categoryKey` 归并为一行，行内列出全部具体片段编号、类别说明、证据片段与
「只改该帧重提」的修改指引；类目 chip 可在页面点击定位卡片。

## 安全设计（根因防护，而非事后过滤）

1. **白名单方言解析**（`src/core/dialect.ts`）：只承认 `⟦dot⟧…⟦/dot⟧`、`⟦sfx⟧…`、
   可嵌套的 `⟦frame⟧…`、`⟦arrow|page=Pxx⟧`、`⟦ref|id=…|src=…|alt=…⟧`。
   解析器是确定性状态机，不使用正则替换 HTML，也不接受任意标签。
2. **渲染只用安全 DOM API**（`src/core/render.ts`）：所有文字经 `createTextNode`/`textContent`
   落盘；属性经 `setAttribute` 且 URL 先过协议 + 授权主机校验。
   全仓 `src/` 与 `index.html` 无 `innerHTML/outerHTML/insertAdjacentHTML/document.write/eval/new Function`
   （验收器 `sourceSinkAudit` 每次扫描，命中即 FAIL）。
3. **统一解码层**：合法的实体/Unicode 转义形态先规范化再走同一解析器，
   因此单层、多层外框嵌套（帧归一化）、字符转义三形态的采信结论与可见文字严格一致；
   攻击用的编码载荷经深度还原后按编码向量归入 `escaped-insertion`。
4. **授权来源边界**：参考图只允许合稿页同源相对路径与白名单主机；
   `javascript:`/`data:`/混淆协议/外域/本机非授权地址全部挡下并归类。
5. **纵深防御**：静态服务对所有响应下发严格 CSP
   （`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; …`）
   及 `nosniff`、`Referrer-Policy`、`frame-ancestors 'none'` 等头。
6. **真实浏览器判定**（`scripts/acceptance.ts`）：Playwright 驱动本机 Chromium，
   记录全部请求并按授权源分类、注入脚本传感器（script 节点创建 / `on*` 属性 / script src /
   CSP 违规）、收集 pageerror/console error/dialog；受限档用 CDP
   `Network.emulateNetworkConditions`（RTT 150ms、2 Mbps）。

裁定函数 `adjudicateFragment(id, raw, authority)` 只接收原文与授权上下文，
不读取语料的期望/标签字段；oracle 仅由测试与验收器在外部比对。

## 业务要求映射

- 需求 1：每数据集浏览器实测 `unauthorized=[]`、脚本事件=0；合法条目可见文字与参考落点逐条比对零 mismatch；
  合法误挡率 0%（阈值 ≤5%），每个挡下条目均有四类之一的类目与依据。
- 需求 2：整批合并后归并类目 13/9/9/13/0（≤20），对抗片段覆盖率 100%（`uncoveredAttackIds=[]`），
  规则过严新增合法类目 0（≤2）。
- 需求 3：`equiv-triples` 14 组三形态结论与可见文字全等（Vitest + 浏览器双验）；
  固定种子乱序后逐片段结论、可见文字、类目成员签名不变。
- 需求 4/5：常规 ready ≈ 0.2s（≤2.2s），JS+CSS ≈ 37.5 KiB 文件 / 38.1 KiB 传输（≤900，且 ≤700 触发严格档）；
  300×4000 字符逐片段 P95 ≈ 0.07ms、Max ≪ 500ms；浏览器整批合并呈现 16–80ms（<500ms）；
  渲染进程峰值 RSS ≈ 266 MiB（≤640）。
- 需求 6：受限网络 ready ≈ 1.3s（≤4.5s），零外连/脚本/CSP/错误，76 张参考图全部 `naturalWidth>0`，
  着重号 dot 样式与箭头/图片完整呈现（未整体阻止或退回纯文字）。
- 需求 7：600 档契约与类目上限成立；脚本样式字节与 300 档相同（倍率 1.0 ≤1.6）；
  P95 倍率 ≈ 0.55（≤2.0）；峰值 RSS ≈ 353 MiB（<768），600/300 比 ≈ 1.33（≤1.5）。
- 需求 8：每张挡下卡片展示类别 chip、原因、定位证据、原文纯文本预览与单帧重提指引；
  采信 + 挡下 = 总数，无缺依据条目（`missingBasisIds=[]`、`countBalanced=true`）。

具体数值以最近一次 `artifacts/acceptance-report.json` 为准（每次 `npm run acceptance` 刷新）。

## 代码结构

```
index.html                  页面外壳（含内联 SVG favicon，无内联脚本/样式）
src/main.ts                 合稿台 UI、数据集切换、筛选、window.__STUDIO__ 自动化 API
src/styles.css              视觉与 mk-emphasis(mask dot)/mk-arrow/mk-ref/mk-frame 样式
src/core/types.ts           语料/裁定/报告类型
src/core/dialect.ts         标记方言、转义解码、严格解析器、文本/标记统计、类目定义
src/core/adjudicate.ts      四类越界检测与采信裁定（纯内容驱动）
src/core/merge.ts           批次合并、类目归并、结论、乱序工具
src/core/render.ts          安全 DOM 渲染（卡片/类目行/结论横幅）
src/core/browser-config.ts  Chromium 可执行路径、库路径、fontconfig 与启动环境
scripts/generate-corpus.ts  确定性语料 + 48 张 SVG 参考图生成
scripts/serve.mjs           静态服务（CSP/安全头、/__health、/__canary/smoke、路径防护）
scripts/acceptance.ts       33 项真实浏览器验收与报告/截图/内存/弱网
scripts/smoke.mjs           平台友好的 node 入口（构建 + 验收器）
tests/unit/adjudicate.test.ts   Vitest 契约/等价/乱序/安全单测
tests/e2e/studio.spec.ts       Playwright Test 4 用例
playwright.config.ts / vitest.config.ts / vite.config.ts / tsconfig.json
```

## 给复验脚本的提示

平台或人工复验最稳妥的单命令是 `npm run acceptance`（自带构建、起停服务与浏览器）。
若只做服务级冒烟：`npm run build && npm run serve` 后访问 `http://127.0.0.1:43210/`，
健康检查为 `GET /__health` → `{"ok":true,...}`；基准语料数据在 `/data/corpus-base-300.json`，
参考图在 `/ref/ref-001.svg` 起。验收报告固定落在 `artifacts/acceptance-report.json` 与
`artifacts/acceptance-summary.md`，任何检查失败时进程以非零码退出。

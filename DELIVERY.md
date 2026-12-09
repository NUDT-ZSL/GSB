# 社区设施报修派单台 · 剪贴板粘贴包采信与下发控制台（交付说明）

本工程针对题面 8 项业务要求，交付一个可构建、可复现验收的 TypeScript 全栈前端工程：
同一套采信核心同时运行在 Node（CLI/验收）与浏览器（页面真实裁定）中，页面在
**备注编辑区、说明属性承载位置、对外公告预览位置**三个真实 DOM 承载语境里解释同一裁定结果，
并给出逐包两档裁定、退回落点、业务留痕与两个出口的当班结论。

## 一键验收

```bash
npm install        # 安装 typescript / esbuild / playwright-core（Chromium 复用本机缓存）
npm run acceptance # 生成资料 → tsc + esbuild 构建 → 拷贝数据 → Playwright/Chromium 全量验收
npm test           # 核心规则单元测试（8 项，需先构建；pretest 会自动 tsc）
npm run serve      # 仅启动静态服务：http://127.0.0.1:8137/web/index.html
```

验收产物：

- `artifacts/acceptance-report.json` / `artifacts/acceptance-report.md`：40 条断言与全部指标；
- `artifacts/decision-report.json`、`artifacts/scale4-report.json`、`artifacts/clean-report.json`：三批资料的逐包裁定与口径比对；
- `artifacts/audit-trail.jsonl`、`artifacts/audit-trail-scale4.jsonl`、`artifacts/audit-trail-browser.jsonl`：业务留痕。

最近一次本机验收（`npm run acceptance`，同一构建产物、同一批资料）结果为 **41/41 通过**（退出码 0）：

| 指标 | 实测 | 界限 |
| --- | --- | --- |
| 基础批口径不一致包数 | 0 / 30 | 0 |
| 四倍批（120 包）口径不一致 | 0 / 120 | 0 |
| 合法包误退回率 | 0%（基础 24 合法、净批 24） | ≤3% |
| 未声明来源被采信/进入公告条目 | 0 | 0 |
| 备注可见字段逐字符保留 | 69/69 = 100%（基础批）；四倍批 276/276 = 100%（120 包真实 DOM） | ≥98% |
| 链接在备注/属性/公告三语境去向一致 | 66/66 项次 | 一致 |
| 常规桌面 TTI p95 | 56–89 ms（多次运行） | ≤1600 ms |
| 受限网络 + 平板 TTI p95 | ≈ 1.10 s（CDP 180ms 延迟/256KiB·s） | ≤2800 ms |
| 公告延迟呈现时桌面/受限平板 TTI p95 | ≈ 56 ms / ≈ 1.10 s，且采样时刻公告确未呈现 | ≤2100 / ≤3500 ms |
| 逐包裁定时延（浏览器） | p95 ≈ 0.1–0.2 ms，max < 15 ms | p95≤150、max≤600 ms |
| 四倍/原始 TTI 倍率 | 中位数 1.03–1.43、p95 ≤ 1.13 | ≤1.8 |
| 四倍规模页面渲染进程峰值 RSS（全新浏览器） | ≈ 266 MiB | ≤512 MiB |
| 附：Chromium 进程树 RSS 合计 | ≈ 1.07 GiB（多进程 RSS 含共享库重复计数，仅记录） | — |
| 重复采信翻转 | 0（Node 与浏览器各两轮） | 0 |

内存口径说明：题面“页面进程峰值常驻内存”按承载页面的 Chromium 渲染进程 RSS 采样判定
（验收脚本按 `--type=renderer` 分类并取峰值，启动前后 PID 差集锁定内存专用浏览器）；
Chromium 浏览器主进程/GPU/utility/zygote 与渲染进程的 RSS 因共享映射会重复计页，
整树 RSS 合计仅作透明记录，不作为页面内存闸门。

## 资料与口径清单（本地资料）

- `scripts/data-scenarios.mjs`：30 个剪贴板粘贴包场景的唯一内容源，覆盖题面全部边界：
  只带纯文本（PKG-001/002/014/017/020/022）、只带位图（PKG-003 合法 / PKG-030 未声明越界）、
  表示间编号时段矛盾（PKG-005 旧纯文本 vs 新富文本、PKG-006 仅时段）、空文本配非空富文本（PKG-007）、
  单字符表示（PKG-004 的 `修`）、深层嵌套内联（PKG-008 60 层、PKG-011 40 层、PKG-023 360 层压力包）、
  两次/三次/实体/中文路径再编码链接（PKG-009/010/011/016/022/028）、纯文本+富文本+位图三表示（PKG-012/019/024）。
  6 个越界包 PKG-025…PKG-030：未声明来源站外链接、未声明纯文本网址、`javascript:` 协议、
  多层再编码包裹站外目标、富文本内部双编号冲突、未声明仅位图。
- `data/batch/batch.json`：由 `npm run build:data` 生成的粘贴包批次（30 包，24 可采信 / 6 需退回）。
- `data/criteria/acceptance-criteria.json`：**逐表示采信口径清单**，逐包给出
  `verdict / selectedRepresentationId / selectedMimeType / sourceDeclared / 期望字段 /
  期望链接 canonical 与 kind / 期望图片 / 矛盾字段 / 退回落点（表示、主承载位置、三语境、原因码、越界类型）`。
- `data/batch-clean/` 与 `data/criteria/criteria-clean.json`：24 个合法包净批，用于验证两出口 GO 正向路径。
- `data-scale4/`：`npm run build:scale4` 确定性扩展的 120 包四倍批（每个基础包 4 份，
  第 k 份对链接再叠加 k 层整串编码），含配套口径清单。
- `data/assets/`：生成器用 Node zlib 手写 PNG 编码器产出的位图条目与站内资源镜像（16 个 PNG），
  使“站内相对资源引用”在本地静态服务下真实可加载，不再因受限网络空白。

验收核心 `scripts/acceptance.mjs` 不读取页面内的口径清单来做裁定；它把**页面真实产出的裁定**
与口径清单逐包比对（`verifyAgainstCriteria`），并在 Chromium 中读取三个承载语境的真实 DOM 做断言。

## 采信规则（与口径清单同构）

1. **平台优先级**：`text/html`（结构化富文本）> `text/plain` > `image/*`（位图文件条目）。
   仅在“可解释且可用”的表示中按优先级选定；空白富文本/空白文本判为不可用并顺延；
   单字符等退化表示不会压过完整富文本。位图是证据型表示，随合法包作为附件承载；
   只带位图的包以位图为采信表示。
2. **编码归一化**：`unwrapEncoding` 循环解码 HTML 实体与百分号编码（含多重再编码、
   `&#x..;`、`&amp;` 与 `%252F` 链），再用 `URL` 相对 `baseUri/站点源` 解析出 canonical 去向；
   同时扫描解包后查询串里内嵌的站外 origin（识别“看似站内跳转、实际包裹站外”）。
3. **来源闸门**：包级 `source.declared=false`（未声明协作系统）一律 `reject`，
   其选定表示不写入备注编辑区/说明属性/公告预览；页面只在只读“表示取证检视”和出口摘要中留痕。
4. **内容与协议校验**：已声明包仍检查 `javascript:/vbscript:/data:text/html` 等不安全协议、
   同一采信表示内部多个不同部位编号/时段（深层嵌套复核栏冲突）、可见内容过短（单字符）。
5. **矛盾处理**：跨表示的编号/时段矛盾不直接退回，按平台优先级选定权威表示，
   并在裁定 `contradictions` 与页面“采信依据”中逐项留痕（PKG-005 即修复“备注出现纯文本旧编号”的回归用例）。
6. **链接去向**：被采信的 `<a>` 在三个语境中都渲染归一化后的 canonical href，绝不改写为其他地址；
   站内图片资源通过 `resourceMirror` 映射到随库本地镜像以保证受限网络可呈现，anchor 去向不变。
   渲染前经白名单净化（去 script/on*/style/class/危险协议），但裁定不依赖净化兜底。

## 三个承载语境与出口

- `#note-editor`：真实 `contenteditable` 备注编辑区，写入安全净化后的采信表示（含位图附件）；
  退回包显示隔离面板与退回落点，不写入任何越界内容。
- `#description-property` + `#description-attr-host`（`title/aria-description/data-remark-text/data-resolved-links`）
  + 属性检查表 + `#description-link-list`：工单 `remark.description` 说明属性承载位置，同源文本与链接去向。
- `#announcement-preview`：当前包的对外公告卡片，`requestIdleCallback`/延迟模式下非首屏渲染；
  页底 `#announcement-board` 仅渲染全部 accept 包。
- 两个出口卡片（`#exit-note-card` 备注交付班组、`#exit-announce-card` 公告同步）由
  `buildShiftConclusions` 从逐包裁定聚合：任一 reject 即 NO-GO 并列出越界摘要
  （包号、表示 id、MIME、主承载位置、三语境、原因码、越界值）；GO 时生成放行清单。
  页面按钮与 `window.__DISPATCH__.performExit()` 的结果和逐包裁定严格一致，验收脚本双向断言。
- 留痕：`buildAuditRecords` 每包一条（auditId、批次/班次/操作员、裁定、采信表示 id/MIME/类型、
  `sourceDeclared/systemId/label`、字段、链接与图片去向、矛盾数、退回落点、内容指纹、规则版本），
  浏览器内表格 + JSONL 导出，CLI 写 `artifacts/audit-trail.jsonl`；记录数恒等于包数，不随异常明细膨胀。

## 性能与规模设计

- 裁定核心为无 DOM 依赖的纯 TypeScript（自研小型 HTML 片段解析器 + 白名单序列化），
  单包裁定亚毫秒；浏览器启动后一次性 `runBatch`，列表/裁定/出口同步产出，
  备注可交互标记在备注+属性渲染后立即打出，**不等公告、图片或空闲回调**。
- 前端经 esbuild 打包为单个 `dist/web/main.js`（约 68 KB，核心内联），受限网络下请求数最少；
  公告预览延迟到空闲/`?announce=defer`，公告板图片 `loading=lazy`。
- 列表与工作台按包渲染，120 包无虚拟化需求；内存实测见上表。
- 验收用 Playwright `chromium.launch({ executablePath: 本机缓存 Chromium, env.LD_LIBRARY_PATH: 本机 chrome-libs })`；
  若环境变量 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向其他 Chromium 会优先使用。

## 接入验收方自带批次/口径清单

```bash
# Node：对任意同构批次与清单出报告/留痕（退出码非 0 表示不一致或时延越界）
node dist/cli/index.js verify \
  --batch /path/to/batch.json --criteria /path/to/criteria.json \
  --report artifacts/custom-report.json --audit artifacts/custom-audit.jsonl

# 浏览器：页面支持 ?batch=<batch.json 的 URL>（相对 /web/index.html 或绝对地址）
# 页面内 window.__DISPATCH__.verifyAgainstCriteria(criteriaJson) 可做浏览器侧比对
```

批次 JSON 契约见 `src/core/types.ts`（`BatchFile/ClipboardPackage/Representation`），
口径清单契约见 `src/core/criteria.ts`（`AcceptanceCriteriaFile/PackageExpectation`）。

## 目录

```
src/core/        同构裁定核心（类型/编码/HTML 解析/字段/链接/净化渲染/裁定/留痕/出口/口径比对）
src/web/main.ts  派单台页面与 window.__DISPATCH__ API
src/cli/index.ts Node 验收 CLI
web/             index.html + styles.css（构建拷贝到 dist/web）
scripts/         资料生成、四倍生成、资源拷贝、静态服务、Playwright 验收
tests/           node:test 核心单测
data/            本地粘贴包批次 + 口径清单 + 净批 + 资源/位图
data-scale4/     四倍规模批次与清单
artifacts/       验收报告、裁定报告、留痕（运行产出）
```

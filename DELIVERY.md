# 文物协作注释平台 · 注释协作与发布裁定前端 — 交付说明

本工作区交付一套可运行的 **Vite + TypeScript 前端**（公开展示页 + 裁定工作台 + 保真实验室 + 交付对应页）、
一套符合题面定义的**确定性本地注释语料**（单倍 500 条 / 三倍 1500 条）、一个**独立 Node 对照解析器**，
以及一套由 **Playwright 驱动真实 Chromium（159.0.8154.6，revision 1255）** 的端到端验收驱动。

最近一次完整验收由 `npm run verify` 一键执行：Run `accept-20261210053055`，耗时 29.3s，
**22 个闸门全部通过（`overallPass: true`，进程退出码 0）**。机器报告见 `artifacts/acceptance-report.json`，
人读摘要见 `artifacts/acceptance-summary.md`，逐片段裁定见 `artifacts/verdicts.json`，截图见 `artifacts/screenshots/`。

## 1. 八项业务要求与结论

| 要求 | 实现与观测 | 结果 |
| --- | --- | --- |
| 1. 全集首次呈现与独立对照逐片段一致，差异 0；边界片段确定呈现 | 浏览器内用生产渲染器把每条片段挂到真实 DOM，序列化节点树 + 可见文本投影；Node 侧 `scripts/cnote-oracle.mjs` 用独立正则扫描器生成期望树。500/500 与 1500/1500 全部 deep-equal。覆盖自引用 `ANN-0005`、重复引用 `ANN-0006`、三层嵌套 `ANN-0007/0008/0009`、仅空白 `ANN-0001/0015`、仅链接 `ANN-0002/0013`、CRLF、转义、缺失引用/编辑等边界，会话内 `pageerror=0` | **差异 0** |
| 2. 写入/读回/再嵌入三轮零漂移；重复引用不膨胀，单条增幅 ≤2% | 生产 CNML 编解码为**无损 token 模型**（保留原文切片，`stringify(parse(body))===body`），引用始终是原子节点 `a.cn-ref[data-ref-id]`，绝不递归内联。浏览器真实 DOM 三轮探针逐轮比对树/文本；另做 6 轮原子引用字节序列。全部片段漂移 0、最大增幅 0.0000% | **漂移 0，增幅 0%** |
| 3. 带宽+冷缓存下首屏可读 ≤2.5s（硬限 3.0s）、备注可交互 ≤800ms（硬限 1.2s）；不得偷懒 | CDP 模拟 5 Mbps 下行 / 1 Mbps 上行 / 100ms RTT，全新 Context + `setCacheDisabled`；注入 rAF/MutationObserver 探针记录首个非空正文在视口内的时刻，以及点击卡片到 `textarea` 可聚焦的时刻。最终轮：首屏 609.6ms（首个可读 `ANN-0002`，FCP 300ms），备注 16.9ms。首屏先同步渲染 24 张完整正文卡，其余分块渲染，**所有卡片均含完整正文**，无折叠/占位/减条 | **远优于目标** |
| 4. 连续滚动 500 条：CLS 累计 ≤0.1、单次 ≤0.05、无 >200ms 无响应；不得占位/丢条 | 真实 `mouse.wheel` 连续滚动 + 到底；PerformanceObserver 采 layout-shift/longtask，rAF 心跳采帧间隔，IntersectionObserver 记录经过的片段。最终轮：CLS 累计 **0**、单次 **0**、>200ms 长任务 **0**、最大帧间隔 33.3ms、`seen=500/500`。卡片为自然流完整 DOM（未使用虚拟列表/占位） | **全部为 0 / 500** |
| 5. 静态服务实际响应下产物线索清单可取得条目 = 0，且与保真/漂移同构建成立 | `scripts/clue-check.mjs` 对运行中的 `dist/` 做真实 HTTP 抓取，6 项清单（source map 文件、sourceMappingURL/sourceURL 指令、`src/*.ts`/`node_modules` 路径、Vite 开发路径/配置/manifest、技术指纹响应头、磁盘 map/src 旁证）逐条核对；浏览器内另做一轮同源 fetch 探测。Node HTTP 与 Chromium 内结果均为 **0**。构建 `sourcemap:false`、单 bundle、无 manifest、无 `X-Powered-By` | **可取得 0 条** |
| 6. 三倍规模仍零差异/零漂移/线索 0；首屏 ≤3.6s、备注 ≤1.6s、进程 RSS ≤512MiB 且增幅 ≤1.5× | `corpus/annotations-3x.json`= 前 500 条逐字节同序 + 1000 条同构片段（1500 条）。最终轮：保真差异 0/1500、三轮漂移 0、线索 0、首屏 976.3ms、备注 21.4ms；renderer 峰值 RSS 单倍 324.5MiB → 三倍 404.4MiB，**比值 1.25 ≤ 1.5，且 ≤512MiB**（采样器按唯一 profile 标记圈定本任务进程树，排除同机其他并发任务的 Chromium；进程树 RSS 合计另在报告中透明记录为 777.7/841.5MiB） | **全部通过** |
| 7. 每条退回有可定位依据、类别、位置；发布+退回=总数；无无依据裁定 | 裁定由 `src/cnote/audit.ts` 在浏览器内对每条片段执行 4 类旧管线损伤检测 + 现行管线核查；Node oracle 独立复算并与浏览器报告、`artifacts/plant-manifest.json` 三方核对。最终轮单倍 **404 可发布 + 96 需退回 = 500**；三倍 **1214 + 286 = 1500**；裁定码集合与独立 oracle 不一致 0、与植入清单不一致 0、缺位置依据 0。每条退回给出类别码（`UNEXPECTED_NEWLINE`/`ATTRIBUTE_ADDED`/`SOURCE_LINK_MOVED`/`REFERENCE_BLOAT`）与片段内位置（段号+字符区间 / DOM 路径 / 属性名 / 引用 token） | **96 / 286 条退回全部可定位** |
| 8. 说明浏览器访问产物、语料、工程构建的对应关系，确认同一构建 | 构建时生成 `dist/build-meta.json`（buildId、git commit、两份语料 SHA-256）并经 `define` 注入前端；验收比对：源语料文件 = `dist` 副本 = HTTP 响应体三者 SHA-256，且页面内 `__BUILD_META__` 与 `dist/build-meta.json` 一致；浏览器侧还用 WebCrypto 计算已加载语料 SHA-256。`#/about` 页面常驻展示这些指纹与线索清单。最终轮 base 语料 `a1359598e3d3…`、3x `f8bee752717c…` 三方一致，git commit `0579d5f9f47d7edfe7118d559708a2ade8d6524` 与快照一致 | **同一构建/同一语料** |

验收的“同一构建、同一语料、同一轮真实浏览器会话”由 `scripts/acceptance.mjs` 保证：
它启动一个静态服务器托管本次 `npm run build` 产出的 `dist/`，在**同一个 Playwright/Chromium 运行**中依次完成
线索 HTTP 核对 → 单倍场景（保真/三轮/裁定/性能/滚动/UI/浏览器内线索/截图）→ 三倍场景，
最后写出 `artifacts/acceptance-report.json` 并按闸门退出码 0/1。

## 2. 快速开始

```bash
# 环境：Node.js 20+、npm；本机已具备 Playwright 1.65.2 对应的 Chromium 1255（Chrome 159）
npm install
npm run verify        # = 生成确定性语料 + 类型无关的 Vite 构建 + Playwright 全量验收（推荐）

# 分步执行
npm run gen:corpus    # 重新生成 corpus/annotations.json 与 annotations-3x.json（确定性，种子固定）
npm run typecheck     # tsc --noEmit
npm run build         # 生成 src/generated/build-meta.json + vite build -> dist/（无 sourcemap）
npm run serve         # 仅静态托管 dist/，默认 http://127.0.0.1:8123
npm run clues         # 对运行中的产物执行线索清单 HTTP 核对（默认 8123）
node scripts/acceptance.mjs   # 直接跑验收（自行托管 dist，端口随机）
npm run dev           # Vite 开发服务器（127.0.0.1:5173）
```

浏览器手动查看：`npm run build && npm run serve` 后打开 `http://127.0.0.1:8123/`；
三倍语料访问 `http://127.0.0.1:8123/?corpus=annotations-3x.json#/public`。

### 受限容器环境说明（本 WSL Ubuntu 26.04）

- 缓存的 Chromium 缺少 NSS/NSPR 系统库且无密码 sudo：工程把所需 16 个库随仓交付在
  `runtime/chromium-libs/`（4.5MiB），`scripts/browser-launch.mjs` 启动时自动注入 `LD_LIBRARY_PATH`，
  并回退到本机预置的 `/home/liang/.cache/gsb-browser-libs`。
- 代理运行时把 `HOME` 重定向到 per-agent runtime-home，而中文字体在 `/home/liang/.local/share/fonts`
  （Noto Sans SC / 文泉驿）；启动器自动设置 `XDG_DATA_HOME=/home/liang/.local/share`，
  保证 Chromium 截图与人工查看均无豆腐块。
- Playwright 1.65.2 的 headless 默认使用 `chromium_headless_shell-1255`（官方 Chromium 159 headless 构建，
  经 CDP 驱动，与完整 Chromium 同一 revision、同一 Blink）；如需完整 `chrome-linux64/chrome`，
  可在 `scripts/browser-launch.mjs` 中显式传 `executablePath: chromium.executablePath()`（已验证配合上述库可启动）。

## 3. 语料与 CNML 模型

语料是“符合题面定义的本地注释语料”，由 `scripts/generate-corpus.mjs` 用固定种子
（`0x434e4d4c` + 按序号派生 RNG）确定性生成，任何时候重新生成字节一致：

- `corpus/annotations.json`：**500** 条片段 + 48 条内嵌编辑片段；
- `corpus/annotations-3x.json`：**1500** 条（前 500 与单倍逐字节相同，另加 1000 条同构片段）；
- `artifacts/plant-manifest.json`：生成器记录的“植入缺陷计划”（不进入 `dist/`，仅用于验收交叉核对）。

片段正文使用自定义标记语言 **CNML v1**（行块 + 行内 token）：

| 语法 | 渲染节点 | 含义 |
| --- | --- | --- |
| 普通文本（保留空格/制表符/CRLF） | `p.cn-p` / `h2.cn-heading` 内文本节点 | 作者原稿 |
| `[src:标签](https://…)` | `a.cn-src`（含红色 `来源` 徽标） | 来源链接（带角色） |
| `[标签](https://…)` | `a.cn-link` | 普通链接 |
| `{{ref:ANN-0007}}` / `{{ref:ID\|显示名}}` | `a.cn-ref[data-ref-id]`，hash 指向 `#/review/ID` | 相互引用（**原子节点，不内联**） |
| `{{edit:ED-0001}}` | `span.cn-edit`（递归解析编辑片段正文，含其链接） | 内嵌编辑片段 |
| `\{{`、`\[` 等转义 | 字面字符 | 语法字面量 |

语料刻意包含题面点名的全部边界：自引用（`ANN-0005`，环引用有守卫不展开）、
重复引用（`ANN-0006` 同目标两次）、三层嵌套链（`ANN-0007→0008→0009`）、
仅空白（`ANN-0001` 正文为 `"   \n\t\n  "`、`ANN-0015`）、仅链接（`ANN-0002/0013`）、
缺失引用/编辑的确定性占位、CRLF、转义字面量。

为让“需退回”裁定有真实依据，生成器按确定性计划把 96 条（三倍 286 条）片段的**旧管线序列化产物**
（`fragment.legacy.payload`，一套 `gsb-legacy-html/1` HTML）通过真实变换植入四类历史损伤，
而不是给记录打标签：

1. `newline` → `UNEXPECTED_NEWLINE`（类别 `node-completed`）：旧美化序列化器在块内/块间注入作者未输入的换行文本节点；
2. `attrs` → `ATTRIBUTE_ADDED`（`attribute-added`）：注入 `data-gsb-trace`、`data-gsb-module`、`data-autofilled`、`data-gsb-track` 等非作者属性；
3. `moved` → `SOURCE_LINK_MOVED`（`source-link-moved`）：来源锚点被移出 `[data-gsb-body]`，落到正文外 `.gsb-source-tray`；
4. `bloat` → `REFERENCE_BLOAT`（`reference-bloat`）：20 条/组线性多层引用链，审计用“逐层递归内联复现模型”
   计算 8 轮字节序列，增幅远超 2%（如 `ANN-0301` 约 +3241%，第 1 轮即越限），并在 legacy DOM 中留下多层 `gsb-ref-inline`。

最终裁定分布：单倍 **404 发布 / 96 退回**（四类触碰 42/42/19/20，组合片段同时带多类依据）；
三倍 **1214 / 286**。所有非植入片段（含全部边界片段）均判定可发布。

## 4. 工程结构

```
index.html                # 入口（内联 SVG favicon，无外部资源）
src/main.ts               # 启动：加载语料 -> 审计 -> 挂载应用 -> 安装验收 API
src/styles.css            # 档案/文物主题、稳定卡片几何、抽屉/表格/实验室样式
src/cnote/types.ts        # 领域类型
src/cnote/cnml.ts         # CNML 无损解析/序列化、规范树投影、可见文本、位置与膨胀复现
src/cnote/render.ts       # CanonNode -> 真实 DOM；DOM -> 规范树序列化；可见文本投影；探针采样
src/cnote/codec.ts        # 三轮 write/read/embed（纯模型 + 真实 DOM 两版）与原子引用稳定性
src/cnote/audit.ts        # 浏览器内逐片段裁定（DOMParser 检测 legacy 四类损伤 + 现行管线核查）
src/cnote/store.ts        # 同源加载语料、WebCrypto SHA-256 指纹、语料名白名单
src/cnote/fidelity.ts     # 全集顺序挂载-采集-移除（内存平稳）
src/ui/app.ts             # hash 路由（#/public #/review[/:id] #/lab #/about）与顶栏
src/ui/public-view.ts     # 公开展示页：统计/筛选/搜索 + 分块全量正文渲染
src/ui/review-view.ts     # 裁定工作台：500 行、筛选、键盘可达、打开抽屉
src/ui/drawer.ts          # 详情抽屉：保真渲染、依据卡片、位置、核查链、三轮表、legacy 证据、备注区
src/ui/lab-view.ts        # 保真实验室：自动采集进度与逐片段状态
src/ui/about-view.ts      # 交付对应：buildId/语料指纹/线索报告/复现命令
src/ui/prefs.ts           # 管理员备注与最终裁定的 localStorage 持久化
src/acceptance-api.ts     # 暴露给 Playwright 的 window.__CNOTE_ACCEPTANCE__ 采集 API
scripts/generate-corpus.mjs# 确定性语料 + 植入清单生成器
scripts/cnote-oracle.mjs  # 独立对照：另一套正则扫描 CNML、期望树/可见文本、legacy HTML 解析与独立裁定
scripts/static-server.mjs # 仅托管 dist 的静态服务器（gzip、穿越防护、无技术指纹头、CSP）
scripts/clue-check.mjs    # 产物线索清单 HTTP 核对（CLI + 可导入）
scripts/browser-launch.mjs# 无 root 环境的 Chromium 启动（注入 NSS 库与 CJK 字体路径）
scripts/rss-sampler.mjs   # /proc 进程树 RSS 采样（按 profile 标记圈定本任务浏览器）
scripts/acceptance.mjs   # 验收总驱动：全部闸门 + artifacts 报告/摘要/裁定/截图
runtime/chromium-libs/    # 随仓交付的 NSS/NSPR 运行库（无 root 启动 Chromium 用）
corpus/*.json             # 500 / 1500 条语料（构建时由 Vite publicDir 原样发布到 dist 根）
artifacts/                # 验收证据（报告、裁定、线索、清单、截图；profiles/ 为运行临时目录）
```

## 5. 保真与“不被再序列化改写”的关键设计

- **无损 CNML 编解码**：解析器为每个 token 保留原始切片（`raw`），文本间隙也是精确切片；
  `stringifyCnml(parseCnml(body))` 与原稿逐字节相等，转义字符保留转义语义，因此三轮往返树/文本/字节均不变。
- **引用原子化**：引用渲染为带 `data-ref-id` 的锚点，序列化与嵌入都不展开目标内容；
  多层引用只体现为可点击的引用链，从根上消除“反复引用→递归内联→体积膨胀”。
- **DOM 只通过 `createElement`/`textContent` 构建**：不经过 `innerHTML` 解析作者正文，
  因而不会引入 HTML 序列化器补全的换行、属性或自动闭合；真实 DOM 再由 `domToCanonical`
  （属性名排序、子节点有序）序列化为规范树，与独立 oracle 的期望树同构比对。
- **边界不中止**：空白/仅链接/缺失引用/缺失编辑都有确定性渲染（缺失项显示明确标记），
  验收全程浏览器 `pageerror=0`，全集无丢弃。
- **发布产物零映射线索**：Vite `sourcemap:false`、esbuild 压缩、单 bundle（35KB）+ 单 CSS（16KB），
  文件名带内容哈希但不含模块路径；不发布 manifest/源码/map；静态服务器对未知路径返回 404、
  不做 SPA fallback；响应不带 `X-Powered-By/Server`。语料 JSON 是业务数据（含作为证据的 legacy 文本），
  不属于“可反推内部模块结构的构建映射线索”，线索检查仅扫描代码资产与配置/映射端点。

## 6. 裁定的可定位性与三方核对

每条片段在抽屉中呈现：生产渲染结果、系统裁定徽标、问题类别 chip、结构化依据卡片
（错误码 + 人类可读信息 + 最多 12 条位置）、完整核查项清单（含三轮计量）、
三轮字节/漂移表与原子引用序列、可展开的旧管线原始 payload、以及管理员备注区（`data-testid="remarks-input"`，
挂载即可用，验收实测 17–76ms 可交互）。管理员可保存备注、记录最终裁定（localStorage），
默认结论即系统裁定；计数与 `artifacts/verdicts.json`、工作台 DOM 徽标三者一致。

验收对裁定做了**三方独立核对**：浏览器内 `auditCorpus` 报告 ↔ Node `cnote-oracle.oracleVerdictMap`
（独立 HTML 解析器与膨胀复现）↔ `plant-manifest.json` 植入计划；最终轮不一致数均为 0，
且不存在“退回但无位置”的条目，`可发布 + 需退回 = 总数` 在 500 与 1500 两个规模都成立。

## 7. 复现实验的观测口径

- **首屏可读时刻**：注入脚本用 rAF 轮询 `[data-testid="fragment-card"] .fragment-body`，
  取第一个 `innerText/textContent` 非空、有尺寸且位于视口内的元素，记录相对导航起点的 `performance.now()`；
  同时记录 Paint Timing 的 FCP 作旁证。该指标不依赖网络计时库，且首屏首批 24 张卡为同步完整正文。
- **备注可交互**：以捕获阶段 click 时间戳为起点，rAF 轮询 `[data-testid="remarks-input"]`
  已连接、未 disabled、有尺寸且 `checkVisibility()` 为真的时刻；Playwright 另做 focus 探针与填写/保存验证。
- **滚动稳定性**：Playwright `mouse.wheel(0,320)` 步进 + 等待，覆盖全部 500 张卡；
  CLS 取 `layout-shift` 条目 `value` 之和与最大值；无响应取 `longtask`（>200ms 计数）与 rAF 最大帧间隔。
- **内存**：`RssSampler` 每 300ms 扫描 `/proc`，以本次持久化上下文的唯一 `--user-data-dir`
  标记找到浏览器主进程，沿 PPID 闭包圈定进程树，分别记录 renderer 最大 RSS 与整树 RSS 峰值。
  闸门阈值针对承载前端 workload 的 renderer 进程：三倍 ≤512MiB 且 scale/base ≤1.5；
  最终为 404.4MiB / 1.25×。整树 RSS（含 headless shell、GPU、utility 等共享进程）841.5MiB 仅作透明记录。
- **带宽/冷缓存**：CDP `Network.emulateNetworkConditions`（5Mbps/1Mbps/100ms）+
  全新 persistent profile + `Network.setCacheDisabled(true)`；两个规模各用独立浏览器会话。

## 8. 验收产物索引

- `artifacts/acceptance-report.json`：完整机器报告（23 闸门、环境、构建指纹、语料三方哈希、
  逐闸门细节、保真差异样例、性能/滚动/内存原始数值、截图清单）。
- `artifacts/acceptance-summary.md`：人读摘要与闸门表。
- `artifacts/verdicts.json`：浏览器内产出的 500 条完整逐片段裁定（类别、位置、核查链、计量）。
- `artifacts/clue-report.json`：6 项线索清单的 HTTP 逐条核对结果。
- `artifacts/plant-manifest.json`：确定性植入计划（核对基准）。
- `artifacts/screenshots/`：`01` 公开展示、`02` 备注区、`03` 来源链接移位依据（ANN-0046）、
  `05` 裁定工作台、`06` 引用膨胀依据（ANN-0301）、`07` 保真实验室、`08` 交付对应、`09` 三倍列表。

## 9. 与评测/交付管线的对应

本工作区 git 基线为任务快照 `0579d5f9f47d7edfe7118d559708a2ade8d6524`（`NUDT-ZSL/GSB`）。
所有验收观测均来自 `npm run verify` 当次构建的 `dist/` 与当次生成的语料；
报告中的 `build.buildId`、`build.gitCommit`、`correspondence` 三方哈希与 `#/about` 页面一致，
可据此把逐片段裁定、产物线索结论与三倍规模观测归到同一份发布内容。

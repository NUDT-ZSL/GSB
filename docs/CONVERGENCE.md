# 收敛说明：零映射线索与首屏交付指标

本文件说明巡检控制台从“可反推内部模块划分与资料出处的构建”收敛到交付形态的
工程措施，以及 8 项业务要求在代码与验收中的对应位置。所有结论均由
`scripts/acceptance.mjs` 在真实 Chromium 与本地静态服务上复测，报告见
`artifacts/acceptance-report.md`。

## 1. 零映射线索（业务要求 1、8）

线索定义：可从 `dist/` 产物文件或 `scripts/serve.mjs` 实际 HTTP 响应中取得、
并能反推内部模块划分或资料出处的“映射引用”。扫描目录 `scripts/lib/clues.mjs`
内置 18 条内容规则 + 2 条响应头规则，分三类：

- sourcemap：`*.map` 文件、`sourceMappingURL`、`"sources"/"sourcesContent"`、
  `SourceMap`/`X-SourceMap` 响应头、`sourcemap` 关键字。
- 模块划分：`webpack://`、`__vite__mapDeps`、打包器/编译器身份词
  （vite/rollup/esbuild/webpack 等）、`.../src/*.ts` 源码路径、`.ts/.tsx` 引用、
  `node_modules/`、`file:///` 与绝对 home 路径、框架运行时标记、
  `manualChunks/chunkFileNames` 配置痕迹。
- 资料出处：任务工作区标识（`uid42a8691e`、`reczz28`、`1122Feedback`）、
  上游仓库标识（`NUDT-ZSL/GSB`）、`feedback/uid` 路径、`workspace.json`、
  生成器自陈字段。

构建侧收敛措施（`vite.config.ts`）：

- `build.sourcemap = false`、`manifest = false`，不产出任何 map 与清单；
- `minify: 'esbuild'` 并 `legalComments: 'none'`，压缩移除注释与调试信息；
- `entryFileNames/chunkFileNames/assetFileNames` 全部为 `assets/[hash]`
  泛化内容哈希名，入口/共享块/CSS 文件名不含 `rules`、`devices`、`pages`、
  `components` 等模块语义；
- 业务配置以运行时 `fetch('data/<batch>/<kind>.json')` 加载，模块代码中
  不出现数据文件的仓库路径、生成脚本路径或来源元数据；配置 JSON 只含业务字段；
- 静态服务（`scripts/serve.mjs`）不发送 `Server`、`SourceMap` 头，
  不提供目录列表，路径穿越返回 404，`.map` 请求 404。

验收同时做“产物目录全量文本扫描”和“对全部产物 URL 的实际 HTTP 响应扫描
（状态/响应头/正文）”，并追加 `/assets/` 目录、不存在的 `.map`、
编码穿越路径、`/scripts/` 可达性四类探测；线索条目数闸门 G1/G1b 要求为 0。

## 2. 呈现对应正确性（业务要求 1、6）

- 唯一数据源：`scripts/gen-data.mjs` 确定性生成
  `data/inspection/original/{rules,devices}.json`（84 规则 / 72 设备）与
  `data/inspection/scale3/{rules,devices}.json`（252 / 216，三厂区三倍扩展）；
  `scripts/copy-data.mjs` 将同一份数据原样拷入 `dist/data`。
- 页面每个单元格带 `data-field`，链接带 `help-link/manual-link` 类；
  验收用 esbuild 编译页面共用的 `src/shared/format.ts`，调用与页面完全相同的
  `expectedRuleCell/expectedDeviceCell` 计算期望文本，在 16 格矩阵
  （常规/受限 × 桌面 1440×900 / 平板 768×1024 × 两页 × 两批）中逐字段比对
  名称、单位、标准范围、读数、状态中文标签与徽章 `data-status`、时间、
  帮助/详册链接 `href`，并校验行数与配置一致、ID 无重复。
- 帮助锚点与配置 `helpUrl` 一一对应（六个专业类别锚点存在于
  `public/help/rules-help.html`）；`npm test` 对数据规模、字段完整性、
  状态集合、详册文件存在性做 5 项不变量测试。

## 3. 首屏性能与字节归属（业务要求 2、3、5）

- 零框架运行时：页面为手写 TypeScript + 原生 DOM，三枚 JS 块合计约 14 KB
  （原始批，未压缩），CSS 约 11 KB；无 Web 字体、无图片首屏请求。
- 配置 JSON 与代码同源于一次构建；服务对文本启用 gzip，CDP 实测首屏
  线上字节约 17 KB（含 HTML/JS/CSS/JSON，gzip 后 encodedDataLength）。
- TTI 口径：页面在数据渲染、事件绑定与双 rAF 提交后写入
  `window.__INSPECTION_CONSOLE__.readyAt = performance.now()`
  （相对导航 `timeOrigin`），验收 `waitForFunction(ready && count)` 后读取，
  每格 20 次冷缓存（CDP `setCacheDisabled`）导航，取最近秩 p95。
  受限档为 CDP 180 ms RTT + 256 KiB/s 上下行（可复现的严格档位）。
- 交互时延双口径：应用内 `instrumentHandler` 记录事件分发到下一帧提交的
  毫秒样本；浏览器原生 Event Timing（`durationThreshold: 0`）记录
  click/input/keydown 的 `duration`；验收执行真实 Playwright 点击/输入序列
  （类别/状态芯片、搜索、行打开模态、关闭、键盘 Enter/Escape）。
- 字节归属：CDP `Network.loadingFinished.encodedDataLength` 按 URL 分类
  `help-image`（`/help/img/`）、`device-manual`（`/manuals/`）、
  `help-page`、`critical`。帮助附图（3 张手写 PNG）与 6 份设备详册 PDF
  只被帮助页/行内链接引用，首屏导航不发起这些请求；另在独立探针中
  真实点击行内帮助链接捕获弹窗、等待附图 `naturalWidth>0`，并 fetch
  校验全部资源 200 与 `%PDF-` 魔数。
- 三倍规模：同产物切换 `?batch=scale3` 复测 TTI 倍率（p95 线性与中位数）、
  交互 p95；独立持久化 Chromium（唯一 `user-data-dir` 锁定进程树）
  以 100 ms 采样渲染进程 RSS 峰值。

## 4. 布局稳定（业务要求 4、7）

- 所有配置条目在数据到达后一次性原子渲染，不存在“先出骨架/图例、
  再插入明细”的晚到插入；状态图例、筛选芯片与列表同批提交。
- 配置插入区域 `#rule-list/#device-list` 为有界滚动容器
  （`clamp(320px,56vh,600px)` + `scrollbar-gutter: stable`），
  行插入与筛选只改变该区域内部，外层顶栏、帮助段落、页脚不位移；
  行详情用 `position: fixed` 模态而非内联展开，不推动页面。
- CLS 由页面内 `PerformanceObserver('layout-shift')` 统计，
  排除 `hadRecentInput`（用户输入引发的筛选/展开），并在验收中
  重置“可交互后干净窗口”双读；矩阵 16 格与切换 6 跳的 gated CLS 均为 0，
  整段会话 CLS 最大也低于 0.04。
- 入口切换为同工程两个 HTML 文档 + 顶栏链接；`src/shared/shell.ts`
  会把当前 `?batch=` 写到切换链接上，三倍批往返后批次保持、条目数与字段
  仍由矩阵比对覆盖；切换链在常规桌面、常规三倍、受限桌面三链路上复测
  CLS 与交互 p95。

## 5. 运行条件覆盖（业务要求 6、7、8）

| 维度 | 取值 |
| --- | --- |
| 网络 | 常规（本机无节流、CDP 关缓存）；受限（180 ms 延迟、256 KiB/s） |
| 视口 | 桌面 1440×900；平板 768×1024（hasTouch、DSF 2） |
| 页面 | 规则说明 `index.html`；设备清册 `devices.html` |
| 批次 | 原始批 original；三倍批 scale3（URL `?batch=`） |
| 浏览器 | 本机 Playwright 缓存 Chromium 159（chromium-1255），headless |
| 中文字形 | 验收生成 `artifacts/fontconfig/fonts.conf` 并经
  `FONTCONFIG_FILE` 引入 `/home/liang/.local/share/fonts` 的
  Noto Sans SC / 文泉驿，截图中文真实可见 |

## 6. 一键复现

```bash
npm install
npm test            # 数据不变量单元测试
npm run acceptance  # 生成数据/资源 → tsc 类型检查 → Vite 构建 → 拷贝数据 →
                    # Playwright/Chromium 16 格矩阵 + 性能/内存/切换全量验收
npm run serve       # 手动托管 dist：http://127.0.0.1:8179/
npm run scan:clues  # 仅扫描 dist 目录线索
```

可选用环境变量：`ACCEPT_SAMPLES`（TTI 样本数，默认 20）、
`ACCEPT_SCALE_SAMPLES`（倍率样本数，默认 11）、`ACCEPT_QUICK=1`（冒烟）。

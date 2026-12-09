# 巡检控制台 · 零映射线索收敛与首屏性能交付说明

本工作区从零交付一套可构建、可复现验收的 TypeScript + Vite 巡检控制台：
**规则说明页**（`index.html`，点检规则）与**设备清册页**（`devices.html`，
设备读数状态）由同一工程构建，经 `scripts/serve.mjs` 本地静态托管；
配置数据覆盖**原始批**（84 条规则 / 72 台设备）与**三倍批**
（252 条 / 216 台，三厂区站点扩展）。全部 8 项业务要求由
`scripts/acceptance.mjs` 在真实 Chromium（本机 chromium-1255 / Chromium 159）
上实测，最近一次完整运行（TTI 每格 20 次冷导航、全量交互序列）结果为
**16/16 闸门通过，退出码 0**。

## 一键验收

```bash
npm install
npm test            # 数据不变量单元测试（5/5 通过）
npm run acceptance  # gen 数据/资源 → tsc 类型检查 → Vite 构建 → 拷贝数据
                    # → Playwright/Chromium：线索扫描 + 16 格字段比对
                    # + TTI p95 + 交互时延 + CLS + 字节归属 + 三倍倍率/内存 + 切换
npm run serve       # 手动托管 dist：http://127.0.0.1:8179/
npm run scan:clues  # 仅扫描 dist 产物线索
```

验收产物（`artifacts/`）：

- `acceptance-report.md` / `acceptance-report.json`：16 闸门与全部指标；
- `gate-results.json`：闸门机读结果（`allPassed=true`）；
- `clue-report.json`：产物 22 文件 + HTTP 23 URL 的线索扫描明细（0 条）；
- `correctness-report.json`：16 格逐字段比对与每条 mismatch（0）；
- `performance-report.json`：TTI 样本分位与交互双口径时延；
- `byte-attribution.json` / `on-demand-report.json`：字节分类与按需资源探针；
- `cls-report.json`：16 格 CLS 观测；`switch-report.json`：12 个切换跳点；
- `scale-report.json`：三倍倍率；`memory-scale3.json`：渲染进程 RSS 采样；
- `screenshots/`：16 格真实截图（桌面/平板 × 两页 × 两批，中文正常渲染）；
- `fontconfig/fonts.conf`：验收浏览器中文字形配置（自动生成）。

## 交付指标（最近一次完整运行，同一产物、同一批数据）

| 要求 | 闸门实测 | 门槛 | 结论 |
| --- | --- | --- | --- |
| 1 零映射线索 | 产物+HTTP 线索条目 **0**（18 内容规则+2 响应头规则；无 `.map`、无 `sourceMappingURL`、哈希泛化文件名） | 0 条 | ✅ |
| 1/6 呈现对应 | 16 格逐字段比对 **0 错配**；原始 84/72、三倍 252/216 行数全一致、ID 无重复；链接 href 全一致 | 错误 0、条目一致 | ✅ |
| 2 常规 TTI p95（规则页） | **76.3 ms**（n=20，最近秩；max 76.7） | ≤ 2000 ms | ✅ 余量 ~26× |
| 2 受限 TTI p95（规则页） | **663.3 ms**（CDP 180 ms RTT + 256 KiB/s；max 668.6） | ≤ 3200 ms | ✅ 余量 ~4.8× |
| 2 交互响应 p95 | 应用埋点 **14.9 ms** / max 20 ms（n=276）；Event Timing p95 32 ms | p95 ≤ 200 ms | ✅ |
| 3 延迟资源字节占比 | 首屏捕获帮助附图+设备详册占比 **0.000%**、字节 0；3 PNG + 6 PDF 仅按需可达 | ≤ 12% | ✅ |
| 4 布局偏移 | 可交互后干净窗口 CLS 最大值 **0**；整段会话最大 0.0358 | ≤ 0.1 | ✅ |
| 5 三倍 TTI 倍率 | 规则 **1.024**、设备 **1.217**（p95 线性；中位 1.10/1.35） | ≤ 1.8 | ✅ |
| 5 三倍交互 / 内存 | 交互 p95 **13.9 ms**；渲染进程 RSS 峰值 **255.7 MiB** | ≤200 ms / ≤512 MiB | ✅ |
| 6/8 条件覆盖 | 常规/受限 × 桌面 1440×900 / 平板 768×1024 × 两页 × 两批 = 16 格全部 ready+load 完成 | 100% 一致 | ✅ |
| 7 入口切换 | 3 条切换链 12 跳（常规原始 3 往返、常规三倍、受限原始 2 往返）；CLS max **0**、切换交互 p95 **14.9 ms**（n=144）、`?batch=scale3` 批次保持 | CLS≤0.1、p95≤200 | ✅ |
| 8 一致结论 | 零线索/零错配/可交互/完整呈现在全部 16 格与原始、三倍批下一致 | 不放宽 | ✅ |

设备页 TTI 同门槛自检：常规 p95 72 ms、受限 659.9 ms。

## 关键收敛措施

- **零线索产物**：`vite.config.ts` 关闭 sourcemap/manifest，esbuild 压缩去注释，
  入口/分块/资源名全部 `assets/[hash]` 泛化；代码不引用源码路径、仓库标识或
  数据生成路径；配置 JSON 仅含业务字段并经运行时 `fetch('data/<batch>/…')` 加载；
  静态服务无 `Server/SourceMap` 头、无目录列表、穿越与 `.map` 探测均 404。
  扫描器与扫描规则见 `scripts/lib/clues.mjs`，措施细节见 `docs/CONVERGENCE.md`。
- **首屏快且稳**：零框架手写 TS/DOM，JS 合计约 14 KB、CSS 11 KB，无 Web 字体与
  首屏图片；服务 gzip 文本，CDP 实测首屏线上字节约 17 KB；条目原子渲染、
  列表为有界滚动插入区（`scrollbar-gutter: stable`），详情用 fixed 模态，
  从架构上消除插入推移与重复呈现。
- **字节归属真实可验**：帮助页附图（`public/help/img/*.png`，手写 PNG 编码）与
  设备详册（`public/manuals/*-detail.pdf`，真实 PDF）只被帮助页/行内链接引用；
  验收用 CDP `encodedDataLength` 分类，并真实点击行内帮助链接捕获弹窗、
  等待附图解码、校验 PDF 魔数与全部 HTTP 200。
- **数据与口径同源**：`scripts/gen-data.mjs` 是唯一数据生成源（固定种子确定性），
  `copy-data.mjs` 把同一 JSON 拷入 `dist/data`；验收编译页面同款
  `src/shared/format.ts` 计算期望单元格文本，杜绝比对口径漂移。
- **中文字形**：运行环境 `HOME` 被重定向导致 fontconfig 看不到
  `/home/liang/.local/share/fonts` 的 Noto Sans SC/文泉驿；验收自动生成
  `artifacts/fontconfig/fonts.conf` 并以 `FONTCONFIG_FILE` 注入 Chromium，
  截图中文真实可见（验收脚本自带该环境适配，无需人工操作）。

## 目录结构

- `index.html` / `devices.html`：规则说明页 / 设备清册页入口（Vite MPA）。
- `src/rules/rules.ts`、`src/devices/devices.ts`：两页渲染、检索筛选、详情模态、埋点。
- `src/shared/`：类型、与验收共用的字段格式化、CLS/交互埋点、DOM 辅助、批次/数据外壳。
- `src/styles/app.css`：响应式（桌面表格 / 平板卡片）、状态色、模态与稳定布局。
- `data/inspection/{original,scale3}/`：原始批与三倍批配置（rules/devices）。
- `public/help/`、`public/manuals/`、`public/favicon.svg`：帮助段落+附图与设备详册。
- `scripts/`：数据/资源生成、数据拷贝、零线索静态服务、线索扫描、全量验收。
- `tests/data.test.mjs`：数据规模/字段/链接/资源不变量测试。
- `dist/`：当前交付构建产物（可直接由 `scripts/serve.mjs` 托管）。

## 手动抽查

```bash
npm run serve            # 然后浏览器打开 http://127.0.0.1:8179/
# 规则页：/index.html?batch=scale3 查看三倍批 252 条
# 设备页：/devices.html?batch=scale3 查看三倍批 216 台与四档状态
# 帮助附图：/help/rules-help.html；设备详册：/manuals/fire-safety-detail.pdf
```

说明：受限网络档位在验收中固定为 CDP 180 ms 往返延迟、256 KiB/s 上下行
（比仅描述“受限”更严格且可复现）；TTI 取 20 次冷导航最近秩 p95。
所有观测均为本机本次构建（`dist/` 与 `npm run acceptance` 同一次产物）实测，
报告 JSON 含逐样本与逐格明细，可复验。

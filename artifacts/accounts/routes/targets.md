# 路由账目 · 目标目录条目（/targets）

- 路由 ID：`targets` · 入口形态：懒加载路由块（lazy chunk）
- 裁定条件：真实 Chromium 159.0.8154.6 · 最低带宽档 `station-low`（512 kbps / RTT 300 ms）· 桌面 1440×900，并测台站平板 768×1024
- 构建产物：`dist/`（Vite + TypeScript，零运行时第三方依赖）· 审计运行 2026-12-09T17:40:35.083Z
- **逐路由裁定：✅ 放行（PASS）**

## 首屏资源归属与字节分解（该次真实浏览器加载记录）

原始记录：`artifacts/browser-runs/03-primary-targets-station-low-desktop.json` · 截图：`artifacts/screenshots/03-primary-targets-station-low-desktop.png`

| 归属 | 资源 | 类型 | 状态 | 传输字节(CDP) | 原始字节 | 完成相对正文(ms) | 相对文档完成(ms) | 退回/失败 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| 文档 HTML | `targets` | Document | 200 | 1558 | — | — | 342.2 | 无 |
| 首屏脚本 JS | `index-BzS2EGEt.js` | Script | 200 | 10491 | 34677 | -346 | 891.6 | 无 |
| 样式 CSS | `style-C79eEqVd.css` | Stylesheet | 200 | 4516 | 16054 | -414.9 | 822.7 | 无 |
| 首屏脚本 JS | `targets-D05bvg4_.js` | Script | 200 | 2124 | 4297 | -3.3 | 1234.3 | 无 |
| 目标目录全量资源（延迟） | `targets-full.baseline.json` | Fetch | 200 | 7584 | 55250 | +454.6 | 1692.2 | 无 |
| 图表区脚本（延迟） | `full-chart-Dt3lkUf4.js` | Script | 200 | 1246 | 1469 | +340.2 | 1577.9 | 无 |

**字节分解（浏览器实际下载记录；wire 为 gzip 后传输字节）**

- 文档 HTML：1558 B（1.5 KiB）
- 首屏脚本 + 样式合计：**18377 B（17.9 KiB）**；未压缩原始合计 56497 B（55.2 KiB）；判定上限 266240 B（260 KiB）
- 数据资源合计：7584 B（归属见上表，不计入脚本样式上限）

## 呈现时序（页面 performance 时钟，ms 自导航起点）

- 首条可读文本 `firstTextAt`：1238 ms
- 首屏可读正文 `readableAt`（≥8 完整行+控件）：**1238 ms**（界限 1800 ms）
- 95% 行覆盖 `coverageAt`（≥23 行）：1238 ms；最终 DOM 行 120
- 图表区脚本完成：1578.2 ms —— 晚于正文：满足 ✅
- 目标目录全量资源完成：1692.6 ms —— 晚于正文：满足 ✅
- 应用生命周期标记：app:module-eval@893；app:mount-called@894；route:targets:mounted@1237；feed:embedded@1237；feed:done@1237；router:navigated@1237；catalog:request@1238；late:kickoff@1254；late:chart-script-loaded@1579；late:chart-no-mount@1579；catalog:loaded@1693；route:targets:catalog-rendered@1697

## 交互响应与布局位移

- 本路由无 R4 控件交互项（控件响应证据见 `windows.md` 与 `controls.md`）。
- CLS（主指标剔除 hadRecentInput）：**0**（界限 0.05）；layout-shift 事件 1 条；位移源落在 `#window-table` 行位置：**0** 条
- 位移事件位置明细（最多 10 条）：
  - value=0.00001 startTime=1716.6ms inWindowTable=false sources=[span.meta-pill]

## 退回/回退触发核对

- 网络失败请求：0；页面 pageerror：0；应用错误标记：0
- 骨架占位残留 visibleSkeleton=false；启动占位 #route-boot 残留=false；正文文本长度=9644
- 本账目由审计探针从真实加载记录生成；任何资源失败或正文未达阈值都会使该路由裁定为“退回”。

## 台站平板视口（768×1024 · station-low）

- readableAt=1252.8 ms（≤1800）；coverageAt=1252.8；渲染行=120；脚本样式 wire=17.9 KiB；CLS=0；窗口表行位移=0。

## 各带宽档同类观测（桌面 1440×900，同一构建产物）

| 档位 | 带宽/RTT | readableAt(ms) | 脚本样式 wire(KiB) | CLS | 表行位移 | 控件反馈(ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| station-low（判定档） | 512kbps/300ms | 1238 | 17.9 | 0 | 0 | — |
| station-mid | 台站中档 2Mbps / RTT120ms | 464.9 | 17.9 | 0 | 0 | — |
| campus-high | 市区链路档 10Mbps / RTT40ms | 160.3 | 17.9 | 0 | 0 | — |

## 切换进入本路由（要求3）

- 台站低带宽档 512kbps / RTT300ms · 1440×900：新增请求 **1**（上限 2）；切换后可读完整用时 **375.8 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `targets-D05bvg4_.js`。
- 台站低带宽档 512kbps / RTT300ms · 768×1024：新增请求 **1**（上限 2）；切换后可读完整用时 **377.2 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `targets-D05bvg4_.js`。
- 台站中档 2Mbps / RTT120ms · 1440×900：新增请求 **1**（上限 2）；切换后可读完整用时 **160.8 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `targets-D05bvg4_.js`。
- 市区链路档 10Mbps / RTT40ms · 1440×900：新增请求 **1**（上限 2）；切换后可读完整用时 **73.4 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `targets-D05bvg4_.js`。

## 裁定依据明细

- ✅ R1-targets-desktop R1 可读正文≤1.8s 且早于图表脚本/全量目录（目标目录条目·1440×900）
- ✅ R1-targets-tablet R1 可读正文≤1.8s 且早于图表脚本/全量目录（目标目录条目·768×1024）
- ✅ R1-sweep-targets-station-mid R1 各带宽档时序（目标目录条目·台站中档 2Mbps / RTT120ms）
- ✅ R1-sweep-targets-campus-high R1 各带宽档时序（目标目录条目·市区链路档 10Mbps / RTT40ms）
- ✅ R2-bytes-targets R2 脚本+样式传输≤260KB（目标目录条目）
- ✅ R3-station-low-desktop-targets R3 切换→targets：新增请求≤2 且 1200ms 内正文完整（台站低带宽档 512kbps / RTT300ms·1440×900）
- ✅ R3-station-low-tablet-targets R3 切换→targets：新增请求≤2 且 1200ms 内正文完整（台站低带宽档 512kbps / RTT300ms·768×1024）
- ✅ R5-cls-targets-desktop R5 冷启动 CLS≤0.05 且无窗口表行位移（目标目录条目·1440×900）
- ✅ R5-cls-targets-tablet R5 冷启动 CLS≤0.05 且无窗口表行位移（目标目录条目·768×1024）
- ✅ R5-sweep-cls-targets-station-mid R5 各带宽档 CLS≤0.05 且无表行位移（目标目录条目·台站中档 2Mbps / RTT120ms）
- ✅ R5-sweep-cls-targets-campus-high R5 各带宽档 CLS≤0.05 且无表行位移（目标目录条目·市区链路档 10Mbps / RTT40ms）
- ✅ 切换账目 station-low/desktop → targets
- ✅ 切换账目 station-low/tablet → targets
- ✅ 切换账目 station-mid/desktop → targets
- ✅ 切换账目 campus-high/desktop → targets

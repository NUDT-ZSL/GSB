# 路由账目 · 交互控件台（/controls）

- 路由 ID：`controls` · 入口形态：懒加载路由块（lazy chunk）
- 裁定条件：真实 Chromium 159.0.8154.6 · 最低带宽档 `station-low`（512 kbps / RTT 300 ms）· 桌面 1440×900，并测台站平板 768×1024
- 构建产物：`dist/`（Vite + TypeScript，零运行时第三方依赖）· 审计运行 2026-12-09T17:40:35.083Z
- **逐路由裁定：✅ 放行（PASS）**

## 首屏资源归属与字节分解（该次真实浏览器加载记录）

原始记录：`artifacts/browser-runs/07-primary-controls-station-low-desktop.json` · 截图：`artifacts/screenshots/07-primary-controls-station-low-desktop.png`

| 归属 | 资源 | 类型 | 状态 | 传输字节(CDP) | 原始字节 | 完成相对正文(ms) | 相对文档完成(ms) | 退回/失败 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| 文档 HTML | `controls` | Document | 200 | 1558 | — | — | 341.6 | 无 |
| 首屏脚本 JS | `index-BzS2EGEt.js` | Script | 200 | 10491 | 34677 | -367.3 | 890.6 | 无 |
| 样式 CSS | `style-C79eEqVd.css` | Stylesheet | 200 | 4516 | 16054 | -435.3 | 822.6 | 无 |
| 首屏脚本 JS | `controls--gExsMXe.js` | Script | 200 | 2353 | 4831 | -23.8 | 1234.2 | 无 |
| 目标目录全量资源（延迟） | `targets-full.baseline.json` | Fetch | 200 | 7584 | 55250 | +456.6 | 1714.6 | 无 |
| 图表区脚本（延迟） | `full-chart-Dt3lkUf4.js` | Script | 200 | 1246 | 1469 | +319.8 | 1577.8 | 无 |

**字节分解（浏览器实际下载记录；wire 为 gzip 后传输字节）**

- 文档 HTML：1558 B（1.5 KiB）
- 首屏脚本 + 样式合计：**18606 B（18.2 KiB）**；未压缩原始合计 57031 B（55.7 KiB）；判定上限 266240 B（260 KiB）
- 数据资源合计：7584 B（归属见上表，不计入脚本样式上限）

## 呈现时序（页面 performance 时钟，ms 自导航起点）

- 首条可读文本 `firstTextAt`：1258.4 ms
- 首屏可读正文 `readableAt`（≥6 完整行+控件）：**1258.4 ms**（界限 1800 ms）
- 95% 行覆盖 `coverageAt`（≥12 行）：1258.4 ms；最终 DOM 行 24
- 图表区脚本完成：1578.2 ms —— 晚于正文：满足 ✅
- 目标目录全量资源完成：1715 ms —— 晚于正文：满足 ✅
- 应用生命周期标记：app:module-eval@893；app:mount-called@893；route:controls:mounted@1236；feed:embedded@1237；feed:done@1237；router:navigated@1237；selection:change@1237；route:controls:rows-complete@1238；late:kickoff@1260；catalog:request@1260；selection:change@1317；late:chart-script-loaded@1579；late:chart-no-mount@1580；catalog:loaded@1716

## 交互响应与布局位移

- 真实输入交互：目标 `#controls-next-btn` → 选中 `W-017`；点击事件→高亮反馈 1.7 ms；正文里程碑→反馈 58.5 ms（界限 400 ms）；判定 ✅ 高亮反馈与标记均观测到
- CLS（主指标剔除 hadRecentInput）：**0**（界限 0.05）；layout-shift 事件 0 条；位移源落在 `#window-table` 行位置：**0** 条
- 未观测到任何 layout-shift 事件（固定高度滚动区、预留图表/控件尺寸、系统字体栈共同保证）。

## 退回/回退触发核对

- 网络失败请求：0；页面 pageerror：0；应用错误标记：0
- 骨架占位残留 visibleSkeleton=false；启动占位 #route-boot 残留=false；正文文本长度=3395
- 本账目由审计探针从真实加载记录生成；任何资源失败或正文未达阈值都会使该路由裁定为“退回”。

## 台站平板视口（768×1024 · station-low）

- readableAt=1261.8 ms（≤1800）；coverageAt=1261.8；渲染行=24；脚本样式 wire=18.2 KiB；CLS=0；窗口表行位移=0；点击→反馈=1.7 ms。

## 各带宽档同类观测（桌面 1440×900，同一构建产物）

| 档位 | 带宽/RTT | readableAt(ms) | 脚本样式 wire(KiB) | CLS | 表行位移 | 控件反馈(ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| station-low（判定档） | 512kbps/300ms | 1258.4 | 18.2 | 0 | 0 | 1.7 |
| station-mid | 台站中档 2Mbps / RTT120ms | 468.6 | 18.2 | 0 | 0 | — |
| campus-high | 市区链路档 10Mbps / RTT40ms | 177.9 | 18.2 | 0 | 0 | — |

## 切换进入本路由（要求3）

- 台站低带宽档 512kbps / RTT300ms · 1440×900：新增请求 **1**（上限 2）；切换后可读完整用时 **349.6 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `controls--gExsMXe.js`。
- 台站低带宽档 512kbps / RTT300ms · 768×1024：新增请求 **1**（上限 2）；切换后可读完整用时 **345.1 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `controls--gExsMXe.js`。
- 台站中档 2Mbps / RTT120ms · 1440×900：新增请求 **1**（上限 2）；切换后可读完整用时 **154.3 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `controls--gExsMXe.js`。
- 市区链路档 10Mbps / RTT40ms · 1440×900：新增请求 **1**（上限 2）；切换后可读完整用时 **67.1 ms**（上限 1200）；整页空白/骨架回退=否 ✅；新增资源：首屏脚本 JS `controls--gExsMXe.js`。

## 裁定依据明细

- ✅ R1-controls-desktop R1 可读正文≤1.8s 且早于图表脚本/全量目录（交互控件台·1440×900）
- ✅ R1-controls-tablet R1 可读正文≤1.8s 且早于图表脚本/全量目录（交互控件台·768×1024）
- ✅ R1-sweep-controls-station-mid R1 各带宽档时序（交互控件台·台站中档 2Mbps / RTT120ms）
- ✅ R1-sweep-controls-campus-high R1 各带宽档时序（交互控件台·市区链路档 10Mbps / RTT40ms）
- ✅ R2-bytes-controls R2 脚本+样式传输≤260KB（交互控件台）
- ✅ R3-station-low-desktop-controls R3 切换→controls：新增请求≤2 且 1200ms 内正文完整（台站低带宽档 512kbps / RTT300ms·1440×900）
- ✅ R3-station-low-tablet-controls R3 切换→controls：新增请求≤2 且 1200ms 内正文完整（台站低带宽档 512kbps / RTT300ms·768×1024）
- ✅ R4-controls-station-low-desktop R4 控件在正文后≤400ms 产生高亮反馈（交互控件台·台站低带宽档 512kbps / RTT300ms·1440×900）
- ✅ R4-controls-station-low-tablet R4 控件在正文后≤400ms 产生高亮反馈（交互控件台·台站低带宽档 512kbps / RTT300ms·768×1024）
- ✅ R5-cls-controls-desktop R5 冷启动 CLS≤0.05 且无窗口表行位移（交互控件台·1440×900）
- ✅ R5-cls-controls-tablet R5 冷启动 CLS≤0.05 且无窗口表行位移（交互控件台·768×1024）
- ✅ R5-sweep-cls-controls-station-mid R5 各带宽档 CLS≤0.05 且无表行位移（交互控件台·台站中档 2Mbps / RTT120ms）
- ✅ R5-sweep-cls-controls-campus-high R5 各带宽档 CLS≤0.05 且无表行位移（交互控件台·市区链路档 10Mbps / RTT40ms）
- ✅ 切换账目 station-low/desktop → controls
- ✅ 切换账目 station-low/tablet → controls
- ✅ 切换账目 station-mid/desktop → controls
- ✅ 切换账目 campus-high/desktop → controls

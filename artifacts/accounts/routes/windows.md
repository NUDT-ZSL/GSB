# 路由账目 · 观测窗口表（/windows）

- 路由 ID：`windows` · 入口形态：首路由内联关键渲染（eager）
- 裁定条件：真实 Chromium 159.0.8154.6 · 最低带宽档 `station-low`（512 kbps / RTT 300 ms）· 桌面 1440×900，并测台站平板 768×1024
- 构建产物：`dist/`（Vite + TypeScript，零运行时第三方依赖）· 审计运行 2026-12-09T17:40:35.083Z
- **逐路由裁定：✅ 放行（PASS）**

## 首屏资源归属与字节分解（该次真实浏览器加载记录）

原始记录：`artifacts/browser-runs/01-primary-windows-station-low-desktop.json` · 截图：`artifacts/screenshots/01-primary-windows-station-low-desktop.png`

| 归属 | 资源 | 类型 | 状态 | 传输字节(CDP) | 原始字节 | 完成相对正文(ms) | 相对文档完成(ms) | 退回/失败 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| 文档 HTML | `windows` | Document | 200 | 1558 | — | — | 339 | 无 |
| 首屏脚本 JS | `index-BzS2EGEt.js` | Script | 200 | 10491 | 34677 | -194.3 | 911.1 | 无 |
| 样式 CSS | `style-C79eEqVd.css` | Stylesheet | 200 | 4516 | 16054 | -263.2 | 842.1 | 无 |
| 目标目录全量资源（延迟） | `targets-full.baseline.json` | Fetch | 200 | 7584 | 55250 | +492.4 | 1597.8 | 无 |
| 图表区脚本（延迟） | `full-chart-Dt3lkUf4.js` | Script | 200 | 1246 | 1469 | +377.7 | 1483.1 | 无 |

**字节分解（浏览器实际下载记录；wire 为 gzip 后传输字节）**

- 文档 HTML：1558 B（1.5 KiB）
- 首屏脚本 + 样式合计：**16253 B（15.9 KiB）**；未压缩原始合计 52200 B（51 KiB）；判定上限 266240 B（260 KiB）
- 数据资源合计：7584 B（归属见上表，不计入脚本样式上限）

## 呈现时序（页面 performance 时钟，ms 自导航起点）

- 首条可读文本 `firstTextAt`：1106 ms
- 首屏可读正文 `readableAt`（≥8 完整行+控件）：**1106 ms**（界限 1800 ms）
- 95% 行覆盖 `coverageAt`（≥23 行）：1106 ms；最终 DOM 行 24
- 图表区脚本完成：1483.7 ms —— 晚于正文：满足 ✅
- 目标目录全量资源完成：1598.4 ms —— 晚于正文：满足 ✅
- 应用生命周期标记：app:module-eval@919；route:windows:mounted@925；feed:embedded@925；feed:done@925；router:navigated@925；app:mount-called@925；selection:change@925；route:windows:rows-complete@986；late:kickoff@1154；catalog:request@1155；selection:change@1375；late:chart-script-loaded@1485；late:chart-mounted@1488；catalog:loaded@1604

## 交互响应与布局位移

- 真实输入交互：目标 `[data-window-chip]:nth(3)` → 选中 `W-024`；点击事件→高亮反馈 2 ms；正文里程碑→反馈 268.9 ms（界限 400 ms）；判定 ✅ 高亮反馈与标记均观测到
- CLS（主指标剔除 hadRecentInput）：**0**（界限 0.05）；layout-shift 事件 1 条；位移源落在 `#window-table` 行位置：**0** 条
- 位移事件位置明细（最多 10 条）：
  - value=0.00012 startTime=1381.9ms inWindowTable=false sources=[span#window-readout.control-readout] hadRecentInput

## 退回/回退触发核对

- 网络失败请求：0；页面 pageerror：0；应用错误标记：0
- 骨架占位残留 visibleSkeleton=false；启动占位 #route-boot 残留=false；正文文本长度=4199
- 本账目由审计探针从真实加载记录生成；任何资源失败或正文未达阈值都会使该路由裁定为“退回”。

## 台站平板视口（768×1024 · station-low）

- readableAt=929.6 ms（≤1800）；coverageAt=929.6；渲染行=24；脚本样式 wire=15.9 KiB；CLS=0；窗口表行位移=0；点击→反馈=1.5 ms。

## 各带宽档同类观测（桌面 1440×900，同一构建产物）

| 档位 | 带宽/RTT | readableAt(ms) | 脚本样式 wire(KiB) | CLS | 表行位移 | 控件反馈(ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| station-low（判定档） | 512kbps/300ms | 1106 | 15.9 | 0 | 0 | 2 |
| station-mid | 台站中档 2Mbps / RTT120ms | 349.2 | 15.9 | 0 | 0 | 1.4 |
| campus-high | 市区链路档 10Mbps / RTT40ms | 144 | 15.9 | 0 | 0 | 1.5 |

## 切换进入本路由（要求3）

- 本路由为首个路由 `/windows`，作为切换起点；其自身的次级切换账目见 `audit-summary.md` 与 ledger。

## 裁定依据明细

- ✅ R1-windows-desktop R1 可读正文≤1.8s 且早于图表脚本/全量目录（观测窗口表·1440×900）
- ✅ R1-windows-tablet R1 可读正文≤1.8s 且早于图表脚本/全量目录（观测窗口表·768×1024）
- ✅ R1-sweep-windows-station-mid R1 各带宽档时序（观测窗口表·台站中档 2Mbps / RTT120ms）
- ✅ R1-sweep-windows-campus-high R1 各带宽档时序（观测窗口表·市区链路档 10Mbps / RTT40ms）
- ✅ R2-bytes-windows R2 首屏脚本+样式传输≤260KB（windows 最低档桌面，CDP 实际下载）
- ✅ R2-bytes-windows R2 脚本+样式传输≤260KB（观测窗口表）
- ✅ R4-windows-station-low-desktop R4 控件在正文后≤400ms 产生高亮反馈（观测窗口表·台站低带宽档 512kbps / RTT300ms·1440×900）
- ✅ R4-windows-station-low-tablet R4 控件在正文后≤400ms 产生高亮反馈（观测窗口表·台站低带宽档 512kbps / RTT300ms·768×1024）
- ✅ R5-cls-windows-desktop R5 冷启动 CLS≤0.05 且无窗口表行位移（观测窗口表·1440×900）
- ✅ R5-cls-windows-tablet R5 冷启动 CLS≤0.05 且无窗口表行位移（观测窗口表·768×1024）
- ✅ R5-sweep-cls-windows-station-mid R5 各带宽档 CLS≤0.05 且无表行位移（观测窗口表·台站中档 2Mbps / RTT120ms）
- ✅ R5-sweep-cls-windows-campus-high R5 各带宽档 CLS≤0.05 且无表行位移（观测窗口表·市区链路档 10Mbps / RTT40ms）

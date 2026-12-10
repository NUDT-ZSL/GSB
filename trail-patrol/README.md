# 步道巡查地图页：同源精简/完整双导出与浏览器验收

本工程为步道巡护队提供同一份 React + TypeScript + Vite 地图页，按 `lite` 与 `full` 两种导出条件构建，并使用 Playwright 驱动本机真实 Chromium，在 1.5 Mbps、150 ms RTT、冷缓存和高/低两类视口下完成功能、字节、交互帧延迟、CLS、离线与三倍规模验收。

## 两套导出

| 构建键 | 命令条件 | 产物目录 | 托管前缀 | 差异 | 选型 |
| --- | --- | --- | --- | --- | --- |
| `lite` | `VITE_EXPORT=lite --mode lite` | `dist-lite/` | `/lite/` | 纯矢量网格地图；首屏仅核心 JS/CSS/React；不发布 137,566 bytes 地形层 | 低配手持终端 |
| `full` | `VITE_EXPORT=full --mode full` | `dist-full/` | `/full/` | 同一功能与数据，首屏额外加载与轨迹视图对齐的高清等高线地形 SVG | 高配巡检平板 |
| `lite-3x` | scale=3 + lite | `dist-lite-3x/` | `/lite-3x/` | 1800 轨迹点、750 照片、270 气候、120 标注 | 三倍稳定性观测 |
| `full-3x` | scale=3 + full | `dist-full-3x/` | `/full-3x/` | 同上，保留完整地形层 | 三倍稳定性观测 |

两套产物都保留：600/1800 个轨迹点全量 Canvas 绘制、40/120 条种子标注、标注新建/编辑与 `localStorage` 持久化、250/750 条设施照片目录、虚拟滚动缩略图和灯箱、90/270 条气候六分面图、Service Worker 外壳缓存与断网重载可读。

## 目录

- `src/App.tsx`：应用外壳、面板切换、标注状态和观测全局状态。
- `src/components/MapCanvas.tsx`：Canvas 轨迹/标注渲染、拖动、Shift 拖动缩放、滚轮缩放、命中选择。
- `src/components/AnnotationPanel.tsx`：路段筛选、搜索、新建和编辑标注。
- `src/components/PhotoPanel.tsx`：照片目录按需加载、虚拟列表、路段筛选和灯箱连续展开。
- `src/components/ClimatePanel.tsx`：气候数据按需加载与内联 SVG 六分面图。
- `src/data/core.ts`：首屏紧凑核心数据归一化。
- `src/data/catalogs.ts`：照片与气候目录的动态导入。
- `scripts/generate-data.mjs`：确定性生成基准/三倍巡护数据和 SVG 照片。
- `scripts/generate-map-art.mjs`：生成完整版地形等高线 SVG。
- `scripts/build-all.mjs`：构建四组产物、Service Worker 清单、哈希矩阵。
- `scripts/serve.mjs`：本地静态服务，带构建响应头和访问日志。
- `scripts/audit.mjs`：Playwright + 真实 Chromium 矩阵验收。
- `scripts/report.mjs`：生成 Markdown/JSON 验收报告与资源账目。
- `../artifacts/trail/`：工作区根目录下的验收证据（报告、台账、样本、截图）。

## 快速运行

```bash
cd /home/liang/feedback/uid42a8691e-default-1271/trail-patrol
npm install --ignore-scripts
npm run verify
```

也可以分步执行：

```bash
npm run generate
npm run typecheck
npm run build:all
npm run audit
npm run report
npm run serve
# 然后访问 http://127.0.0.1:43117/lite/ 或 http://127.0.0.1:43117/full/
```

`npm run audit` 会自行启动 `scripts/serve.mjs`，结束后关闭服务和每个场景的独立 Chromium。若 Chromium 缺少 NSS/NSPR，脚本会注入工程内 `runtime/chromium-libs/usr/lib/x86_64-linux-gnu`。

## 测量口径

- 网络：CDP `Network.emulateNetworkConditions`，`offline:false`、`latency:150`、下载/上传 `187500 B/s`（1.5 Mbps 十进制）。
- 冷缓存：每个场景启动独立 Chromium 和新 BrowserContext；构建前产物重新生成。
- 终端视口：高配 `1280×800` DPR1 非触摸；低配 `390×844` DPR2、触摸、移动 UA。
- 首屏字节：Playwright 实际响应体字节合计；同时记录 Resource Timing `transferSize`。
- 可交互时刻：页面 `window.__TRAIL_STATE__.readyAtMs`，即 React 挂载、Canvas 完成首帧轨迹/标注绘制并注册交互后的 `performance.now()`。
- 帧间隔：真实指针/点击事件携带事件时间戳，页面记录器将每个输入配对到随后 Canvas 绘制完成或面板帧标记；输出 P95、最大值和超阈比例。
- CLS：注入 `PerformanceObserver({type:'layout-shift', buffered:true})`，分别统计首次导航和二次重载整段事件值。
- 资源归属：以浏览器实际请求 URL 和响应记录分类；气候与照片灯箱均为动态 chunk/资源，不在首屏窗口内。

## 验收结果

最新机器可读结论以 `../artifacts/trail/acceptance-report.json` 和 `../artifacts/trail/ACCEPTANCE_REPORT.md` 为准；逐条资源账目见 `../artifacts/trail/RESOURCE_ACCOUNT.md` 与 `../artifacts/trail/resource-account.json`。

当前裁定为：`dist-lite` 装低配手持终端，`dist-full` 装高配巡检平板。两套构建在两类视口和三倍规模下均无必需功能缺失，且满足字节、可交互、P95、最大停顿、超阈比例与 CLS 限制。

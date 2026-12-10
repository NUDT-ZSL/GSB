# 多面板仪器控制页面工程说明

本工程从零构建展厅仪器控制平台的多面板设备页面，并以真实 Chromium 会话完成布展裁决。

## 目录

- `materials/`：本地资料（面板清单、设备配置期望、首屏可见读数区范围、配置指纹）。
- `src/`：Vite + TypeScript 应用。
  - `worker/device-worker.ts`：后台工作线程，IndexedDB 持久化计算结果，内存驻留上限 1，产出/回收可转移缓存对象。
  - `worker-client.ts`：主线程租约状态机，记录所有权、失效时刻与失效后读取。
  - `panels/`：每块面板独立动态分块，首屏只加载初始面板。
  - `telemetry.ts`：有序运行期事件流，审计只信任该事件流与真实 DOM。
- `scripts/`：资料、面板模块、子集字体、发布构建、静态托管脚本。
- `tests/`：Playwright 真实浏览器审计（24 功能场景 + 8 布局运行 + TTI 中位数）。
- `runtime/chromium-libs/`：本地 Chromium 运行所需 nss/nspr 库。
- `artifacts/`：浏览器事件、逐面板裁决、溯源、TTI、CLS、截图与 Markdown 报告。

## 架构如何满足硬指标

- 读数可见：面板进入即向 worker 申请一批 `ArrayBuffer` 缓存对象，取值写入固定 2×2 骨架，弱网下重访走 IndexedDB 缓存，无空白占位。
- 所有权与失效：对象生命周期为 worker → main → worker；离开先在主线程记录失效，再转移回 worker 清零销毁；失效后读取会被记为违规事件（实测为 0）。
- 不重复计算：计算结果以 `panelId@dataVersion` 为键持久化在 IndexedDB，worker 内存最多驻留当前面板一条；重访只产生 `cache_hit`，重算为 0，且非全面板常驻。
- 体积：面板按需分块，首屏仅 app + worker + css + 初始面板块，实测 JS+CSS 约 28 KB（上限 320 KB）。
- 零位移：读数块使用固定网格与预留行高，取值前后矩形一致，读数块位移实测 0 px。

## 复现步骤

```bash
npm install
npm run build         # 资料 -> 面板模块 -> 子集字体 -> Vite 构建 -> release-manifest
PORT=4321 npm run serve

# 真实 Chromium 审计（headless shell 路径与本地库按环境注入）
export PLAYWRIGHT_BROWSERS_PATH=/home/liang/.cache/ms-playwright
export LD_LIBRARY_PATH="$PWD/runtime/chromium-libs/usr/lib/x86_64-linux-gnu:$LD_LIBRARY_PATH"
npm run audit
```

## 矩阵

- 规模：基线 4 面板、三倍 12 面板。
- 网络：平板弱网 1.5 Mbps / 200 ms RTT、常规 40 Mbps / 20 ms RTT（CDP 限速）。
- 视口：平板 1024×768 DPR2、大屏 1600×900 DPR1。
- 顺序：declared、reverse、interleaved 三类往返，共 24 个功能场景。

裁决结论与逐条证据见 `artifacts/acceptance.md`、`artifacts/panel-verdicts.md`、`artifacts/release-provenance.md`。

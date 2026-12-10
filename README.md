# GSB 剖面浏览与图例一致性工作台

面向区域地质调查所编图员的本地静态剖面工作台。工程使用 React 18 + TypeScript + Vite，以确定性内联 SVG 渲染剖面、岩性界线、标注和重复标记，并提供剖面页与图例说明页之间的无重绘往返、多比例尺稳定几何、同名图例资源版本切换和真实 Chromium 指标验收。

## 运行

```bash
npm install
npm run build
PORT=4199 npm run serve
```

打开 `http://127.0.0.1:4199/profile`。

开发模式：

```bash
npm run dev
```

`npm run serve` 托管 `dist/`，实现 SPA 回退、MIME、gzip、ETag/304 和 `/legend/` 同名资源的 `no-cache` 重验证。验收脚本也会自动启动该服务。

## 自动验收

```bash
npm run acceptance
```

该命令先构建，再用本机真实 Chromium（Playwright 1.65.2 / Chromium 159）运行 75 项检查，覆盖：

- 桌面 `1440×900` + 常用带宽；
- 平板 `820×1180` 触控视口 + 受限带宽；
- 单线段、空剖面、重复标记三类资料；
- 剖面 → 图例说明 → 返回剖面的状态与几何保持；
- 10/14 次连续档位切换的 P95、最长等待和 >500 ms 停顿；
- 返回较小档位后的元素级几何偏差；
- v1 → v2 同名图例文件替换、哈希、映射、陈旧符号和往返保持；
- v2 下继续切换空剖面与重复标记，验证三类边界与两版图例的组合一致性；
- 网络字节、重复资源请求、控制台错误和空剖面交互。

带宽模拟参数：常用档为 `latency=20ms`、下行 `4 MiB/s`、上行 `1 MiB/s`；受限档为 `latency=180ms`、下行 `128 KiB/s`、上行 `64 KiB/s`。

结果写入：

- `artifacts/acceptance-report.json`：完整机器可读报告；
- `artifacts/acceptance-summary.md`：场景指标摘要；
- `artifacts/screenshots/`：桌面、平板、空剖面、重复标记和两版图例页截图。

本机若使用随任务环境提供的 Chromium 库，验收脚本会自动使用 `/home/liang/.cache/gsb-browser-libs` 中的运行库；也可用 `CHROME_PATH=/path/to/chrome npm run acceptance` 指定浏览器。

## 最终验收实测

最近一次 `npm run acceptance` 结果为 `75/75 PASS`：

| 场景 | 首屏完整 | 首屏字节 | 返回等待 | 往返新增 | 缩放 P95（点击计时） | >500 ms | 几何偏差 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 桌面常用 / 单线段 | 169 ms | 69.9 KiB | 100 ms | 0 KiB | 96 ms（14 次） | 0 | 0 px |
| 平板受限 / 重复标记 | 1442 ms | 70.2 KiB | 127 ms | 0 KiB | 126 ms（14 次） | 0 | 0 px |
| 桌面常用 / 空剖面 | 203 ms | 69.1 KiB | 100 ms | 0 KiB | 112 ms（10 次） | 0 | 0 px |
| 桌面常用 / 重复标记 | 157 ms | 70.2 KiB | 100 ms | 0 KiB | 105 ms（10 次） | 0 | 0 px |

应用内从状态更新到布局/绘制完成的缩放 P95 约为 `30 ms`。重复标记在最小档的相邻点最小屏幕间距在平板受限档为 `47.9 px`、桌面档为 `60.5 px`；8 条重复发生记录均有独立 DOM 节点和清单行。

这些数值来自当前容器和 CDP 节流配置；阈值判定以 `artifacts/acceptance-report.json` 中的实际记录为准。

## 资料与两版图例

确定性生成器位于 `scripts/generate-assets.mjs`，生成：

- `resources/profiles/single-segment.json`：六层岩性、七条界线、单线段主线和完整标注；
- `resources/profiles/empty-profile.json`：零岩性层、零界线、零标注，但保留图框、坐标和可用图例；
- `resources/profiles/duplicate-marks.json`：与单线段相同的剖面几何，另含 8 条重复/独立标记发生记录；
- `resources/legend-v1/` 与 `resources/legend-v2/`：两套文件名完全相同的图例资源：
  - `legend-map.json`
  - `legend-sheet.svg`
  - `symbols/Qal.svg`、`K.svg`、`J.svg`、`T.svg`、`P.svg`、`G.svg`

v2 替换 `K/J/T` 的编码、名称、颜色、形状和图片内容；`Qal/P/G` 字节保持一致。每个清单包含 `contentId`、版本号和资源 SHA-256。

构建时 `scripts/prepare-assets.mjs` 重新生成资料，并把 v1 复制到 `public/legend` 与 `dist/legend`。模拟部署中的同名文件替换：

```bash
node scripts/switch-legend.mjs v2 --target=dist
```

恢复第一版：

```bash
node scripts/switch-legend.mjs v1 --target=dist
```

验收脚本会在版本场景中自动切换到 v2、重载页面、校验哈希和映射，最后恢复 v1。

## 关键实现

- `src/store.ts`：单一 `WorkbenchController`，用 `useSyncExternalStore` 驱动 React；保存路由、资料 ID、比例尺档位、图例开关和图例 Bundle，并写入 `sessionStorage`。
- `src/App.tsx`：剖面页与图例页始终挂载，仅切换 `display`；离开剖面不卸载 SVG、React 状态和缩放变换，返回时无需重新绘制。
- `src/components/ProfilePage.tsx`：工具栏、数据集切换、五档比例尺、图例开关、SVG 剖面、当前图例面板和逐条标记清单。
- `src/components/LegendPage.tsx`：图例图版、版本横幅、符号条目、资源路径、内容哈希和剖面图层映射表。
- `src/geometry.ts`：固定世界坐标、共享界线点、以图心为锚点的缩放变换、重复标记确定性扇形避让，以及 DOM 几何签名比较。
- `src/store.ts` 的图例加载器：先取 `legend-map.json`，再按清单加载图版和符号；只有全部资源哈希与映射校验完成后才原子提交 Bundle。同步期间不渲染旧符号。
- 图例 SVG 以 Blob URL 提供给 `<img>`，剖面和图例页共享同一个已校验 Bundle；会话级内容缓存按清单哈希复用未变资源。
- `scripts/serve.mjs`：静态产物服务，提供强 ETag、条件 304、gzip、安全路径和 SPA 回退；对 `/legend` 这种与资源目录同名的前端路由也能正确回退到 `index.html`。
- `scripts/acceptance.mjs`：CDP 带宽模拟、网络字节计量、Playwright 交互、几何采样和报告生成。

## 主要测试入口

- 剖面页：`/profile?profile=single-segment|empty-profile|duplicate-marks&scale=0..4&legend=1`
- 图例页：`/legend`
- 关键 testid：
  - `profile-tab-single-segment`、`profile-tab-empty-profile`、`profile-tab-duplicate-marks`
  - `scale-tier-0` … `scale-tier-4`、`zoom-in`、`zoom-out`
  - `legend-toggle`、`legend-resync`
  - `nav-profile`、`nav-legend`、`back-to-profile`
  - `empty-profile-state`
  - `marker-row-<recordNo>`、`marker-list`
  - `legend-item-<key>`、`legend-sheet-image`、`legend-mapping-table`

## 目录

```text
src/                  React 应用、类型、几何与状态控制器
scripts/              资产生成、构建准备、静态服务、版本切换、截图与验收
resources/            三类剖面资料和两版同名图例源资源
public/               构建前静态资源（由 prepare 脚本生成）
dist/                 Vite 构建产物（验收与静态服务使用）
artifacts/            验收报告、摘要、截图和运行日志
```

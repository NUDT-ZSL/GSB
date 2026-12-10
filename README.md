# 地质剖面读图页面 · 真实浏览器发布核验工程

本工作区交付可重复执行的发布核验能力：从同一工程确定性构建剖面图层瓦片、图例条、岩性标注和读图控件，再用本机 Chromium + Playwright 在 `1 Mbps / 200 ms` 网络模拟下观测冷启动、二次访问、版本更新和多种访问顺序，输出逐资源缓存行为、布局偏移、关键可用时刻、内存/耗时和发布裁定。

最新归档一键核验结果：**GO（可以发布），15/15 项检查通过**；`npm run verify` 总耗时 **95.03 s**（浏览器审计 91.75 s），浏览器进程树峰值 **917.4 MiB**。完整报告见 `artifacts/verification/release-report.md`，机器裁定见 `artifacts/verification/release-verdict.json`。

## 结论摘要

| 门槛 | 实测 | 界限 | 结果 |
| --- | ---: | --- | --- |
| 二次访问条件验证资源完整下载 | 0 B，占业务清单 0.00%（清单 32,455 B，20% 上限 6,491 B） | ≤ 20% | 通过 |
| 冷启动/二次访问旧版本陈旧命中 | 0 | 0 | 通过 |
| 更新首次访问旧图例/旧瓦片 | 命中 0、旧 URL 请求 0（6 个被替换资产） | 0 | 通过 |
| 更新关键图例与受影响瓦片最大可用时刻 | 590.5 ms | ≤ 1,200 ms | 通过 |
| 6 会话 ×（1 冷启动 + 5 暖访问）直接命中率 | 74.56%（510/684）；含条件验证可复用率 83.33% | ≥ 70% | 通过 |
| 多会话完整下载字节 max/median | 71,156 / 71,156 B，比值 1.000 | ≤ 1.3 | 通过 |
| 冷启动/二次访问 CLS | 0 / 0 | ≤ 0.05 | 通过 |
| 显示版本一致性 | 冷/暖 `1.0.0`；更新后图层与图例均 `1.1.0` | 一致 | 通过 |
| 完整流程耗时 | 95.03 s（浏览器审计 91.75 s） | ≤ 600 s | 通过 |
| Chromium 进程树峰值 RSS | 917.4 MiB | ≤ 1,024 MiB | 通过 |
| 构建清单与请求对应 | 36/36 文件哈希一致；哈希/缺失/越界异常 0 | 一一对应 | 通过 |
| 顺序翻转与标识冲突 | 4 种顺序无意外翻转；发布策略无冲突；隔离演练可检出冲突 | 可定位 | 通过 |

数字取自最终 `artifacts/verification/audit-results.json` 的 `evaluation.metrics` 与 `evaluation.checks`。

## 快速开始

```bash
npm install
npm run verify
```

`verify` 依次执行 TypeScript 类型检查、单元测试、双版本构建、真实 Chromium 审计和报告生成。也可分步运行：

```bash
npm run typecheck
npm test
npm run build
npm run audit
npm run report

npm run serve -- --root dist/active --port 4173
# 打开 http://127.0.0.1:4173/index.html
```

审计自动注入工作区内的 `runtime/chromium-libs`（NSS/NSPR）和 `runtime/fonts/wqy-microhei.ttc`（中文显示），不要求修改系统依赖。

## 目录与职责

- `src/page/index.html`：固定 header、图例条、工具栏、地图槽位和审计钩子。
- `src/page/styles.css`：固定槽位、4×3 瓦片网格、标注标记和控件样式。
- `src/page/app.ts`：渲染版本徽章、图例、12 个瓦片、24 条标注和读图控件，并暴露就绪时序。
- `scripts/geo-assets.mjs`：确定性生成 PNG 剖面瓦片、SVG 图例和标注 JSON。
- `scripts/build.mjs`：生成 `dist/releases/1.0.0` 与 `1.1.0`、内容哈希文件名、manifest、版本对照和来源证明。
- `scripts/server.mjs`：本地静态服务；哈希资源 `immutable`，入口和清单 `no-cache` + 强 ETag/304。
- `scripts/network-observer.mjs`：CDP 采集缓存命中、304 条件验证、完整下载、字节和时刻。
- `scripts/browser-visit.mjs`：统一 Playwright/Chromium 访问、1 Mbps/200 ms 模拟、CLS、DOM 和截图。
- `scripts/memory-monitor.mjs`：按 Chromium 根 PID 子树每 250 ms 采样 RSS。
- `scripts/evaluate-audit.mjs`：第 1–8 条门槛、顺序翻转分析和 GO/NO-GO 裁定。
- `scripts/report.mjs`：生成 Markdown、CSV 和机器裁定 JSON。
- `scripts/flip-drill.mjs`：隔离的同 URL 版本标识冲突演练与正确对照。
- `artifacts/verification/`：报告、裁定、994 条逐资源台账、内存采样和截图。

## 缓存与版本策略

- 哈希资源使用 `Cache-Control: public, max-age=31536000, immutable`；内容变化即新 URL。
- `/index.html` 与 `/manifest.json` 使用 `no-cache` 和 SHA-256 ETag；二次访问返回 304，不下载表示体。
- `1.1.0` 变更：图例 JSON/SVG、`tile-r0-c0`、`tile-r1-c0`、`tile-r1-c1`、`tile-r1-c2`；`version-diff.json` 记录像素差异和包围盒。
- 8 个未变瓦片、岩性标注、CSS、JS 的 URL 与 SHA-256 跨版本完全相同，更新后直接复用。
- `/index.html` 是稳定 URL 但强制重验证；其更新后 200 属于正常入口刷新，不是不可变资源版本标识冲突。

## 观测分类与台账

- `cache_hit`：浏览器缓存事件或缓存响应，完整下载字节为 0。
- `conditional_revalidation`：CDP extra 状态 304，或“`no-cache` + 仅响应头传输”的归一化 304；完整表示体字节为 0。
- `full_download`：实际 2xx 表示体下载；条件验证后内容变化返回 200 也记为完整下载并保留 `validationOutcome`。

`resource-records.jsonl` 和 `resource-records.csv` 包含资源标识、业务 ID、版本、行为、状态、字节、CDP 传输量、相对/绝对时刻和分类依据。归档约 1.4 MiB，脚本上限 8 MiB；只保存元数据和少量响应头，不保存响应体全文。

## 序列与翻转诊断

- **canonical**：同一缓存上下文执行冷启动 v1 → 二次访问 v1 → 切换 `dist/active` 到 v2 → 更新首次访问。
- **repeat-matrix**：6 个隔离会话，每个执行 1 次冷启动 + 5 次暖访问，防止单次偶然全命中。
- **order-matrix**：canonical、direct-update-after-cold、multi-warm-then-update、update-then-reload 四种顺序。
- **flip-drill**：隔离夹具故意制造“同 URL + immutable + 内容切换”，真实复现旧缓存翻转；同时用 `no-cache + ETag` 对照证明核验器可区分冲突与正常条件验证。

当前发布构建在四种顺序下均无意外翻转；冲突演练证明核验器能指明涉事资源 `/legend/conflict.svg`、顺序 `flip-drill` 和原因 `version_identifier_conflict`。

## 证据入口

- `artifacts/verification/release-report.md`：完整中文发布报告。
- `artifacts/verification/release-verdict.json`：15 项检查和最终裁定。
- `artifacts/verification/audit-results.json`：完整浏览器观测结果。
- `artifacts/verification/resource-records.csv` / `.jsonl`：逐资源台账。
- `artifacts/verification/memory-samples.json`：内存采样。
- `artifacts/verification/screenshots/`：冷启动、暖访问、更新、顺序矩阵和演练截图。
- `artifacts/verification-pipeline.json`：一键流程阶段耗时。
- `dist/version-diff.json` 与 `dist/build-provenance.json`：版本对照和构建来源哈希。

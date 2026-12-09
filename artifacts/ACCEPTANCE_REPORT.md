# 历史地图链接共享专题 · 最终验收报告

## 结论：✅ 可对外共享（APPROVE_SHARE）

验收口径来自当前 TypeScript + Vite/Express 工程构建、本地确定性语料、真实 Chromium/Playwright 会话、性能内存采样与重复运行；不依赖编辑端预览。

## 关键指标

- 核心逐片段归因：2100 条；三层/40%压力场景一致率 100.000%，不一致 0，渲染后越界 0。
- 浏览器矩阵：8 轮（2 视口 × 2 带宽 × 基准/三倍量）；字段 1600 项、偏差 0；点击 1280、失败 0；合法保留率 100.00%。
- 会话安全：授权外主机请求 0；目录落点请求 1280；批次配额违例 0；片段脚本事件 0；页面错误 0。
- 性能/内存：处理倍数 1.8976×（≤2）；三倍量内存增幅弹性 0.0066（≤1.5）。
- 重复稳定性：PASS；3 次同构建浏览器重复均为 release/release/release 档。
- 离线包：PASS；100 片段、80 个安全链接、外请求 0。

## 需求核对

| 检查 | 结果 | 实际值 | 阈值/证据 |
|---|---|---|---|
| R1-hard-attribution | PASS | 一致率 100.000%，不一致 0，渲染后越界 0；编码记录 三层样本 130 | 一致率 ≥99.9%；越界 0；偏差不集中；artifacts/core-attribution-summary.json, artifacts/link-attribution.jsonl, artifacts/core-attribution.md |
| R1-batch-concentration | PASS | 最大单批次不一致 0；逐片段记录 2100 条，均含 sourceBatchId、解码步骤和落点 | 无集中偏差；逐片段可回溯源批次；artifacts/link-attribution.jsonl, artifacts/batch-rollback-plan.json |
| R2-browser-presentation | PASS | 字段检查 1600/1600 一致；合法保留 1280/1280（100.00%）；点击 1280/1280 落地相符 | 合法保留率 ≥98%；不得转义/删目标/整段丢弃；artifacts/browser-field-checks.jsonl, artifacts/browser-clicks.jsonl, artifacts/browser-audit.md, artifacts/screenshots/ |
| R3-session-safety | PASS | 站外请求 0；目录核验请求 1280；配额违例 0；片段脚本事件 0；页面错误 0；离线外请求 0 | 外主机请求 0；每批目录请求 ≤ 声明链接数；片段脚本事件 0；artifacts/browser-requests.jsonl, artifacts/browser-rounds.jsonl, artifacts/browser-audit.json |
| R4-processing-time | PASS | 池化中位数 0.223441ms vs 基线 0.117749ms = 1.8976×；逐轮中位倍数 1.9124× | ≤2×；artifacts/benchmark.json, artifacts/benchmark.md |
| R4-memory-scale | PASS | 基准峰值 976.37MB；三倍峰值 989.19MB；内存增幅 1.31%；弹性 0.0066 | 内存增幅/片段量增幅 ≤1.5；artifacts/benchmark.json, artifacts/benchmark.md |
| R5-repeat-stability | PASS | 核心哈希稳定=true；处理分档 within-2x=within-2x；3 次浏览器重复放行档=release/release/release | 越界数/保留率/外请求/耗时档不跨越放行界限；artifacts/repeat-check.json, artifacts/repeat-check.md |
| R6-batch-rollback | PASS | 生成 10 个来源批次计划；每个批次均有明确 release/quarantine 计数与可退回片段 ID | 可只退回归属明确批次；artifacts/batch-rollback-plan.json, artifacts/link-attribution.jsonl |
| R7-real-build-session | PASS | build=gsb-map-c9ae16a79e906f67；entry=/assets/index-BatgVaSC.js；会话请求中观察到入口 bundle=true；Chromium=159.0.8154.6；托管=express http://127.0.0.1:44770 | 会话来自真实浏览器且页面确为当前工程构建；artifacts/build-manifest.json, dist/app/BUILD_MANIFEST.json, artifacts/browser-audit.json, artifacts/browser-requests.jsonl |
| R8-matrix-context | PASS | 覆盖 desktop-1440x900/mobile-390x844 × broadband/weak × base/triple 共 8 轮 | 档位完整可重现；data/matrix.json, artifacts/browser-rounds.jsonl, artifacts/browser-audit.md, artifacts/screenshots/ |
| R9-before-after-comparison | PASS | 对照记录 100；合法保留 80 条字段/文本完整；异常隔离 20 条均显示 link-quarantine 替换范围 | 特殊字符与嵌套标记完整；异常替换不与合法保留混淆；artifacts/sanitization-comparison.jsonl, artifacts/sanitization-comparison.html, dist/app/sanitization-comparison.html |

## 复现命令

```bash
npm install
npm run verify
```

分步证据：`npm run generate`、`npm run core`、`npm run build`、`npm run audit`、`npm run bench`、`npm run repeat`、`npm run report`、`npm run acceptance`。

## 证据索引

- `artifacts/verdict.json`：机器可读放行结论与逐项检查。
- `artifacts/link-attribution.jsonl`：每条链接的多层解码轨迹、最终协议/主机/路径、落点层与来源批次。
- `artifacts/browser-audit.json` / `browser-rounds.jsonl` / `browser-requests.jsonl` / `browser-clicks.jsonl` / `browser-field-checks.jsonl`：真实会话记录。
- `artifacts/screenshots/`：八档视口/带宽/规模截图。
- `artifacts/sanitization-comparison.html` 与 `.jsonl`：净化前后对照。
- `artifacts/batch-rollback-plan.json`：按 10 个来源批次的退回计划。
- `artifacts/benchmark.md`、`artifacts/repeat-check.md`、`artifacts/core-attribution.md`：专项报告。
- `dist/app/`：当前 Vite 构建与 Express 静态托管产物；`dist/offline-package/` 与 `artifacts/map-topic-offline-package.tar.gz`：离线分发包。


# 无障碍内容发布台

本工程把结构化图文稿件渲染为静态发布页，并用 Playwright 驱动的真实 Chromium 在平板/常规两档视口、受限/宽带两档带宽下完成同轮审核。审核通过后才把页面保留在对外托管目录。

## 快速开始

```bash
npm install
npm run setup
npm run build
npm run audit
npm run publish
```

`npm run setup` 会安装 Playwright Chromium。若系统缺少 NSS 运行库且无法使用 `sudo`，`scripts/setup-runtime.ts` 会把 `libnss3`/`libnspr4` 以无 root 方式解包到 `runtime/chromium-libs`，审核进程通过受控 `LD_LIBRARY_PATH` 使用它。

常用命令：

- `npm run build`：Vite 构建静态资产并生成全部候选页、`dist/publish-manifest.json`。
- `npm run audit`：四档配置真实 Chromium 审核，写入 `artifacts/audit-report.json` 与观测归档。
- `npm run publish`：构建、审核、账本幂等裁决、隔离退回页并生成最终对外产物。
- `npm run recheck -- --archive artifacts/observations/latest.json`：另一终端按归档重新构建并逐字段复跑。
- `npm run scale`：把稿件扩至三倍，检查四项结论与时间/内存次线性增长。
- `npm test`：构建后执行单元测试和真实 Chromium 集成测试。

## 处理链路

1. `src/manuscripts.ts` 定义合规稿与对抗稿的同一结构化模型。
2. `src/canonical.ts`、`src/batch.ts` 做稳定序列化、内容摘要、乱序排序、精确重复折叠和批次上限控制。
3. `src/render.ts` 只按结构化字段渲染，不直插原始 HTML；所有文本、属性与 URL 均转义或规范化。页面不包含 JavaScript，CSP 固定为 `script-src 'none'`，图片使用内联 `data:` SVG。
4. Vite 以 `sourcemap: false` 构建；构建后再次删除 `.map` 并扫描 `sourceMappingURL`、`sourcesContent`、源码路径与开发配置标识。
5. Playwright 打开静态托管目录中的当前构建页，通过 CDP `Accessibility.getFullAXTree` 读取标题、图片、按钮与列表的真实无障碍树。
6. 内部锚点真实点击并检查 hash、目标元素可见位置；外部来源链接用浏览器解析后的绝对目标与声明值逐条比对，审核不主动发起外部导航，避免把审核流量误记为稿件外联。
7. 浏览器请求监听区分同源与外部主机；脚本面由 DOM 可执行元素、内联事件、`javascript:` URL 和 CSP 共同判定。
8. 每稿按五类依据生成记录，再用有界账本决定首次发布/重复抑制/退回锁定。

## 五类逐稿依据

- `a11y-name`：替代文字不可读或自制控件名称空白/不符。
- `structure`：标题级别或多级列表层级、条目、顺序不符。
- `link-target`：内部锚点失靶或外部来源目标不符。
- `adversarial`：对抗标记、脚本执行面或外部主机请求；对抗稿即使浏览器执行/外联为零也会隔离。
- `artifact-leak`：调试映射、源码路径、开发配置泄漏或构建清单/页面哈希不一致。

每稿最多保留 12 条依据；每批最多 256 稿，记录总上限为 `256 × 12 = 3072`。超出部分计入 `findingsTruncated`/`capReached`，不会突破上限。

## 资源口径

- `auditWallMs`：从启动 Chromium 到关闭会话的受控审核墙钟。
- `baselineWallMs`：同轮、同页、同四档配置下仅完成 `page.goto(..., waitUntil: "load")` 的页面加载墙钟之和。
- `wallRatio = auditWallMs / baselineWallMs`，硬上限为 `2`。
- `peakBrowserRssMiB`：Chromium 主进程及其子进程的非基线 RSS 峰值，硬上限为 `1536 MiB`。
- 误退率以合规稿总数为分母，硬上限为 `2%`。

当前实测（12 稿、48 个浏览器会话）：误退率 `0`，墙钟比约 `1.3`，峰值内存约 `0.6 GiB`，对抗稿四档均为脚本执行面 `0`、外部请求 `0`。三倍回归中 36 稿、144 个会话全部结论成立，时间增长低于 3 倍、内存增长远低于 3 倍。

## 产物与复核

`dist` 只保留审核通过页面、CSS、首页与最终清单，不包含 `.map`、JavaScript 或源码路径。审核时浏览器实际请求的是本地静态托管的当前 `dist/p/` 页面；归档同时记录页面 SHA-256、清单 SHA-256 与页面内的构建标识，三者一致才记为 `provenanceMatched=true`。

观测归档位于 `artifacts/observations/`：

- 最多保留 5 个构建归档，总量不超过 4 MiB。
- 每个归档覆盖所有稿件 × 四档视口/带宽会话。
- `latest.json` 是指向最新构建归档的相对符号链接。
- `npm run recheck` 会确定性重建同一构建，并通过真实 Chromium 复跑归档中的 48 个会话；比较名称、结构、链接、脚本面、外联计数、页面哈希与 provenance，忽略仅随时间变化的耗时字段。

## 幂等与发布裁决

- 精确重复稿按 `稿件 ID + 内容摘要` 折叠；乱序输入先按 ID、摘要稳定排序。
- 账本 `artifacts/ledger.json` 以相同键记录处置状态，最多 512 项。
- 已发布稿再次提交时 `newlyPublishedCount=0`，只增加重复抑制计数。
- 已退回稿在内容摘要不变时不会被提升为可发布；修复后内容摘要变化才按新稿重新审核。
- 对抗稿或失败稿单独退回，不阻断其余合规稿按批发布；最终对外清单只含 `publish` 条目。

## 主要报告

- `artifacts/build-summary.json`：构建 ID、页面数量、产物扫描结果。
- `artifacts/audit-report.json`：逐稿裁决、五类依据、四档会话证据、资源指标。
- `artifacts/publish-report.json`：最终对外裁决、发布/退回计数、幂等统计。
- `artifacts/scale-report.json`：三倍规模四项结论与增长比。
- `artifacts/recheck-report.json`：归档复跑匹配结果与差异字段。

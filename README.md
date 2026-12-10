# 林缘图鉴：片段准入与真实浏览器验收

自然观察协作网络的物种详情页。站点脚本按固定全局名读取识别键、图例容器、离线资料入口、检索表单与物种图库；协作片段在拼入前逐条检查是否能用同名标识覆盖这些对象。

## 运行

```bash
npm install
npx playwright install chromium   # 首次运行，若 Chromium 尚未安装
npm test                          # 构建 + 同一产物上的 Chromium 验收
npm run serve                     # http://127.0.0.1:4173
```

`npm test` 会先完成 TypeScript 检查和 Vite 构建，计算产物指纹，再在随机本地端口启动静态服务并执行全部浏览器验收。验收通过才退出 0。

如 Chromium 缺少系统运行库，可先由系统管理员安装 Playwright 的依赖；本仓库的验收脚本也会在检测到 `.tools/browser-libs/...` 时自动加入 `LD_LIBRARY_PATH`。

## 站点与输入

- `data/site-contract.json`：站点依赖的固定全局名、期望类型和质量约束。
- `data/corpus.json`：本轮 44 条协作说明片段，包含空片段、纯文本、站内链接、大小写变体、无关 `id/name`、同名控件、同名锚点、未闭合属性变体、SVG 嵌套和多名称组合。
- `src/fragment-policy.ts`：确定性初判、来源位置证据和无害化。
- `src/main.ts`：详情页与四项关键交互。
- `src/lab.ts`：仅内部使用的原始片段注入台，用 Chromium 读取窗口全局属性。
- `src/audit.ts`：逐片段审计视图。

站点始终按以下固定全局名读取，不随片段或判定结果改名：

| 全局名 | 期望类型 | 用途 |
| --- | --- | --- |
| `speciesIdentificationKey` | `HTMLUListElement` | 识别键 |
| `speciesLegend` | `HTMLDivElement` | 图例滚动容器 |
| `offlineMaterialEntry` | `HTMLAnchorElement` | 离线资料入口 |
| `speciesSearchForm` | `HTMLFormElement` | 物种检索 |
| `speciesGallery` | `HTMLImageElement` | 物种图库 |

## 判定模型

初判与 Chromium 实际命名规则对齐：

- 任意元素上的精确 `id` 可成为窗口命名属性；若与站点名称相同，判为碰撞。
- `name` 仅在 `form`、`img`、`object`、`embed`、`iframe` 等能形成窗口命名属性的元素上判为碰撞。
- 表单控件与普通锚点的 `name` 不会形成窗口全局属性，因此不判碰撞；拼入时仍移除惰性 `id/name`，记为安全降级。
- 大小写变体按 JavaScript 全局名精确区分，不误判为覆盖。
- 同一名称出现多次、深层嵌套、SVG 内嵌和未加引号属性均按浏览器解析结果检查。
- 所有片段均独立处理；空片段和纯文本不会中止批次。

碰撞片段整条退回并记录类别、标签、嵌套深度、祖先路径、行列位置、字符偏移和原文摘录。可拼入片段会移除全部 `id/name`、事件属性、活动节点与不可信 URL；不会禁用页面脚本，也不会移除站点交互控件。

## 当前验收结果

同一构建、同一 44 条语料下：

- 直接拼入 26 条，安全降级 11 条，退回 7 条；三项之和为 44。
- 7 条退回全部在真实浏览器中形成覆盖，误判退回 0 条。
- 合法片段四项交互 `148 / 148` 一致，保持率 100%，阈值 98%。
- 碰撞批次对五个站点对象的类型与取值均与无片段基线完全一致，碰撞改写交互项为 0。
- 门店宽带冷缓存首屏约 244 ms；移动弱网 1.2 Mbps + 220 ms 延迟首屏约 1.37 s；两档均可见 10 条物种。
- 连续处理 300 条片段 p95 约 0.3 ms，阈值 120 ms。

最终数字以构建后生成的 `/evidence/session-report.json` 为准。

## 证据与范围

浏览器验收生成：

- `/evidence/session-report.json`：本轮逐条裁定、真实全局读取、交互结果、网络和时延摘要。
- `/evidence/build.json`：覆盖当前 `dist` 内容的 SHA-256 构建指纹及语料/契约哈希。
- `/evidence/artifact-manifest.json`：公开与仅内部路径的唯一归属。
- `/audit.html`：可审核回看的逐片段视图。
- `/internal/lab.html`：仅内部注入台，不承载业务页面。

每条裁定在报告中定位为 `/evidence/session-report.json#/verdicts/<index>`，并在审计页对应 `#fragment-<id>` 锚点。`npm test` 以单文件覆盖式留档，保留片段最多 96 条、单片段证据最多 12 条，不累积历史轮次。

## 产物

`npm run build` 输出到 `dist/`。其中包含：

- 三个 HTML 入口：详情页、审计页、内部注入台。
- 按内容哈希命名的 JS/CSS。
- 本轮语料和名称契约副本。
- 离线资料与本地中文字体。

字体为 Noto Sans CJK SC 的当前页面字符子集，许可见 `public/fonts/OFL.txt`。

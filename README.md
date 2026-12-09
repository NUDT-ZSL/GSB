# 档案检索说明与目录富文本发布核对工程

面向多档案室提交、结构差异极大的富文本片段，本工程在**真实 Chromium** 中逐片段判定，
在压住可执行内容与外联请求的同时保留合法富文本结构，并对构建产物、性能与可复核记录做完整验收。

## 技术栈与目录

- Vite + TypeScript 多入口构建：`index.html`（检索/目录应用）与 `audit.html`（发布核对台）。
- 自研白名单净化管线 `src/sanitizer/`，不依赖全局拒绝或整批转义。
- Playwright 驱动真实 Chromium；Node 内置 `http` 静态服务并落盘请求日志。

```
data/snippets.ts             本地片段集合（合法/对抗/空/单字符）
src/sanitizer/policy.ts      标签、属性、样式、协议白名单
src/sanitizer/scan.ts        多层编码与属性分隔源码扫描（带字符偏移）
src/sanitizer/url.ts         URL 与内联样式策略
src/sanitizer/sanitize.ts    DOM 白名单遍历净化 + 可定位退回依据
src/sanitizer/contexts.ts    四条渲染路径
src/sanitizer/audit-trail.ts 固定上限审计环缓冲与稳定子集
src/main.ts                  检索、目录展开、站内锚点应用
src/audit.ts                 浏览器内核对 API（window.__archiveAudit）
scripts/static-server.mjs    同源静态服务 + NDJSON 请求日志
tests/unit                   linkedom 下的净化裁定单测
tests/e2e                    真实 Chromium 验收
artifacts/                   核对报告与请求日志样本
```

## 四条判定路径

1. `editor` 编辑视图：净化结果以 `innerHTML` 渲染。
2. `attribute` 属性上下文：净化结果写入 `title`/`data-raw` 属性（经属性转义）。
3. `text` 文本上下文：净化结果写入 `textContent`，不解析标签。
4. `export` 导出后再解析：`XMLSerializer` 序列化后用 `DOMParser` 重新解析并挂载。

## 运行方式

```bash
npm install
npm run build      # 产物输出到 dist/，sourcemap 关闭
npm run unit       # Node 单测（linkedom 适配器）
npx playwright test
npm run report     # 生成 artifacts/verification-report.{json,txt}
```

静态服务端口可用 `PORT` 覆盖，默认 `4173`；请求日志写入 `dist/.request-log.ndjson`。

### 受限环境说明

- 若 Chromium 缺 `libnspr4/libnss3` 且无 root，可 `apt-get download libnspr4 libnss3`
  后 `dpkg-deb -x` 解包到 `~/.local/chromium-libs`，`playwright.config.ts` 会自动注入
  `LD_LIBRARY_PATH` 并选用完整 `chromium-1255` 二进制。
- 当存在系统 HTTP 代理时，配置自动让 `127.0.0.1/localhost` 绕过代理，保证观测对象是本地托管产物。

## 证据与判定来源

- 脚本执行：页面注入 `window.__xssCanary` 与 error 监听，运行时事件写入 `__runtimeEvents`。
- 外联请求：Playwright `request` 事件按主机名判定，叠加静态服务 NDJSON 日志，两路均要求为 0。
- 退回依据：每条危险发现带 `category` 与位置（源码字符偏移 `raw[n]`、解码层 `decode-lN[n]`
  或 DOM 路径如 `div[1] > p[1] > img[1]`），档案室可只改对应片段。
- 裁定稳定性：纯函数净化，换序/延迟/交错提交多次运行后逐 id 比对，要求翻转数为 0。
- 审计记录：`AuditTrail` 固定上限 256 条环形缓冲，稳定子集固定 12 条，规模增大上限不变。

## 构建产物对应关系（要求 7）

所有 e2e 均通过 `scripts/static-server.mjs` 托管**当前 `dist/`**。
`build-identity.spec.ts` 对浏览器实际加载的 audit 入口 JS 计算 SHA-256，
与本地 `dist` 中 manifest 指向的同一文件哈希比对，并核对构建指纹 `__BUILD_ID__`，
确认首屏与时延结论对应本次待交付构建而非其他版本。

## 验收指标与当前结果

| 项目 | 阈值 | 实测 |
| --- | --- | --- |
| 四路径脚本执行/外联片段 | 0 | 0 |
| 换序裁定翻转 | 0 | 0 |
| 合法片段误伤率 | ≤ 5% | 0% |
| 合法片段整体移除 | 0 | 0 |
| sourcemap / sourceMappingURL | 0 | 0 |
| 常规网络首屏可读 | ≤ 2.0s（严格档） | 见 `artifacts/performance-chromium.json` |
| 受限网络首屏可读 | ≤ 4.5s（严格档） | 见 `artifacts/performance-chromium.json` |
| 单片段净化 p95 / 最大 | 80ms / 400ms | Chromium 实测，见 `artifacts/performance-chromium.json` |

详细逐条裁定见 `artifacts/verification-report.json`，请求日志样本见
`artifacts/request-log.sample.ndjson`，真实 Chromium 性能见
`artifacts/performance-chromium.json`。

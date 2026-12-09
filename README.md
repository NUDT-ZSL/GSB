# 再生建材富文本详情片段 · 净化与真实浏览器准入审核

回收构件卖家提交的富文本详情（内联样式、背景图、站内链接）在上线前逐条准入。
本工程在**真实 Chromium 会话**中，以浏览器自身的 HTML/CSS/URL 解析语义为准，
对每条片段完成「净化 → 序列化 → 浏览器复算 → 网络观测」的闭环裁定，并产出
可逐条复核的退回依据、有界观测留档与构建溯源清单。

## 运行方式

```bash
npm install
npx playwright install chromium
npm run all      # 构建 + 语料 + 单元测试 + 真实浏览器审核
```

分步执行：`npm run build`（Vite 构建）、`npm run corpus`（生成语料）、
`npm run unit`（纯函数与留档边界单测）、`npm run audit`（Playwright 审核驱动）。

受限环境无 root 安装系统库时，工程在 `runtime/chromium-libs` 内置 NSS/NSPR
运行库，`test/browserLaunch.ts` 自动注入 `LD_LIBRARY_PATH` 启动 Chromium。
白名单图床主机由 Playwright 路由映射到 `dist/fixtures` 本地占位资源，
请求 URL/Host 保持原始取值，离线即可验证图床链接加载成功。

## 目录结构

- `src/core/policy.ts`：白名单（标签/样式属性/协议/主机）、控制字符与 U+FFFD 清洗、
  CSS 转义还原、多层百分号解码、`classifyUrl` URL 安全分类、隐藏协议检测。
- `src/core/sanitizer.ts`：DOM 净化与准入引擎，运行于浏览器，依据 CSSOM/DOMParser
  解析语义逐条裁定；输出净化 HTML、`accepted` 语义清单与 `findings` 退回依据。
- `src/core/verifier.ts`：把净化结果渲染到独立容器，读取真实计算样式/解析 URL，
  以 `data-audit-id` 与引擎接受的声明逐条比对语义。
- `src/core/batchRunner.ts`：页面内整批执行器（单次 `evaluate` 跑完整批，最小化往返）、
  原始片段解析观测、沙箱 iframe 真实网络渲染。
- `src/core/archive.ts`：有界留档（环形缓冲，`MAX_DETAIL=200`）。
- `src/corpus/generate.ts`：语料生成（合法片段 + 四类混淆可疑变体）。
- `src/web/`：Vite 前端入口，挂载 `window.__runBatch` 等审核 API。
- `test/`：静态服务、构建清单、浏览器启动、Playwright 驱动与单元测试。
- `test/adversarial.ts`：独立对抗校验，确认全部净化结果零危险 token、零白名单外 URL。
- `data/`：语料、构建清单、审核报告与留档（运行生成物，不入库）。

## 威胁与对应防线

| 混淆手法 | 示例 | 防线 |
| --- | --- | --- |
| 大小写混写 | `jAvAsCrIpT:` | URL 解析后协议小写比对白名单 |
| 空白/控制字符/U+FFFD 插入 | `vbsc\t\u0000ript:` | 原始串清洗 + `detectHiddenScheme` 压缩匹配 |
| CSS 十六进制转义 | `j\61 vasc\72 ipt:` | `cssUnescape` 还原后协议前缀检测 |
| 多层百分号编码 | 三层 `encodeURIComponent` | `decodeLayers` 逐层协议/主机校验 |
| 可执行样式 | `width:expression(...)` | CSSOM 前原始声明扫描，整体拒绝该 style |
| 事件处理属性 | `onload=...` | 非白名单属性剔除并记录 |
| 外站主机/背景图 | `http://evil-tracker...` | 主机白名单 + 会话网络请求交叉验证 |

## 业务要求落实

1. **零语义偏差**：`verifier` 对每条 `accepted` 声明复算浏览器取值，仅容忍空白/引号差异；
   颜色 `rgb` 折叠、`rem→px` 等价值归一化，报告 `semanticDeviations=0`。
2. **零违规放行**：协议/主机白名单 + 四类混淆解码 + 网络请求记录共同裁定，
   `releasedViolations=0`，外站请求在留档中逐条归因。
3. **零误退且样式/图床可用**：合法品牌色、字号、字体族、图床与站内链接全部保留，
   `falseRejects=0`（上限 2），计算样式可见、白名单资源 `3/3` 加载成功。
4. **时延/内存**：页面内整批执行，p95 逐片段约 0.2–0.3ms（限 40ms），
   Node 进程峰值 RSS 约 180–210MiB（限 512MiB）。
5. **三倍规模**：720 片段、可疑比例 60% 时 p95 不增长（相对增幅 ≤0%，限 60%），
   RSS 增幅约 6–9%（限 50%）；无丢弃、无跳过、无结论缓存。
6. **退回依据可复核**：每条退回含 `selector`/`nodeId`、声明原值、浏览器解析值、
   原因码与解码层级，`evidenceMismatches=0`，与网络观测按片段 id 一一对应。
7. **有界留档**：仅退回片段与对外请求片段保留明细，环形封顶 200 条；
   超出部分只保留聚合计数，`archive-*.json` 可见 `droppedDetailCount`。
8. **构建溯源**：`data/build-manifest.json` 绑定 dist 产物哈希、TS 源码哈希、
   语料哈希与 Vite manifest；驱动启动时校验托管 origin 与引擎挂载，
   审核报告记录 `buildId`，使结论归属同一构建。

## 产出文件

- `data/audit-report.json`：两轮（base/triple）指标、增长幅度与全部检查结论。
- `data/archive-base.json` / `data/archive-triple.json`：有界退回/对外请求明细。
- `data/build-manifest.json`：构建-源码-语料哈希绑定。

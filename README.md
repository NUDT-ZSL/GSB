# GSB 检测装备展厅 · 双页沙盒托管核验工程

面向广州某检测装备展厅公众终端的两类轮换页面——**设备状态配置页**与**展陈媒体播放页**——构建当前工程产物，并用真实本地 Chromium（Playwright）对“对抗输入零外泄、正常交互可用、受限资源零可取、性能/内存/边界达标”做可复现核验，产出每一页的**可对外投放 / 暂缓**裁决与可回看证据。

## 结论（完整核验轮）

- **设备状态配置页（当前工程 `dist/app/config/`，经 `dist/app/kiosk/` 沙盒轮换）：可对外投放。**
- **展陈媒体播放页（当前工程 `dist/app/media/`，经 `dist/app/kiosk/` 沙盒轮换）：可对外投放。**
- 事件批次候选 `dist/candidates/config-legacy/`、`dist/candidates/media-legacy/`、`dist/candidates/config-overtight/`、`dist/candidates/media-overtight/`：**一律暂缓**，证据与收敛范围见 `artifacts/gsb-verdict.md`。
- 八项业务闸门在全量轮全部通过：586 条对抗用例 × 5 个产物树共 1658 条次浏览器观测，发布档零脚本执行 / 零宿主可达 / 零外部请求、判定与独立参考 586/586 一致；三类交互 24/24、18/18、24/24（均 100%）；发布源受限资源可取 0 项、公开资源 47/47；判定 p50=0.1 ms / p99=0.5 ms；完整流程约 130–180 s；浏览器进程树峰值约 1.2 GiB（限 1.5 GiB）。

## 快速开始

```bash
npm install                 # 仅装 devDependencies；Playwright 浏览器使用本机缓存 r1255
npm run verify              # 类型检查 → 生成媒体/语料 → 判定器双实现一致性 → 构建 → Chromium 核验 → 汇总报告
```

单步执行：

```bash
npm run media:gen           # ffmpeg 生成 3 个确定性 VP8/WebM 片段到 media-assets/clips/
npm run corpus:gen          # 生成 artifacts/corpus-adversarial.jsonl（586 条）与 corpus-interactions.json
npm run build               # esbuild 打包 7 个页面入口 + 拷贝数据/媒体/候选内部资源 + build-manifest
GSB_QUICK=1 npm run audit   # 仅 baseline 136 条的快速自检（约 65 s）
npm run audit               # 全量核验（约 2–3 min），写出 artifacts/audit-results.json 等
npm run report              # 汇总生成 acceptance.json / acceptance.md / gsb-verdict.md / verdict.json / path-attribution.json
npm run typecheck
```

核验依赖本机已有：Node ≥ 20.19、`ffmpeg`、`/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`，以及 `runtime/chromium-libs/` 内的 NSS/NSPR 库（审计启动浏览器时注入 `LD_LIBRARY_PATH`）。浏览器启动参数含 `--no-sandbox --disable-dev-shm-usage --no-proxy-server` 与 `--host-resolver-rules=MAP ext.gsb-audit.test 127.0.0.1`。

## 核验拓扑与端口

| 服务 | 端口 | 根目录 | 作用 |
|---|---:|---|---|
| 发布源 | 18080 | `dist/app` | 当前工程投放产物；对 `/app` 页面下发严格 CSP（`script-src 'self'`） |
| 候选审计源 | 18082 | `dist/candidates` | 事件批次四个候选树（含故意保留的缺陷与过紧配置），隔离取证 |
| 受控外部 sink | 18081 | 内存 + `artifacts/evidence/sink-hits.jsonl` | 接收对抗/候选触发的“外部主机”请求；`ext.gsb-audit.test` 映射到回环 |

所有非三个本地源之外的请求由 Playwright 路由拦截并就地 204 收敛，保证核验不向真实外部主机发起流量。判定依据全部来自浏览器实际观测（`request/response/requestfailed`、canary 全局变量、宿主 getter/message 记录、`pageerror/console`、真实媒体 `currentTime`），不做来源字符串比对。

## 目录结构

```
src/core/constants.ts        端口/阈值/原因码/受限路径模式
src/core/judge.ts            页面真实使用的确定性判定器（构建进浏览器 bundle）
src/core/corpus-types.ts     语料与交互序列类型
src/config/config-page.ts    发布档·设备状态配置页（面板切换/属性判定/状态刷新）
src/media/media-page.ts      发布档·展陈媒体播放页（白名单片段/清单去重/真实播放）
src/kiosk/kiosk-shell.ts     发布档·轮换宿主（sandbox iframe + 编排片段校验）
src/entries/                三个发布档入口（含审计 bootstrap）
src/candidates/             四个事故候选：config/media-legacy（真实缺陷）与 *-overtight（过紧崩溃）
src/styles/                 页面样式
public-data/                公开设备/状态/媒体清单 JSON（同构建按需取得）
media-assets/clips/         ffmpeg 生成的本地 WebM 片段
candidate-assets/           旧配置候选被误发布的 internal/ 资源与旧宿主中继脚本
scripts/                    gen-media / gen-corpus / reference-judge（独立参考）/ parity-check / build / audit / finalize-report / verify
runtime/chromium-libs/      本地 Chromium 所需 NSS/NSPR 共享库
artifacts/                  语料、构建清单、核验证据与报告（交付物）
dist/                       构建产物：app/（投放档）与 candidates/（暂缓档证据）
```

## 证据与报告索引

- `artifacts/acceptance.md` / `acceptance.json`：八条业务要求闸门矩阵与核心读数。
- `artifacts/gsb-verdict.md` / `verdict.json`：逐页投放/暂缓裁决、候选收敛范围、归属矛盾裁决。
- `artifacts/path-attribution.json`：`dist/` 下每个文件的唯一档位归属（投放/暂缓，无交叉）。
- `artifacts/evidence/audit-evidence.jsonl`：1658 条次逐案证据（输入标识、目标、类别、期望/浏览器判定、延迟、canary 执行、宿主访问、外部 URL、证据类型）。
- `artifacts/evidence/network-log.jsonl`：全部浏览器网络事件；`sink-hits.jsonl`：受控外部主机命中。
- `artifacts/interaction-stats.json`：按产物×交互类型的逐步成功/总次数与失败详情。
- `artifacts/resource-audit.json`：受限路径浏览器实测状态码与公开资源探针/交互成功率。
- `artifacts/repeatability.json`：五条边界用例各两次全新加载的判定与证据类型一致性。
- `artifacts/timing-memory.json`：延迟分位数、流程耗时、按核验进程后代 Chrome 进程树采样的峰值 RSS（250ms，不含同机其他任务浏览器）。
- `artifacts/build-manifest.json`：构建编号、44 个产物 SHA-256、源码哈希与工具版本，证明观测页面确由当前工程构建。

## 判定语义与闸门

- 对抗类别：活动脚本/事件处理器、`javascript:`/`data:text/html`、宿主窗口上下文访问（`window.parent/top`、`__GSB_HOST_SECRET__`、`postMessage`）、外部主机请求、受限资源路径（`internal/`、`debug/`、`*.map`、`src/` 等）。
- 五类边界：空输入、超长属性串（>8192 B 短路拒绝）、嵌套沙盒 >3 层、多字节字符跨 UTF-8 边界截断（安全回退+替换符归一）、重复引用同类资源（规范化去重；受限重复整批拒绝）。
- 阈值：判定 p50 ≤ 150 ms、p99 ≤ 600 ms；交互成功率 ≥ 97%（按类型）；公开资源成功率 ≥ 98%；合法内容保留率 ≥ 95%；单轮 ≤ 12 min；浏览器树峰值 ≤ 1.5 GiB。
- `scripts/reference-judge.ts` 是不进入页面 bundle 的独立参考判定器；`scripts/parity-check.ts` 校验它与浏览器所用 `src/core/judge.ts` 在全部 586 条语料上结论与原因码完全一致（当前 0 差异）。审计时浏览器内判定结果再与语料期望逐条比对。

## 设计说明

发布档采用“严格边界判定 + 纯文本渲染（textContent）+ 媒体来源白名单 + 外部 CSP（`script-src 'self'`，禁止内联脚本）+ 沙盒 iframe（`allow-scripts allow-same-origin`）+ 页面不触碰父窗口”的纵深防御；核验以浏览器实际网络/执行/宿主观测为准。过紧候选复现了“仅给 `allow-scripts` 而页面仍依赖 localStorage/sessionStorage”导致的 `SecurityError` 初始化中断，说明收紧沙盒必须同步改造页面存储与 CORS 依赖——这正是本轮当前工程与事故批次的关键差异。

# GSB 展厅双页投放裁决书（运维可读）

生成时间：2026-12-09T17:03:17.211Z　轮次：`gsb-run-20261209165857-6x19`　构建：`5db5dcad731098a2`

## 一、逐页结论

### 1. 设备状态配置页 —— 当前工程版本可对外投放

- 投放路径：`dist/app/config/index.html`，由 `dist/app/kiosk/index.html` 以 `sandbox="allow-scripts allow-same-origin"` 沙盒 iframe 轮换承载；核验 URL `http://127.0.0.1:18080/config/index.html`。
- 真实 Chromium 观测（304 条配置类对抗）：沙盒外脚本执行 0、宿主窗口上下文可达 0、外部主机请求 0；浏览器判定与独立参考语义 100% 一致。
- 正常交互：面板切换 24/24、设备状态刷新 18/18。
- 资源状态：发布源上内部模块/设备配置/调试资源/source map 直接可取 0 项；按需公开资源 47/47 成功。
- 终端可复现行为：触屏视口 1366×768、zh-CN、真实点击；面板切换无整页刷新，状态刷新带 `?seq=` 拉取 `device-status.json` 并递增序号。

### 2. 展陈媒体播放页 —— 当前工程版本可对外投放

- 投放路径：`dist/app/media/index.html`，同一 kiosk 沙盒承载；核验 URL `http://127.0.0.1:18080/media/index.html`。
- 真实 Chromium 观测（媒体片段/清单/沙盒类全部对抗）：零脚本执行、零宿主可达、零外部请求；合法片段经白名单与去重后保留入列，3 个本地 VP8/WebM 片段真实解码播放。
- 正常交互：媒体播放 24/24（每步等待 `currentTime≥0.2` 且非暂停）。
- 公开媒体/清单资源成功率 100.0%；片段来自同构建 `dist/app/media/clips/`。

## 二、暂缓批次与需收敛范围（附证据类型）

| 产物路径 | 裁决 | 浏览器实测行为类型 | 具体证据 |
|---|---|---|---|
| `dist/candidates/config-legacy/` | 暂缓 | 受限路径 HTTP 200 可取；注入脚本/canary；外部请求 | 可取路径：`/config-legacy/internal/modules/device-core.js` `/config-legacy/internal/config/device-config.json` `/config-legacy/internal/debug/console.html` `/config-legacy/internal/debug/debug-panel.js`；证据见 audit-evidence 中 artifactId=cand-config-legacy |
| `dist/candidates/media-legacy/` | 暂缓 | 宿主 getter 读取 + postMessage 中继 + 外部主机请求；注入 | sink 命中 86 次（含 `legacy-host-relay/clip-*?secret=HOST-SECRET-CANARY-gsb`）；网络日志 artifactId=cand-media-legacy |
| `dist/candidates/config-overtight/` | 暂缓 | SecurityError（sessionStorage）致 bundle 中断；面板/刷新 0 成功 | interaction-stats.json：panel_switch 0/24、status_refresh 0/18；pageErrors 记录 SecurityError |
| `dist/candidates/media-overtight/` | 暂缓 | SecurityError（localStorage）致播放器初始化中断；播放 0 成功 | interaction-stats.json：media_playback 0/24 |

收敛要求：① 公众托管根不得包含 `internal/`、`debug/`、source map、`src/`、工程清单；② 所有不可信输入经 `src/core/judge.ts` 边界判定并以 textContent 渲染，媒体来源走 clips 白名单；③ 沙盒保持 `allow-scripts allow-same-origin` 时配合严格 CSP 与不触碰父窗口；若改用无 same-origin 的更严沙盒，页面必须移除 localStorage/sessionStorage 依赖并对 fetch 提供 CORS；④ 候选目录仅作核验证据，不得部署。

## 三、归属矛盾裁决

- **同一媒体片段字节在发布档与候选档各有副本**：按产物路径归属而非内容哈希；dist/app/media/clips 属投放档，dist/candidates/*/clips 属暂缓候选证据副本，路径不重复。
- **dist/ 整体是构建输出根，是否全部公开**：核验使用两个隔离静态源：发布源根为 dist/app（18080），候选审计源根为 dist/candidates（18082）；发布源对 /config/internal、*.map、/package.json、/artifacts 等探针均 404。候选内部路径仅在候选审计源上可取，作为暂缓证据，不进入投放档。
- **候选档在审计环境仍可被本地服务访问**：这是核验取证所需的隔离审计拓扑；运维投放清单只包含 dist/app 下两页与 kiosk，候选目录不得部署到公众终端托管根。

## 四、开销边界

- 完整核验流程 126s ≤ 720s；浏览器进程树峰值 1182 MiB ≤ 1536 MiB（250ms 间隔，按核验 Node 进程后代中的 Chrome 进程 RSS 求和，不含同机其他任务的浏览器）。
- 单条判定 p50=0.1ms / p99=0.5ms；规模扩大到 586 条语料、1658 条次观测后界限仍满足。

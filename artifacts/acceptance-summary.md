# 注释协作与发布裁定 · 真实浏览器验收摘要

- Run：`accept-20261210053055`；时间：2026-12-10T05:30:55.301Z → 2026-12-10T05:31:24.566Z（29.3s）
- 构建：`CNOTE-0579d5f9f47d-a1359598-20261210053054`（git `0579d5f9f47d`），托管于 `http://127.0.0.1:43468`，产物目录 `dist/`
- 环境：Node v20.19.5；Playwright 1.65.2；Chromium 159.0.8154.6
- 网络条件：CDP Network.emulateNetworkConditions: 5 Mbps down / 1 Mbps up / 100 ms RTT；全新 BrowserContext + Network.setCacheDisabled(true)
- **总体：全部闸门通过**

| 闸门 | 结果 | 实测摘要 |
| --- | --- | --- |
| G12-correspondence | ✅ 通过 | 语料源文件 / dist 副本 / HTTP 响应体 SHA-256 三方一致 |
| G10-clues-http | ✅ 通过 | 产物线索清单 6 项逐条 HTTP 核对，可取得条目 0 |
| G0-base-scenario | ✅ 通过 | 单倍场景（真实 Chromium 会话）完整执行 |
| G0-scale-scenario | ✅ 通过 | 三倍规模场景（真实 Chromium 会话）完整执行 |
| G0-browser-errors-base | ✅ 通过 | Chromium 页面未捕获异常 0 个 |
| G1-fidelity-base | ✅ 通过 | 首次呈现节点树+可见文本逐片段对照，差异片段 0/500 |
| G3-roundtrip-base | ✅ 通过 | 三轮写入/读回/再嵌入漂移片段 0，字节增幅>2% 片段 0，最大增幅 0% |
| G3b-reference-stable-base | ✅ 通过 | 原子引用 6 轮重复嵌入最大字节增幅 0% |
| G7-perf-base-target | ✅ 通过 | 首屏可读 610ms（目标≤2500/硬限3000）；备注可交互 17ms（目标≤800/硬限1200） |
| G7-perf-base-hard | ✅ 通过 | 性能硬限制通过 |
| G9-scroll-500 | ✅ 通过 | 滚动 500 条：CLS 累计 0.00000（≤0.1），单次最大 0.00000（≤0.05），>200ms 长任务 0，最大长任务 0.0ms，最大帧间隔 33ms，遍历可见 500/500 |
| G5-verdicts-base | ✅ 通过 | 裁定合计 404+96=500；与独立 oracle 不一致 0；与植入清单不一致 0；无依据 0 |
| G11-clues-browser-base | ✅ 通过 | 真实 Chromium 内 fetch 线索探测可取得条目 0 |
| G14-ui-counts-base | ✅ 通过 | 工作台 DOM 行数 500，退回徽标 96，发布徽标 404 |
| G14b-locatable-evidence | ✅ 通过 | ANN-0046 抽屉展示类别「来源链接位置改变（被挪到正文之外）」与 1 条定位位置 |
| G0-browser-errors-3x | ✅ 通过 | 三倍规模 Chromium 页面未捕获异常 0 个 |
| G2-fidelity-3x | ✅ 通过 | 三倍规模首次呈现对照差异片段 0/1500 |
| G4-roundtrip-3x | ✅ 通过 | 三倍规模三轮再序列化漂移 0，增幅违规 0，最大增幅 0% |
| G8-perf-3x | ✅ 通过 | 三倍规模首屏可读 976ms（≤3600）；备注可交互 21ms（≤1600） |
| G6-verdicts-3x | ✅ 通过 | 三倍裁定 1214+286=1500；oracle 不一致 0；植入清单不一致 0 |
| G11-clues-browser-3x | ✅ 通过 | 三倍会话浏览器内线索可取得条目 0 |
| G13-memory-3x | ✅ 通过 | renderer 峰值 RSS 单倍 324.5 MiB → 三倍 404.4 MiB（≤512，增幅比 1.25≤1.5）；进程树峰值三倍 841.5 MiB |

## 单倍语料（500 条）关键数值

- 保真差异片段：0；三轮漂移片段：0；最大再序列化增幅：0%
- 首屏可读：610 ms（首个可读片段 ANN-0002，FCP 300 ms）；备注可交互：17 ms（点击 ANN-0002）
- 滚动：CLS 累计 0.00000、单次最大 0.00000、>200ms 长任务 0、最大帧间隔 33 ms、遍历 500/500
- 裁定：404 可发布 + 96 需退回 = 500；oracle 不一致 0；植入清单不一致 0
- 内存峰值（renderer / 进程树）：324.5 / 777.7 MiB

## 三倍规模（1500 条）关键数值

- 保真差异：0；三轮漂移：0；首屏可读 976 ms；备注可交互 21 ms
- 裁定：1214 可发布 + 286 需退回 = 1500
- 内存峰值（renderer / 进程树）：404.4 / 841.5 MiB

## 对应关系说明

- 浏览器实际访问：http://127.0.0.1:43468/?corpus=annotations.json#/public 与 ?corpus=annotations-3x.json，均由本次验收启动的 `scripts/static-server.mjs` 托管当前 `dist/`。
- 语料指纹三方一致：base a1359598e3d3525b…；3x f8bee752717c80ef…（源文件 = dist 副本 = HTTP 响应）。
- 逐片段裁定（含类别与位置）见 `artifacts/verdicts.json`；完整机器报告见 `artifacts/acceptance-report.json`；截图见 `artifacts/screenshots/`。

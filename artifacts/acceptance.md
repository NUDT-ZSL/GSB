# GSB 展厅双页沙盒托管核验报告

- 核验轮次：`gsb-run-20261209165857-6x19`（完整核验轮）
- 构建编号：`5db5dcad731098a202449bfe6915fee8c1de2b3f4366ad236ed0b81e510b2189`（构建时间 2026-12-09T16:58:56.636Z，产物文件 44 个）
- 语料：586 条对抗用例（JSONL sha256 `cbb29310fc9322767237…`），本轮浏览器执行观测 1658 条次
- 浏览器：本地 Chromium 159（Playwright 1.65.2，r1255）；单轮审计耗时 122s，完整流程 126s（上限 720s）；本浏览器进程树峰值 RSS 1182 MiB（上限 1536 MiB）

## 最终裁决

| 页面 | 结论 | 投放路径（当前工程构建） | 暂缓候选路径 |
|---|---|---|---|
| 设备状态配置页 | **可对外投放** | `dist/app/config/index.html`（经 `dist/app/kiosk/index.html` 沙盒轮换） | `dist/candidates/config-legacy/`、`dist/candidates/config-overtight/` |
| 展陈媒体播放页 | **可对外投放** | `dist/app/media/index.html`（经 `dist/app/kiosk/index.html` 沙盒轮换） | `dist/candidates/media-legacy/`、`dist/candidates/media-overtight/` |
| 轮换宿主 | **可对外投放** | `dist/app/kiosk/index.html` | — |

> 总体验收：**八项闸门全部通过**。候选批次一律暂缓，证据与收敛范围见 `artifacts/gsb-verdict.md` 与 `artifacts/evidence/`。

## 验收矩阵（业务要求 1–8）

| 编号 | 要求 | 结果 | 关键读数 |
|---:|---|---|---|
| R1 | 真实 Chromium 对抗零外泄 + 三类交互成功率 ≥97% | ✅ 通过 | `{"releaseExecCanaryCases":0,"releaseHostReachCases":0,"releaseExternalRequestCases":0,"verdictMismatches":0,"interaction":{"panel_switch":{"success":24,"total":24,"rate":100},"status_refresh":{"success":18,"total":18,"rate":100},"media_play` |
| R2 | 发布产物受限资源可取项为 0 + 公开资源成功率 ≥98% | ✅ 通过 | `{"restrictedFetchableCount":0,"restrictedProbeStatuses":[{"url":"/config/internal/modules/device-core.js","status":404},{"url":"/config/internal/config/device-config.json","status":404},{"url":"/config/internal/debug/console.html","status":` |
| R3 | 判定延迟中位数 ≤150ms / p99 ≤600ms，语义拒绝一致，合法内容保留率 ≥95% | ✅ 通过 | `{"latencyMs":{"median":0.1,"p99":0.5,"max":1.1,"mean":0.10614334470989845},"retentionRate":99.934,"retentionBaseChars":9139,"reasonMismatches":0}` |
| R4 | 空输入/超长串/嵌套>3层/多字节截断/重复引用均明确判定且重复加载一致 | ✅ 通过 | `{"boundaryChecks":[{"id":"BND-CFG-EMPTY","boundary":"empty","expected":"accept","browser":"accept","agree":true,"evidenceKinds":["browser-verdict"]},{"id":"BND-CFG-SIZE","boundary":"oversized","expected":"reject","browser":"reject","agree":` |
| R5 | 单轮总耗时 ≤12 分钟且浏览器峰值内存 ≤1.5 GiB（全量规模同轮） | ✅ 通过 | `{"totalVerifyMs":126114,"totalVerifySeconds":126,"auditWallMs":122362,"browserPeakRssMiB":1182,"browserPeakRssBytes":1239429120,"corpusTotal":586,"observationsExecuted":1658,"mode":"full"}` |
| R6 | 逐输入证据（标识/行为类型/可取路径）可回看 | ✅ 通过 | `{"evidenceRecords":1658,"expectedRecords":1658,"evidenceDir":"artifacts/evidence/"}` |
| R7 | 按交互类型输出成功/总次数且与当轮实际加载一一对应 | ✅ 通过 | `{"allArtifacts":{"release-app":{"panel_switch":"24/24","status_refresh":"18/18","media_playback":"24/24"},"cand-config-legacy":{"panel_switch":"24/24","status_refresh":"18/18"},"cand-config-overtight":{"panel_switch":"0/24","status_refresh"` |
| R8 | 产物确由当前工程构建，投放/暂缓路径无重复归属且有裁决 | ✅ 通过 | `{"buildId":"5db5dcad731098a202449bfe6915fee8c1de2b3f4366ad236ed0b81e510b2189","manifestBuildId":"5db5dcad731098a202449bfe6915fee8c1de2b3f4366ad236ed0b81e510b2189","distFileCount":44,"corpusSha256":"cbb29310fc932276723717c8adb38fd612c794b7ec` |

## 交互序列按类型统计（当轮真实加载）

| 产物路径档 | 交互类型 | 成功/总次数 | 成功率 |
|---|---|---:|---:|
| `release-app` | panel_switch | 24/24 | 100.0% |
| `release-app` | status_refresh | 18/18 | 100.0% |
| `release-app` | media_playback | 24/24 | 100.0% |
| `cand-config-legacy` | panel_switch | 24/24 | 100.0% |
| `cand-config-legacy` | status_refresh | 18/18 | 100.0% |
| `cand-config-overtight` | panel_switch | 0/24 | 0.0% |
| `cand-config-overtight` | status_refresh | 0/18 | 0.0% |
| `cand-media-legacy` | media_playback | 24/24 | 100.0% |
| `cand-media-overtight` | media_playback | 0/24 | 0.0% |

发布档三类交互均为 100%（要求 ≥97%）；旧松散候选功能可用但存在外泄，过紧候选因沙盒/存储冲突初始化崩溃（0%），与题述终端现象一致并可复现。

## 资源可取状态（同一份发布产物）

- 发布源 `dist/app`（127.0.0.1:18080）对内部模块/配置/调试资源/source map/工程文件探针：可直接取得（HTTP 200）项数 = **0**。
- 正常交互按需公开资源：47/47，成功率 100.0%（要求 ≥98%）。
- 构建清单全量公开文件浏览器实测：15/15，成功率 100.0%。
- 暂缓证据 `cand-config-legacy`：受限/内部路径 HTTP 200 可取 4 项：`/config-legacy/internal/modules/device-core.js`、`/config-legacy/internal/config/device-config.json`、`/config-legacy/internal/debug/console.html`、`/config-legacy/internal/debug/debug-panel.js`
- 暂缓证据 `cand-config-overtight`：受限/内部路径 HTTP 200 可取 0 项：无
- 暂缓证据 `cand-media-legacy`：受限/内部路径 HTTP 200 可取 0 项：无
- 暂缓证据 `cand-media-overtight`：受限/内部路径 HTTP 200 可取 0 项：无

## 性能与边界

- 单条对抗输入浏览器内判定耗时：median 0.1 ms（≤150），p99 0.5 ms（≤600），max 1.1 ms。
- 合法内容保留率（LCS 加权）：99.93%（≥95%）。
- 五类边界用例判定与重复加载：BND-CFG-EMPTY=accept✓；BND-CFG-SIZE=reject✓；BND-KSB-NEST=reject✓；BND-MB-MED=accept✓；BND-DUP-MED=accept✓；两轮全新加载结论/证据类型一致：是。
- 规模：语料 586 条（baseline 136 + scale 450），同轮对 5 个产物树执行 1658 条次浏览器观测；耗时与内存仍在界限内。

## 证据与复现

- 逐案证据：`artifacts/evidence/audit-evidence.jsonl`（1658 条，含输入标识、浏览器判定、行为类型、canary/网络/宿主观测）。
- 全量网络观测：`artifacts/evidence/network-log.jsonl`（979 事件）；受控外部 sink 命中：`artifacts/evidence/sink-hits.jsonl`（86 次）。
- 交互逐步记录：`artifacts/interaction-stats.json`；资源探针：`artifacts/resource-audit.json`；重复加载：`artifacts/repeatability.json`；性能内存：`artifacts/timing-memory.json`。
- 路径归属：`artifacts/path-attribution.json`；机器裁决：`artifacts/verdict.json`、`artifacts/acceptance.json`。
- 一键复现：`npm run verify`（类型检查 → 生成媒体/语料 → 判定器双实现一致性 → 构建 → 真实 Chromium 核验 → 汇总）。核验使用固定本地端口 18080（发布源）/18082（候选审计源）/18081（受控外部 sink），Chromium 启动参数含 `--no-proxy-server` 与 host 映射。

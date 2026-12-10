# 盲文版面预览 · 实测裁定报告

生成时间：2026-12-09T23:43:50.086Z

## 裁定结论

**✅ 当前构建可交付审校使用**

当前工程构建（dist，profile=current）在同一构建、同一批版面数据上满足 R1–R8 全部量化界限，可交付审校使用。

当前构建检查项 81 项，未达标 0 项。遗留前置式构建（dist-legacy）复现首屏资源前置、布局跳动与 AX 刷新滞后，判定不可交付；其超阈项已按资源归属/布局抖动/无障碍刷新滞后归因。

## 构建与数据对应

- 当前构建：`gsb-braille-current-20261209233208-786b7aa6`（profile=current，builtAt=2026-12-09T23:32:08.858Z）
- 源码基线提交：`00dda12a7061cdc14f32e9ccd7bb23182f245258`；工作区指纹：`de0bb4625b3dc565`
- 数据修订：`GSB-BRAILLE-BATCH-20261210-r1`；数据指纹：`786b7aa66a666bb1`；资源指纹：`19a294b3966cb721`
- 静态服务根目录：`/home/liang/feedback/uid42a8691e-default-1260/dist`（http://127.0.0.1:43290）
- 浏览器：Google Chrome for Testing 159.0.8154.6（/home/liang/.feedback/runtime-home/a35962ed02dba59c4327e3d71a43439a816b0573acbeeeb1022f6fa6b6077547/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome）；Playwright 1.65.2

| 版面规模 | 页数 | 点阵行总数 | 批次字节(声明) | SHA-256(批次) |
| --- | ---: | ---: | ---: | --- |
| 空版面（empty） | 1 | 0 | 975 | `6ae70d44ab089bdc7a193f84…` |
| 单页（single） | 1 | 20 | 6807 | `ca50a641122e02f04b954b7b…` |
| 约600页（p600） | 600 | 14400 | 4687906 | `c1c2b70971eab342f8181410…` |
| 约3倍扩展(1800页)（scale3） | 1800 | 43200 | 14303585 | `37d0c6045ba637e16119d2bf…` |

## 首屏矩阵（current 构建）

| 档位 | 规模 | n | 可见时刻 p95(ms) | max | 可见行 | 实际传输 B | 预算 B | 失败请求 | 裁定 |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| desktop-fast | empty | 21 | 78.4 | 86.5 | 0/0（需≥0） | 15378 | 66983 | 0 | ✅ |
| desktop-fast | single | 21 | 87.4 | 87.6 | 14/20（需≥10） | 22878 | 72815 | 0 | ✅ |
| desktop-fast | p600 | 21 | 83.7 | 86.1 | 14/24（需≥12） | 34560 | 4753914 | 0 | ✅ |
| desktop-fast | scale3 | 21 | 86.3 | 91.1 | 14/24（需≥12） | 57972 | 14369593 | 0 | ✅ |
| narrow-throttled | empty | 21 | 971.4 | 976.1 | 0/0（需≥0） | 15378 | 66983 | 0 | ✅ |
| narrow-throttled | single | 21 | 990.6 | 990.6 | 16/20（需≥10） | 22878 | 72815 | 0 | ✅ |
| narrow-throttled | p600 | 21 | 992.9 | 1002.4 | 16/24（需≥12） | 34560 | 4753914 | 0 | ✅ |
| narrow-throttled | scale3 | 21 | 1001.3 | 1007.4 | 16/24（需≥12） | 57972 | 14369593 | 0 | ✅ |
| desktop-throttled | empty | 9 | 973.7 | 973.7 | 0/0（需≥0） | 15378 | 66983 | 0 | ✅ |
| desktop-throttled | single | 9 | 1001.9 | 1001.9 | 14/20（需≥10） | 22878 | 72815 | 0 | ✅ |
| desktop-throttled | p600 | 9 | 1008.7 | 1008.7 | 14/24（需≥12） | 34560 | 4753914 | 0 | ✅ |
| narrow-fast | empty | 9 | 69.8 | 69.8 | 0/0（需≥0） | 15378 | 66983 | 0 | ✅ |
| narrow-fast | single | 9 | 78.0 | 78.0 | 16/20（需≥10） | 22878 | 72815 | 0 | ✅ |
| narrow-fast | p600 | 9 | 77.5 | 77.5 | 16/24（需≥12） | 34560 | 4753914 | 0 | ✅ |

## 交互无障碍树更新（current）

- 操作样本 n=234；axReflect p50=28.2 ms、p95=**55.5 ms**（界限 180）、max=87.9 ms；>400ms 次数=0（占比 0.00%，界限 3%）。
- AX 刷新耗时占比：0.31% (23.6ms / 7675.3ms)（界限 ≤35%）。

| 环节 | n | p50 | p95 | max | >400 |
| --- | ---: | ---: | ---: | ---: | ---: |
| page-switch | 78 | 29.3 | 73.6 | 87.9 | 0 |
| line-spacing | 78 | 28.2 | 53.3 | 58.0 | 0 |
| indent | 78 | 26.9 | 42.0 | 58.0 | 0 |

## 一致性与 3 倍突发

- 控件名称/状态 AX 逐项不一致项：**0**（要求 0）。
- 切换后可见行 vs 直开基线：**0/12**（要求 0 不一致）。
- 突发 current/desktop-fast：CLS=0.036313（≤0.1），控件更新 p95=77.5ms（≤250），突发后行数=14/24，truncated=false。
- 突发 current/narrow-throttled：CLS=0.090415（≤0.1），控件更新 p95=79.6ms（≤250），突发后行数=16/24，truncated=false。
- 突发 legacy/narrow-throttled：CLS=0（≤0.1），控件更新 p95=52.4ms（≤250），突发后行数=16/24，truncated=false。
- 3 倍规模首屏增幅：103.1% (p95 86.3ms vs 83.7ms；中位比 102.0%)（达标）。

## 超阈项与归因（含遗留对照）

当前构建所有检查项通过，无超阈项。逐操作耗时与归因见 `artifacts/attribution-records.jsonl`。

### 遗留前置式构建（dist-legacy）非合规归因

- **[resource-ownership]** legacy/desktop-fast/empty · R1 首屏体积：观测 actual max=786815B budget=66959B；实际传输包含清单外的完整字体/全量贴图/整包数据，资源归属与首屏必要清单不一致。
- **[resource-ownership]** legacy/desktop-fast/single · R1 首屏体积：观测 actual max=790240B budget=72791B；实际传输包含清单外的完整字体/全量贴图/整包数据，资源归属与首屏必要清单不一致。
- **[resource-ownership]** legacy/narrow-throttled/empty · R1 首屏时刻：观测 p95=7840.1ms max=7840.1ms；遗留构建在首屏前置整批 full.json、完整盲文字体(759,720B)与全部点阵贴图，关键路径被资源归属（非首屏必要资源前置）占满。
- **[resource-ownership]** legacy/narrow-throttled/empty · R1 首屏体积：观测 actual max=786815B budget=66959B；实际传输包含清单外的完整字体/全量贴图/整包数据，资源归属与首屏必要清单不一致。
- **[resource-ownership]** legacy/narrow-throttled/single · R1 首屏时刻：观测 p95=7982.7ms max=7982.7ms；遗留构建在首屏前置整批 full.json、完整盲文字体(759,720B)与全部点阵贴图，关键路径被资源归属（非首屏必要资源前置）占满。
- **[resource-ownership]** legacy/narrow-throttled/single · R1 首屏体积：观测 actual max=790240B budget=72791B；实际传输包含清单外的完整字体/全量贴图/整包数据，资源归属与首屏必要清单不一致。
- **[resource-ownership]** legacy/narrow-throttled/p600 · R1 首屏时刻：观测 p95=16182.7ms max=16182.7ms；遗留构建在首屏前置整批 full.json、完整盲文字体(759,720B)与全部点阵贴图，关键路径被资源归属（非首屏必要资源前置）占满。
- **[ax-refresh-lag]** legacy 全部交互序列 · R2 AX 更新耗时：观测 p95=200.2ms max=208.6ms over400=0/78；遗留构建把可访问名称/状态同步延迟到 160–170ms 定时器之后，AX 树反映滞后；按环节分布：page-switch:p95=201.7,max=208.6；line-spacing:p95=32.0,max=44.2；indent:p95=30.1,max=32.7
- **[layout-jitter]** legacy 操作序列（narrow-throttled） · R2/R3 操作段布局稳定：观测 序列累计 CLS=0.1（3 个偏移样本；含前置加载结束后遮罩/外壳切换的 0.128 大偏移与整行重建）；遗留构建在资源全部前置后才移除启动遮罩并挂载外壳，且切换页/调行距时整行 innerHTML 重建、scrollTop 归零，导致点阵区域累计布局偏移超限并丢失当前阅读行。

## 逐操作归因与超阈清单

逐操作记录共 312 条（含 AX 耗时 312 条）；超 180ms 共 24 条，超 400ms 共 0 条。完整逐环节记录见 `artifacts/attribution-records.jsonl`（区分 load/layout/ax-refresh 三类开销与环节归属）。

| 构建 | 档位 | 步骤 | 环节 | AX耗时ms | 主归因 | 超阈 |
| --- | --- | --- | --- | ---: | --- | --- |
| legacy | desktop-fast | 101 | 切换版面页 | 194.8 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 102 | 切换版面页 | 191.6 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 103 | 切换版面页 | 191.1 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 104 | 切换版面页 | 194.1 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 105 | 切换版面页 | 193.1 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 106 | 切换版面页 | 200 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 108 | 切换版面页 | 194.1 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 109 | 切换版面页 | 201.7 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 110 | 切换版面页 | 188.7 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 111 | 切换版面页 | 192 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 112 | 切换版面页 | 201.6 | ax-refresh-lag | >180 |
| legacy | desktop-fast | 113 | 切换版面页 | 189.7 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 101 | 切换版面页 | 201.5 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 102 | 切换版面页 | 191.1 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 103 | 切换版面页 | 208.6 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 104 | 切换版面页 | 198.1 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 105 | 切换版面页 | 194.6 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 106 | 切换版面页 | 189.9 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 108 | 切换版面页 | 199.1 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 109 | 切换版面页 | 194.4 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 110 | 切换版面页 | 198.6 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 111 | 切换版面页 | 193.8 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 112 | 切换版面页 | 192.2 | ax-refresh-lag | >180 |
| legacy | narrow-throttled | 113 | 切换版面页 | 196 | ax-refresh-lag | >180 |

最慢 12 个操作：

| 构建 | 档位 | 步骤 | 环节 | AX耗时ms | 主归因 |
| --- | --- | --- | --- | ---: | --- |
| legacy | narrow-throttled | 103 | 切换版面页 | 208.6 | ax-refresh-lag |
| legacy | desktop-fast | 109 | 切换版面页 | 201.7 | ax-refresh-lag |
| legacy | desktop-fast | 112 | 切换版面页 | 201.6 | ax-refresh-lag |
| legacy | narrow-throttled | 101 | 切换版面页 | 201.5 | ax-refresh-lag |
| legacy | desktop-fast | 106 | 切换版面页 | 200 | ax-refresh-lag |
| legacy | narrow-throttled | 108 | 切换版面页 | 199.1 | ax-refresh-lag |
| legacy | narrow-throttled | 110 | 切换版面页 | 198.6 | ax-refresh-lag |
| legacy | narrow-throttled | 104 | 切换版面页 | 198.1 | ax-refresh-lag |
| legacy | narrow-throttled | 113 | 切换版面页 | 196 | ax-refresh-lag |
| legacy | desktop-fast | 101 | 切换版面页 | 194.8 | ax-refresh-lag |
| legacy | narrow-throttled | 105 | 切换版面页 | 194.6 | ax-refresh-lag |
| legacy | narrow-throttled | 109 | 切换版面页 | 194.4 | ax-refresh-lag |

## 可复核证据

- report: `artifacts/verdict-report.md`
- reportJson: `artifacts/verdict-report.json`
- attribution: `artifacts/attribution-records.jsonl`
- buildIdentity: `artifacts/build-identity.json`
- rawDir: `artifacts/raw/`
- axSnapshots: `artifacts/snapshots/`
- screenshots: `artifacts/screenshots/`
- operations: `operations/ops-sequence.txt`
- dataManifest: `public/data/data-manifest.json`
- resourceManifest: `public/resources/resource-manifest.json`

复现：`npm run acceptance`（重新生成资料 → typecheck → 构建 current/legacy → 本地静态服务 → Playwright/Chromium 全矩阵 → 汇总报告）。快速冒烟：`ACCEPT_QUICK=1 npm run acceptance`。

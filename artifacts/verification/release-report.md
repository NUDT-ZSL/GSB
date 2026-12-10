# 地质剖面读图页面 · 发布核验报告

- 裁定：**可以发布（GO）**
- 检查通过：15/15
- 观测开始：2026-12-10T02:49:56.871Z
- 审计轮次耗时：91.75 s（上限 600 s）
- Chromium：159.0.8154.6，峰值进程树内存 917.4 MiB（上限 1024 MiB）
- 网络模拟：1 Mbps 下行、200 ms 时延；视口 1440×900；重复会话 6 组，每组 1 次冷启动 + 5 次二次访问
- 逐资源台账：`artifacts/verification/resource-records.csv` 与 `resource-records.jsonl`（994 条，归档 1407.9 KiB，无响应体全文）

## 关键实测

| 指标 | 实测 | 门槛 |
| --- | --- | --- |
| 业务资源清单总量 | 32455 B | 剖面瓦片 + 图例 + 标注 |
| 二次访问条件验证完整下载 | 0 B（0.00%） | ≤ 20% 清单总量 |
| 更新首次访问旧资源陈旧命中 | 0 | 0 |
| 更新首次访问旧 URL 请求 | 0 | 0 |
| 更新关键资源最大可用时刻 | 590.5 ms | ≤ 1200 ms |
| 重复访问直接缓存命中率 | 74.56% | ≥ 70% |
| 含条件验证的可复用率 | 83.33% | 参考指标 |
| 会话完整下载字节 max/median | 1 | ≤ 1.3 |
| 冷启动 CLS | 0 | ≤ 0.05 |
| 二次访问 CLS | 0 | ≤ 0.05 |
| 浏览器峰值内存 | 917.4 MiB | ≤ 1024 MiB |

## 门槛检查

| 检查 | 要求 | 结果 | 实测摘要 | 界限 |
| --- | --- | --- | --- | --- |
| R1-warm-conditional-full-bytes | 二次访问条件验证资源完整下载字节 <= 业务清单总量 20% | PASS | {"warmConditionalFullBytes":0,"businessInventoryBytes":32455,"ratio":0,"revalidationRecords":[{"url":"/index.html","behavior":"conditional_revalidation","status":200,"downloadedBodyBytes":0,"transferSize":300},{"url":"/manifest.json","behavior":"conditional_revalidation","status":200,"downloadedBodyBytes":0,"transferSize":300}]} | {"maxRatio":0.2,"maxBytes":6491} |
| R1-zero-stale-hits-cold-warm | 冷启动与二次访问同一构建顺序下旧版本资源陈旧命中为零 | PASS | {"staleHitsInUpdateTransition":0,"coldOk":true,"warmOk":true} | {"staleHitTolerance":0} |
| R2-update-old-version-hit-zero | 版本更新后首次访问旧版本资源命中次数为零且不发起旧 URL 请求 | PASS | {"staleHits":0,"oldVersionRequests":0,"oldUrls":["/legend/legend-data.4864410dbbf3.json","/legend/legend-strip.20b5cd771513.svg","/tiles/tile-r0-c0.2a6155449f17.png","/tiles/tile-r1-c0.3a046c20b05e.png","/tiles/tile-r1-c1.127d0b4d0a85.png","/tiles/tile-r1-c2.c27e117abb75.png"]} | {"staleHitTolerance":0,"oldRequestTolerance":0} |
| R2-critical-available-1200ms | 更新后图例与受影响剖面瓦片首次可用时刻 <= 1.2s | PASS | {"criticalReadyMs":590.5,"details":[{"id":"legend:data","businessId":"legend:data","url":"/legend/legend-data.c79e3e29998d.json","version":"1.1.0","contentVersion":"1.1.0","availableMs":590.5,"loadMs":null,"decodedMs":null,"status":"available"},{"id":"legend:strip","businessId":"legend:strip","url":"/legend/legend-strip.8cab08fce7fa.svg","version":"1.1.0","c… | {"maxMs":1200} |
| R3-repeat-cache-hit-rate | 1Mbps/200ms 重复访问整体资源缓存命中率 >= 70%，且每个会话均不低于 70% | PASS | {"overallDirectCacheHitRate":0.745614,"reusableValidationHitRate":0.833333,"counts":{"cache_hit":510,"conditional_revalidation":60,"full_download":114,"failed":0,"unknown":0},"sessionCount":6,"perSessionDirectHitRates":[0.745614,0.745614,0.745614,0.745614,0.745614,0.745614],"minSessionDirectHitRate":0.745614} | {"minHitRate":0.7,"minSessions":5} |
| R3-session-full-bytes-stability | 同一访问序列多次会话完整下载字节最大值/中位数 <= 1.3 | PASS | {"sessionFullDownloadBytes":[71156,71156,71156,71156,71156,71156],"max":71156,"median":71156,"ratio":1} | {"maxMedianRatio":1.3} |
| R4-displayed-versions-consistent | 真实渲染后剖面图层版本与图例版本在三类序列中一致 | PASS | {"cold":{"auditProfile":"1.0.0","auditLegend":"1.0.0","domProfile":"1.0.0","domLegend":"1.0.0"},"warm":{"auditProfile":"1.0.0","auditLegend":"1.0.0","domProfile":"1.0.0","domLegend":"1.0.0"},"update":{"auditProfile":"1.1.0","auditLegend":"1.1.0","domProfile":"1.1.0","domLegend":"1.1.0"}} | {"expectedV1":"1.0.0","expectedV2":"1.1.0"} |
| R4-cls-cold-warm | 冷启动与二次访问累计布局偏移均 <= 0.05 | PASS | {"coldCls":0,"warmCls":0,"updateCls":0,"coldEntries":[],"warmEntries":[]} | {"maxCls":0.05} |
| R4-fixed-slots-no-shift | 图例条与读图工具栏在资源到位过程中保持固定槽位且控件完整 | PASS | {"controls":4,"maxGeometryDeltaPx":0,"deltas":[{"selector":"legendBar","property":"x","cold":0,"warm":0,"update":0,"maxDelta":0},{"selector":"legendBar","property":"y","cold":56,"warm":56,"update":56,"maxDelta":0},{"selector":"legendBar","property":"width","cold":1440,"warm":1440,"update":1440,"maxDelta":0},{"selector":"legendBar","property":"height","cold":… | {"maxGeometryDeltaPx":1,"requiredControls":4} |
| R5-audit-duration | 完整浏览器核验轮次耗时 <= 10 分钟 | PASS | {"durationMs":91748,"durationMinutes":1.529} | {"maxMs":600000} |
| R5-browser-memory | Chromium 进程树峰值内存 <= 1 GiB | PASS | {"peakBytes":961966080,"peakMiB":917.4,"sampleCount":364} | {"maxBytes":1073741824,"maxMiB":1024} |
| R6-per-resource-records | 逐资源记录包含标识、版本、行为、字节、时刻，归档有明确上限且不含响应体全文 | PASS | {"recordCount":994,"recordFile":"artifacts/verification/resource-records.jsonl","recordArchiveBytes":1441739,"recordArchiveKiB":1407.95,"maxArchiveBytes":8388608,"fields":["resourceId","businessId","resourceVersion","behavior","downloadedBodyBytes","cdpEncodedDataLength","occurredAtMs","absoluteOccurredAt"],"responseBodiesRetained":false} | {"maxArchiveBytes":8388608} |
| R7-build-observation-correspondence | 被观测页面与当前构建清单一一对应，磁盘哈希与响应哈希一致 | PASS | {"oneToOne":true,"diskCheckedCount":36,"diskMismatches":[],"hashMismatches":[],"missingByPhase":{"cold":[],"warm":[],"update":[]},"unmatchedByPhase":{"cold":[],"warm":[],"update":[]},"buildIds":{"1.0.0":{"buildId":"geo-profile-1.0.0-7204887f9c","manifestPath":"dist/releases/1.0.0/manifest.json","resourceCount":18,"groups":{"entry":{"count":1,"bytes":8662,"re… | {"requireOneToOne":true} |
| R8-order-flip-adjudication | 访问顺序矩阵无预期外命中翻转；若有翻转须定位资源、顺序和版本标识冲突原因 | PASS | {"orderSummaries":[{"id":"canonical-transition","description":"冷启动 v1 -> 二次访问 v1 -> 切换 v2 -> 更新后首次访问","updatePhase":"update-first-v2","recordCount":19,"counts":{"cache_hit":11,"conditional_revalidation":0,"full_download":8,"failed":0,"unknown":0},"oldVersionRequests":0,"staleHits":0,"criticalReadyMs":592.4,"clsTotal":0},{"id":"direct-update-after-cold","desc… | {"allowUnexpectedFlip":false} |
| R8-conflict-drill-detector | 隔离冲突演练证明核验器能识别同 URL 版本标识冲突及其翻转 | PASS | {"injectedConflictDetected":true,"correctControlPassed":true,"findings":[{"resource":"/legend/conflict.svg","resourceLabel":"同 URL + immutable 的图例夹具","accessOrder":"flip-drill: cold-v1 -> overwrite-same-url-v2 -> same-context-revisit","beforeBehavior":"full_download","afterBehavior":"cache_hit","afterStatus":200,"afterOccurredAtMs":220.79999999981374,"afterA… | {"requireDetectorWorks":true} |

## 构建与观测对象对应

- 一一对应结论：**通过**
- 构建来源摘要：`7211630a89961f60cc21430b`，Git `f164f9f508fbd3786b6028feb6931f7400b40417`
- 1.0.0: `geo-profile-1.0.0-7204887f9c`，18 个清单资源，清单 `dist/releases/1.0.0/manifest.json`
- 1.1.0: `geo-profile-1.1.0-37d91159e8`，18 个清单资源，清单 `dist/releases/1.1.0/manifest.json`
- 磁盘文件哈希核验：36 个资源，不匹配 0 个。
- 响应哈希不匹配：0；缺失请求：{"cold":[],"warm":[],"update":[]}；越界请求：{"cold":[],"warm":[],"update":[]}。
- 审计服务器直接以 `dist/active` 符号链接为根；规范序列先指向 `releases/1.0.0`，二次访问后原子切换到 `releases/1.1.0`，没有用预置静态文件替代浏览器观测对象。

## 更新前后版本对照

- 1.0.0 -> 1.1.0；变更业务资源 7 个，复用业务资源 11 个。
- 版本标识策略：no-version-identifier-conflict；不可变资源同 URL 不同内容数量 0；稳定重验证同 URL 资源：page:index。

| 资源标识 | 关系 | 旧版本 | 旧 URL | 新版本 | 新 URL | 可判定差异 |
| --- | --- | --- | --- | --- | --- | --- |
| page:index | 变更 | 1.0.0/1.0.0 | /index.html | 1.1.0/1.1.0 | /index.html | content-sha256-changed |
| control:app | 复用 | 1.0.0/1.0.0 | /assets/app.2733adf86ec4.js | 1.1.0/1.0.0 | /assets/app.2733adf86ec4.js |  |
| control:styles | 复用 | 1.0.0/1.0.0 | /assets/styles.78aac6dd4c86.css | 1.1.0/1.0.0 | /assets/styles.78aac6dd4c86.css |  |
| legend:data | 变更 | 1.0.0/1.0.0 | /legend/legend-data.4864410dbbf3.json | 1.1.0/1.1.0 | /legend/legend-data.c79e3e29998d.json | content-sha256-changed；bytes 901 -> 965；revision initial-interpretation -> northwest-boundary-fault-revision；legend-color-changes [{"code":"K","oldColor":"#7d8794","newColor":"#66788a"}] |
| legend:strip | 变更 | 1.0.0/1.0.0 | /legend/legend-strip.20b5cd771513.svg | 1.1.0/1.1.0 | /legend/legend-strip.8cab08fce7fa.svg | content-sha256-changed；bytes 2985 -> 3024 |
| annotation:lithology | 复用 | 1.0.0/1.0.0 | /annotations/lithology.dda24cac4bb6.json | 1.1.0/1.0.0 | /annotations/lithology.dda24cac4bb6.json |  |
| tile-r0-c0 | 变更 | 1.0.0/1.0.0 | /tiles/tile-r0-c0.2a6155449f17.png | 1.1.0/1.1.0 | /tiles/tile-r0-c0.6c45bf427873.png | content-sha256-changed；bytes 2125 -> 2128；pixel-diff 3178/65536 |
| tile-r0-c1 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r0-c1.ff6e16043652.png | 1.1.0/1.1.0 | /tiles/tile-r0-c1.ff6e16043652.png |  |
| tile-r0-c2 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r0-c2.5a17c2819e5f.png | 1.1.0/1.1.0 | /tiles/tile-r0-c2.5a17c2819e5f.png |  |
| tile-r0-c3 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r0-c3.fb431d64e9cd.png | 1.1.0/1.1.0 | /tiles/tile-r0-c3.fb431d64e9cd.png |  |
| tile-r1-c0 | 变更 | 1.0.0/1.0.0 | /tiles/tile-r1-c0.3a046c20b05e.png | 1.1.0/1.1.0 | /tiles/tile-r1-c0.be833f5fe518.png | content-sha256-changed；bytes 2148 -> 2000；pixel-diff 9142/65536 |
| tile-r1-c1 | 变更 | 1.0.0/1.0.0 | /tiles/tile-r1-c1.127d0b4d0a85.png | 1.1.0/1.1.0 | /tiles/tile-r1-c1.6909a0ed46e9.png | content-sha256-changed；bytes 2135 -> 2371；pixel-diff 10380/65536 |
| tile-r1-c2 | 变更 | 1.0.0/1.0.0 | /tiles/tile-r1-c2.c27e117abb75.png | 1.1.0/1.1.0 | /tiles/tile-r1-c2.1ead720d6762.png | content-sha256-changed；bytes 1850 -> 1868；pixel-diff 66/65536 |
| tile-r1-c3 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r1-c3.e6267d604242.png | 1.1.0/1.1.0 | /tiles/tile-r1-c3.e6267d604242.png |  |
| tile-r2-c0 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r2-c0.97e2ac0eb011.png | 1.1.0/1.1.0 | /tiles/tile-r2-c0.97e2ac0eb011.png |  |
| tile-r2-c1 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r2-c1.3026fda38e61.png | 1.1.0/1.1.0 | /tiles/tile-r2-c1.3026fda38e61.png |  |
| tile-r2-c2 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r2-c2.24ba03761e8d.png | 1.1.0/1.1.0 | /tiles/tile-r2-c2.24ba03761e8d.png |  |
| tile-r2-c3 | 复用 | 1.0.0/1.0.0 | /tiles/tile-r2-c3.a225a3d92d9f.png | 1.1.0/1.1.0 | /tiles/tile-r2-c3.a225a3d92d9f.png |  |

## 规范序列逐资源结论

完整字段见 CSV/JSONL；下表列出规范冷启动、二次访问和更新首次访问的每条请求。

| 序列阶段 | 版本 | 资源标识 | 所在版本 | 行为 | 状态 | 完整下载字节 | 发生时刻 ms | 路径 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cold | 1.0.0 | /index.html | 1.0.0 | full_download | 200 | 8662 | 0 | /index.html |
| cold | 1.0.0 | /assets/styles.78aac6dd4c86.css | 1.0.0 | full_download | 200 | 5370 | 225.29999999981374 | /assets/styles.78aac6dd4c86.css |
| cold | 1.0.0 | /legend/legend-strip.20b5cd771513.svg | 1.0.0 | full_download | 200 | 2985 | 225.60000000009313 | /legend/legend-strip.20b5cd771513.svg |
| cold | 1.0.0 | /tiles/tile-r0-c0.2a6155449f17.png | 1.0.0 | full_download | 200 | 2125 | 225.60000000009313 | /tiles/tile-r0-c0.2a6155449f17.png |
| cold | 1.0.0 | /tiles/tile-r1-c0.3a046c20b05e.png | 1.0.0 | full_download | 200 | 2148 | 225.60000000009313 | /tiles/tile-r1-c0.3a046c20b05e.png |
| cold | 1.0.0 | /tiles/tile-r1-c1.127d0b4d0a85.png | 1.0.0 | full_download | 200 | 2135 | 225.79999999981374 | /tiles/tile-r1-c1.127d0b4d0a85.png |
| cold | 1.0.0 | /tiles/tile-r1-c2.c27e117abb75.png | 1.0.0 | full_download | 200 | 1850 | 225.79999999981374 | /tiles/tile-r1-c2.c27e117abb75.png |
| cold | 1.0.0 | /assets/app.2733adf86ec4.js | 1.0.0 | full_download | 200 | 12717 | 284.60000000009313 | /assets/app.2733adf86ec4.js |
| cold | 1.0.0 | /legend/legend-data.4864410dbbf3.json | 1.0.0 | full_download | 200 | 901 | 827.7999999998137 | /legend/legend-data.4864410dbbf3.json |
| cold | 1.0.0 | /annotations/lithology.dda24cac4bb6.json | 1.0.0 | full_download | 200 | 6862 | 828 | /annotations/lithology.dda24cac4bb6.json |
| cold | 1.0.0 | /manifest.json | 1.0.0 | full_download | 200 | 11952 | 828.1000000000931 | /manifest.json |
| cold | 1.0.0 | /tiles/tile-r0-c1.ff6e16043652.png | 1.0.0 | full_download | 200 | 1615 | 828.3999999999069 | /tiles/tile-r0-c1.ff6e16043652.png |
| cold | 1.0.0 | /tiles/tile-r0-c2.5a17c2819e5f.png | 1.0.0 | full_download | 200 | 1775 | 828.3999999999069 | /tiles/tile-r0-c2.5a17c2819e5f.png |
| cold | 1.0.0 | /tiles/tile-r0-c3.fb431d64e9cd.png | 1.0.0 | full_download | 200 | 1683 | 828.3999999999069 | /tiles/tile-r0-c3.fb431d64e9cd.png |
| cold | 1.0.0 | /tiles/tile-r1-c3.e6267d604242.png | 1.0.0 | full_download | 200 | 1668 | 828.3999999999069 | /tiles/tile-r1-c3.e6267d604242.png |
| cold | 1.0.0 | /tiles/tile-r2-c0.97e2ac0eb011.png | 1.0.0 | full_download | 200 | 1556 | 828.6000000000931 | /tiles/tile-r2-c0.97e2ac0eb011.png |
| cold | 1.0.0 | /tiles/tile-r2-c1.3026fda38e61.png | 1.0.0 | full_download | 200 | 2126 | 828.6000000000931 | /tiles/tile-r2-c1.3026fda38e61.png |
| cold | 1.0.0 | /tiles/tile-r2-c2.24ba03761e8d.png | 1.0.0 | full_download | 200 | 1515 | 828.7000000001863 | /tiles/tile-r2-c2.24ba03761e8d.png |
| cold | 1.0.0 | /tiles/tile-r2-c3.a225a3d92d9f.png | 1.0.0 | full_download | 200 | 1511 | 828.7000000001863 | /tiles/tile-r2-c3.a225a3d92d9f.png |
| warm | 1.0.0 | /index.html | 1.0.0 | conditional_revalidation | 200 | 0 | 0 | /index.html |
| warm | 1.0.0 | /assets/styles.78aac6dd4c86.css | 1.0.0 | cache_hit | 200 | 0 | 217.70000000018626 | /assets/styles.78aac6dd4c86.css |
| warm | 1.0.0 | /legend/legend-strip.20b5cd771513.svg | 1.0.0 | cache_hit | 200 | 0 | 217.90000000037253 | /legend/legend-strip.20b5cd771513.svg |
| warm | 1.0.0 | /tiles/tile-r0-c0.2a6155449f17.png | 1.0.0 | cache_hit | 200 | 0 | 218 | /tiles/tile-r0-c0.2a6155449f17.png |
| warm | 1.0.0 | /tiles/tile-r1-c0.3a046c20b05e.png | 1.0.0 | cache_hit | 200 | 0 | 218.10000000009313 | /tiles/tile-r1-c0.3a046c20b05e.png |
| warm | 1.0.0 | /tiles/tile-r1-c1.127d0b4d0a85.png | 1.0.0 | cache_hit | 200 | 0 | 218.10000000009313 | /tiles/tile-r1-c1.127d0b4d0a85.png |
| warm | 1.0.0 | /tiles/tile-r1-c2.c27e117abb75.png | 1.0.0 | cache_hit | 200 | 0 | 218.10000000009313 | /tiles/tile-r1-c2.c27e117abb75.png |
| warm | 1.0.0 | /assets/app.2733adf86ec4.js | 1.0.0 | cache_hit | 200 | 0 | 218.20000000018626 | /assets/app.2733adf86ec4.js |
| warm | 1.0.0 | /legend/legend-data.4864410dbbf3.json | 1.0.0 | cache_hit | 200 | 0 | 244.3000000002794 | /legend/legend-data.4864410dbbf3.json |
| warm | 1.0.0 | /annotations/lithology.dda24cac4bb6.json | 1.0.0 | cache_hit | 200 | 0 | 244.5 | /annotations/lithology.dda24cac4bb6.json |
| warm | 1.0.0 | /manifest.json | 1.0.0 | conditional_revalidation | 200 | 0 | 245.10000000009313 | /manifest.json |
| warm | 1.0.0 | /tiles/tile-r0-c1.ff6e16043652.png | 1.0.0 | cache_hit | 200 | 0 | 245.40000000037253 | /tiles/tile-r0-c1.ff6e16043652.png |
| warm | 1.0.0 | /tiles/tile-r0-c2.5a17c2819e5f.png | 1.0.0 | cache_hit | 200 | 0 | 245.40000000037253 | /tiles/tile-r0-c2.5a17c2819e5f.png |
| warm | 1.0.0 | /tiles/tile-r0-c3.fb431d64e9cd.png | 1.0.0 | cache_hit | 200 | 0 | 245.5 | /tiles/tile-r0-c3.fb431d64e9cd.png |
| warm | 1.0.0 | /tiles/tile-r1-c3.e6267d604242.png | 1.0.0 | cache_hit | 200 | 0 | 245.5 | /tiles/tile-r1-c3.e6267d604242.png |
| warm | 1.0.0 | /tiles/tile-r2-c0.97e2ac0eb011.png | 1.0.0 | cache_hit | 200 | 0 | 245.60000000009313 | /tiles/tile-r2-c0.97e2ac0eb011.png |
| warm | 1.0.0 | /tiles/tile-r2-c1.3026fda38e61.png | 1.0.0 | cache_hit | 200 | 0 | 245.60000000009313 | /tiles/tile-r2-c1.3026fda38e61.png |
| warm | 1.0.0 | /tiles/tile-r2-c2.24ba03761e8d.png | 1.0.0 | cache_hit | 200 | 0 | 245.60000000009313 | /tiles/tile-r2-c2.24ba03761e8d.png |
| warm | 1.0.0 | /tiles/tile-r2-c3.a225a3d92d9f.png | 1.0.0 | cache_hit | 200 | 0 | 245.90000000037253 | /tiles/tile-r2-c3.a225a3d92d9f.png |
| update | 1.1.0 | /index.html | 1.1.0 | full_download | 200 | 8662 | 0 | /index.html |
| update | 1.1.0 | /assets/styles.78aac6dd4c86.css | 1.0.0 | cache_hit | 200 | 0 | 226.39999999990687 | /assets/styles.78aac6dd4c86.css |
| update | 1.1.0 | /legend/legend-strip.8cab08fce7fa.svg | 1.1.0 | full_download | 200 | 3024 | 226.59999999962747 | /legend/legend-strip.8cab08fce7fa.svg |
| update | 1.1.0 | /tiles/tile-r0-c0.6c45bf427873.png | 1.1.0 | full_download | 200 | 2128 | 226.59999999962747 | /tiles/tile-r0-c0.6c45bf427873.png |
| update | 1.1.0 | /tiles/tile-r1-c0.be833f5fe518.png | 1.1.0 | full_download | 200 | 2000 | 226.59999999962747 | /tiles/tile-r1-c0.be833f5fe518.png |
| update | 1.1.0 | /tiles/tile-r1-c1.6909a0ed46e9.png | 1.1.0 | full_download | 200 | 2371 | 226.59999999962747 | /tiles/tile-r1-c1.6909a0ed46e9.png |
| update | 1.1.0 | /tiles/tile-r1-c2.1ead720d6762.png | 1.1.0 | full_download | 200 | 1868 | 226.6999999997206 | /tiles/tile-r1-c2.1ead720d6762.png |
| update | 1.1.0 | /assets/app.2733adf86ec4.js | 1.0.0 | cache_hit | 200 | 0 | 286.09999999962747 | /assets/app.2733adf86ec4.js |
| update | 1.1.0 | /legend/legend-data.c79e3e29998d.json | 1.1.0 | full_download | 200 | 965 | 289.5 | /legend/legend-data.c79e3e29998d.json |
| update | 1.1.0 | /annotations/lithology.dda24cac4bb6.json | 1.0.0 | cache_hit | 200 | 0 | 289.59999999962747 | /annotations/lithology.dda24cac4bb6.json |
| update | 1.1.0 | /manifest.json | 1.1.0 | full_download | 200 | 11961 | 289.79999999981374 | /manifest.json |
| update | 1.1.0 | /tiles/tile-r0-c1.ff6e16043652.png | 1.0.0 | cache_hit | 200 | 0 | 289.89999999990687 | /tiles/tile-r0-c1.ff6e16043652.png |
| update | 1.1.0 | /tiles/tile-r0-c2.5a17c2819e5f.png | 1.0.0 | cache_hit | 200 | 0 | 290 | /tiles/tile-r0-c2.5a17c2819e5f.png |
| update | 1.1.0 | /tiles/tile-r0-c3.fb431d64e9cd.png | 1.0.0 | cache_hit | 200 | 0 | 290 | /tiles/tile-r0-c3.fb431d64e9cd.png |
| update | 1.1.0 | /tiles/tile-r1-c3.e6267d604242.png | 1.0.0 | cache_hit | 200 | 0 | 290 | /tiles/tile-r1-c3.e6267d604242.png |
| update | 1.1.0 | /tiles/tile-r2-c0.97e2ac0eb011.png | 1.0.0 | cache_hit | 200 | 0 | 290 | /tiles/tile-r2-c0.97e2ac0eb011.png |
| update | 1.1.0 | /tiles/tile-r2-c1.3026fda38e61.png | 1.0.0 | cache_hit | 200 | 0 | 290.09999999962747 | /tiles/tile-r2-c1.3026fda38e61.png |
| update | 1.1.0 | /tiles/tile-r2-c2.24ba03761e8d.png | 1.0.0 | cache_hit | 200 | 0 | 290.09999999962747 | /tiles/tile-r2-c2.24ba03761e8d.png |
| update | 1.1.0 | /tiles/tile-r2-c3.a225a3d92d9f.png | 1.0.0 | cache_hit | 200 | 0 | 290.09999999962747 | /tiles/tile-r2-c3.a225a3d92d9f.png |

## 访问顺序翻转裁定

四种访问顺序下，变更资源均以新内容哈希 URL 完整下载，未变更资源均稳定命中；未观察到与预期相反的翻转，也没有版本标识冲突。

| 顺序 | 说明 | 请求数 | 命中 | 条件验证 | 完整下载 | 旧 URL 请求 | 陈旧命中 | 关键可用 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| canonical-transition | 冷启动 v1 -> 二次访问 v1 -> 切换 v2 -> 更新后首次访问 | 19 | 11 | 0 | 8 | 0 | 0 | 592.4 |
| direct-update-after-cold | 冷启动 v1 -> 立即切换 v2 -> 更新后首次访问 | 19 | 11 | 0 | 8 | 0 | 0 | 594.3 |
| multi-warm-then-update | 冷启动 v1 -> 两次二次访问 v1 -> 切换 v2 -> 更新后首次访问 | 19 | 11 | 0 | 8 | 0 | 0 | 596.5 |
| update-then-reload | 冷启动 v1 -> 二次访问 v1 -> 切换 v2 -> 更新访问 -> 再次刷新 v2 | 19 | 11 | 0 | 8 | 0 | 0 | 608.9 |

> 注：顺序矩阵用于核验不同访问顺序下的缓存分类与版本引用是否翻转；第 2 条 1.2 s 关键可用闸门以规范 canonical 更新首次访问为准（本归档轮 590.5 ms）。顺序矩阵中的关键耗时仅作同序诊断，不替代 canonical 闸门。

## 版本标识冲突演练

- 演练检测成功：**是**；注入冲突被识别：是；条件验证对照通过：是。
- `/legend/conflict.svg`：顺序 `flip-drill: cold-v1 -> overwrite-same-url-v2 -> same-context-revisit`；首次 full_download，切换后 cache_hit；翻转=是；原因=version_identifier_conflict。稳定 URL 被当作不可变内容缓存，版本切换未产生新标识；浏览器复用旧响应，属于版本标识冲突引发的命中翻转。
- `/legend/revalidated.svg`：顺序 `flip-drill: cold-v1 -> overwrite-same-url-v2 -> same-context-revalidate`；首次 full_download，切换后 full_download；翻转=否；原因=无。条件验证检测到 ETag 变化并下载新表示，未发生旧版本命中。

## 复核方式

```bash
npm run verify
# 或分步：npm run build && npm run audit && npm run report
npm run serve -- --root dist/active --port 4173
```

证据文件：`audit-results.json`、`resource-records.jsonl`、`resource-records.csv`、`memory-samples.json`、`screenshots/`。

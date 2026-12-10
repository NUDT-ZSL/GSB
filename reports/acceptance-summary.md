# 天文台片段准入验收报告

生成时间：2026-12-10T23:54:15.139Z
总体结论：全部达标

## 关键指标

- 基础批次：24 条片段（18 公开 / 6 退回），目录条目 18。
- 合法误拒：0；可疑放行：0。
- 三语境一致性：18 条对照，不一致 0；内容不一致 0。
- 基础受限冷缓存：CDP 字节 69851 / 819200，页面裁定时刻 492.4 ms，CLS 0.0022。
- 三倍规模：72 条片段、54 目录行；ready 514.7 ms，CLS 0.0022。
- 线索扫描：dist 0 命中，HTTP 复查 0 命中。

## 检查项

| ID | 检查 | 结果 | 证据 |
| --- | --- | --- | --- |
| corpus-two-tier-accounting | 每条片段两档裁定且公开+退回=总数 | 通过 | {"total":24,"public":18,"return":6,"legalTotal":18,"legalPublic":18,"legalRejected":0,"suspiciousTotal":6,"suspiciousReleased":0,"categoryCounts":{"attribute":17,"element":21,"text":0},"batchMs":8.7} |
| legal-fidelity | 18 条坐标/上标/合法名称全部准入且逐字符一致，误拒≤2 | 通过 | {"legalRejected":0,"contentMismatches":[]} |
| three-context-boundaries | 三处元素边界与可见文本一致，归属范围偏差为零 | 通过 | {"comparisonCount":18,"boundaryMismatches":[],"scopeViolations":[],"domCounts":{"catalogRows":18,"scheduleCards":18,"exportRows":18,"fragmentRoots":54,"scripts":[{"src":"","inlineLength":49673,"insideReview":false}]}} |
| placement-moved | 至少一处插入位置不同于片段原始位置 | 通过 | {"placementChanges":48} |
| adversarial-zero-release | 引号/尖括号/嵌套标记/近似关闭串零放行、零越界、零可执行属性 | 通过 | {"suspiciousReleased":0,"executableAttributes":0,"documentEventAttributes":0,"foreignElements":0,"containerEscapes":0,"attackGlobals":[]} |
| filter-interaction | 裁定筛选交互正确且无片段内联事件 | 通过 | {"filterInteraction":{"ms":160,"visibleReturn":6,"visiblePublicAfterReturnFilter":0,"visiblePublic":18,"visibleReturnAfterPublicFilter":0,"visibleAll":24,"pass":true},"scripts":[{"src":"","inlineLength":49673,"insideReview":false}]} |
| debug-clue-artifact-convergence | dist 与 HTTP 发布产物中给定调试映射线索可取得条数为零，扫描器自检有效 | 通过 | {"filesystem":{"scannedFiles":2,"scannedBytes":70650,"hitCount":0},"http":{"checkedPaths":["/"],"hitCount":0,"hits":[]},"scannerSelfTest":{"pass":true,"hitCount":1}} |
| base-restricted-bytes | 受限网络冷缓存首次导航总请求字节≤800 KiB | 通过 | {"cdpReceivedBytes":69851,"navigationTransferBytes":70151,"resourceTransferBytes":0,"bytesUsedForLimit":70151,"limitBytes":819200,"resources":[]} |
| base-interactive | 基础批次可交互时刻≤2.3 s | 通过 | {"readyAtMs":492.3999999985099,"wallMs":1282,"limitMs":2300} |
| base-cls | 加载期累计布局偏移≤0.1 | 通过 | {"cls":0.002150831484696502,"readyAtMs":492.3999999985099} |
| scale-3x-boundaries | 三倍片段与目录条目下前四条界限不放松 | 通过 | {"counts":{"total":72,"public":54,"return":18,"legalTotal":54,"legalPublic":54,"legalRejected":0,"suspiciousTotal":18,"suspiciousReleased":0,"categoryCounts":{"attribute":51,"element":63,"text":0},"batchMs":15.6},"comparisonCount":54,"boundaryMismatches":[],"scopeViolationCount":0,"adversarialReleased":0,"containerEscapes":0,"domCounts":{"catalogRows":54,"scheduleCards":54,"exportRows":54,"fragmentRoots":162,"scripts":[{"src":"","inlineLength":49673,"insideReview":false}]}} |
| scale-interactive | 三倍规模可交互时刻≤3.2 s | 通过 | {"readyAtMs":514.6999999955297,"wallMs":1285,"cls":0.002249687297386724,"limitMs":3200} |
| latency-quantile-ratio | 三倍规模分位处理时延≤原始档 2 倍 | 通过 | {"baseLatency":{"p50Ms":0,"p95Ms":0.19999999552965164,"maxMs":0.5,"medianByFragmentP95":0.10000000149011612},"scaleLatency":{"p50Ms":0,"p95Ms":0.10000000149011612,"maxMs":0.4000000059604645,"medianByFragmentP95":0.09999999403953552},"ratio":1} |
| browser-errors | 真实 Chromium 无页面异常或控制台错误 | 通过 | {"basePageErrors":[],"scalePageErrors":[],"baseConsoleErrors":[],"scaleConsoleErrors":[]} |

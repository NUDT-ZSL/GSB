# 拆除构件检索工作台 · 真实浏览器验收报告

- 生成时间：2026-12-10T00:29:31.647Z
- 构建：DWB-c5e63cfca190
- 浏览器：Chromium 159.0.8154.6
- Chromium：/home/liang/.feedback/runtime-home/a35962ed02dba59c4327e3d71a43439a816b0573acbeeeb1022f6fa6b6077547/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome
- 采样配置：每格 24 次导航 × 6 次展开

## 门禁结论

- 总体：✅ PASS
- 检查项：89/89 通过

## 矩阵指标

| 台账 | 网络 | 视口 | 展开 p95 | 最大 | 首帧比最小 | 首屏 KiB 最大 | 未呈现占比最大 | 可筛选 p95 | 长任务最大 | 帧间隔 p95 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| base | normal | tablet | 28.5ms | 90.3ms | 1 | 20.86 | 0.00% | 87.4ms | 0ms | 16.700000000000273ms |
| base | normal | desktop | 28.7ms | 29.4ms | 1 | 20.86 | 0.00% | 86.6ms | 0ms | 16.700000000000273ms |
| base | restricted | tablet | 228.9ms | 241.4ms | 1 | 20.86 | 0.00% | 843.7ms | 0ms | 16.700000000000728ms |
| base | restricted | desktop | 228.8ms | 258.3ms | 1 | 20.86 | 0.00% | 842ms | 0ms | 16.799999999999272ms |
| triple | normal | tablet | 28.3ms | 37.2ms | 1 | 32.26 | 0.00% | 91.7ms | 0ms | 16.799999999999955ms |
| triple | normal | desktop | 28.8ms | 32.3ms | 1 | 32.26 | 0.00% | 82.9ms | 0ms | 16.799999999999727ms |
| triple | restricted | tablet | 233.9ms | 238.9ms | 1 | 32.26 | 0.00% | 973.2ms | 0ms | 16.799999999999272ms |
| triple | restricted | desktop | 231.2ms | 237.3ms | 1 | 32.26 | 0.00% | 974.1ms | 0ms | 16.700000000000728ms |

## 边界与字段一致性

- 空检索：{"query":"ZZ-EMPTY-NO-MATCH-2026","countText":"0","rows":0}
- 单构件：PASS（r-base-edge-single）
- 重复编号条目：9 条，错配 0 条
- base：核对 240/240 条、2880/2880 个字段检查，错配 0，点击失败 0，照片尺寸失败 0
- triple：核对 720/720 条、8640/8640 个字段检查，错配 0，点击失败 0，照片尺寸失败 0

## 规模与内存

- 展开 p95 增长上限比值：1.022 / 1.6
- 可筛选 p95 增长上限比值：1.157 / 1.5
- 三倍量渲染进程峰值 RSS：289.2 MiB / 512 MiB；进程树合计 868.7 MiB（共享页重复计数，仅记录）
- 视口/网络切换：PASS，切换后展开 207.9999999970198ms

## 检查明细

- ✅ 找到可用真实 Chromium — /home/liang/.feedback/runtime-home/a35962ed02dba59c4327e3d71a43439a816b0573acbeeeb1022f6fa6b6077547/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome
- ✅ [R1] base/normal/tablet 首次展开 p95≤400ms — p95=28.5 firstP95=28.9 max=90.3 n=144
- ✅ [R1] base/normal/tablet 展开最大时延≤2500ms — max=90.3ms
- ✅ [R1] base/normal/tablet 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] base/normal/tablet 首屏实际下载≤900KiB — max=20.86 KiB
- ✅ [R2] base/normal/tablet 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R4] base/normal/tablet 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] base/normal/tablet 交互帧间隔 p95≤50ms — p95=16.700000000000273 max=16.8 frames=182
- ✅ [R7] base/normal/tablet 展开/收起后列表数量与位置稳定 — before=240/240 after=240/240 layoutStable=true
- ✅ [R8] base/normal/tablet 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] base/normal/desktop 首次展开 p95≤400ms — p95=28.7 firstP95=28.1 max=29.4 n=144
- ✅ [R1] base/normal/desktop 展开最大时延≤2500ms — max=29.4ms
- ✅ [R1] base/normal/desktop 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] base/normal/desktop 首屏实际下载≤900KiB — max=20.86 KiB
- ✅ [R2] base/normal/desktop 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R4] base/normal/desktop 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] base/normal/desktop 交互帧间隔 p95≤50ms — p95=16.700000000000273 max=16.8 frames=182
- ✅ [R7] base/normal/desktop 展开/收起后列表数量与位置稳定 — before=240/240 after=240/240 layoutStable=true
- ✅ [R8] base/normal/desktop 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] base/restricted/tablet 首次展开 p95≤1200ms — p95=228.9 firstP95=229.4 max=241.4 n=144
- ✅ [R1] base/restricted/tablet 展开最大时延≤2500ms — max=241.4ms
- ✅ [R1] base/restricted/tablet 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] base/restricted/tablet 首屏实际下载≤900KiB — max=20.86 KiB
- ✅ [R2] base/restricted/tablet 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R3] base/restricted/tablet 受限网络列表可筛选 p95≤3000ms — p95=843.7 max=880.6
- ✅ [R4] base/restricted/tablet 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] base/restricted/tablet 交互帧间隔 p95≤50ms — p95=16.700000000000728 max=16.8 frames=313
- ✅ [R7] base/restricted/tablet 展开/收起后列表数量与位置稳定 — before=240/240 after=240/240 layoutStable=true
- ✅ [R8] base/restricted/tablet 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] base/restricted/desktop 首次展开 p95≤1200ms — p95=228.8 firstP95=229.3 max=258.3 n=144
- ✅ [R1] base/restricted/desktop 展开最大时延≤2500ms — max=258.3ms
- ✅ [R1] base/restricted/desktop 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] base/restricted/desktop 首屏实际下载≤900KiB — max=20.86 KiB
- ✅ [R2] base/restricted/desktop 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R3] base/restricted/desktop 受限网络列表可筛选 p95≤3000ms — p95=842 max=854.7
- ✅ [R4] base/restricted/desktop 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] base/restricted/desktop 交互帧间隔 p95≤50ms — p95=16.799999999999272 max=16.8 frames=317
- ✅ [R7] base/restricted/desktop 展开/收起后列表数量与位置稳定 — before=240/240 after=240/240 layoutStable=true
- ✅ [R8] base/restricted/desktop 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] triple/normal/tablet 首次展开 p95≤400ms — p95=28.3 firstP95=28.7 max=37.2 n=144
- ✅ [R1] triple/normal/tablet 展开最大时延≤2500ms — max=37.2ms
- ✅ [R1] triple/normal/tablet 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] triple/normal/tablet 首屏实际下载≤900KiB — max=32.26 KiB
- ✅ [R2] triple/normal/tablet 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R4] triple/normal/tablet 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] triple/normal/tablet 交互帧间隔 p95≤50ms — p95=16.799999999999955 max=16.8 frames=197
- ✅ [R7] triple/normal/tablet 展开/收起后列表数量与位置稳定 — before=720/720 after=720/720 layoutStable=true
- ✅ [R8] triple/normal/tablet 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] triple/normal/desktop 首次展开 p95≤400ms — p95=28.8 firstP95=28.7 max=32.3 n=144
- ✅ [R1] triple/normal/desktop 展开最大时延≤2500ms — max=32.3ms
- ✅ [R1] triple/normal/desktop 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] triple/normal/desktop 首屏实际下载≤900KiB — max=32.26 KiB
- ✅ [R2] triple/normal/desktop 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R4] triple/normal/desktop 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] triple/normal/desktop 交互帧间隔 p95≤50ms — p95=16.799999999999727 max=16.8 frames=195
- ✅ [R7] triple/normal/desktop 展开/收起后列表数量与位置稳定 — before=720/720 after=720/720 layoutStable=true
- ✅ [R8] triple/normal/desktop 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] triple/restricted/tablet 首次展开 p95≤1200ms — p95=233.9 firstP95=228.7 max=238.9 n=144
- ✅ [R1] triple/restricted/tablet 展开最大时延≤2500ms — max=238.9ms
- ✅ [R1] triple/restricted/tablet 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] triple/restricted/tablet 首屏实际下载≤900KiB — max=32.26 KiB
- ✅ [R2] triple/restricted/tablet 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R3] triple/restricted/tablet 受限网络列表可筛选 p95≤3000ms — p95=973.2 max=980.9
- ✅ [R4] triple/restricted/tablet 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] triple/restricted/tablet 交互帧间隔 p95≤50ms — p95=16.799999999999272 max=16.8 frames=326
- ✅ [R7] triple/restricted/tablet 展开/收起后列表数量与位置稳定 — before=720/720 after=720/720 layoutStable=true
- ✅ [R8] triple/restricted/tablet 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R1] triple/restricted/desktop 首次展开 p95≤1200ms — p95=231.2 firstP95=228.4 max=237.3 n=144
- ✅ [R1] triple/restricted/desktop 展开最大时延≤2500ms — max=237.3ms
- ✅ [R1] triple/restricted/desktop 完整内容首帧比例≥60% — minRatio=1
- ✅ [R2] triple/restricted/desktop 首屏实际下载≤900KiB — max=32.26 KiB
- ✅ [R2] triple/restricted/desktop 首屏未呈现资源占比≤25% — ratio=0 bytes=0
- ✅ [R3] triple/restricted/desktop 受限网络列表可筛选 p95≤3000ms — p95=974.1 max=996.2
- ✅ [R4] triple/restricted/desktop 连续展开最长任务≤150ms — maxLongTask=0ms over=0
- ✅ [R4] triple/restricted/desktop 交互帧间隔 p95≤50ms — p95=16.700000000000728 max=16.8 frames=331
- ✅ [R7] triple/restricted/desktop 展开/收起后列表数量与位置稳定 — before=720/720 after=720/720 layoutStable=true
- ✅ [R8] triple/restricted/desktop 无页面错误且场景完成 — loadErrors=0 consoleErrors=0 opens=144
- ✅ [R6] 空检索显示空态且无列表行 — {"query":"ZZ-EMPTY-NO-MATCH-2026","countText":"0","rows":0}
- ✅ [R6] 单构件结果唯一且字段一致 — r-base-edge-single mismatches=[]
- ✅ [R6] 重复编号每条按台账行结论一致 — r-base-dup-a-1:可直接再利用 | r-base-dup-a-2:修复后可再利用 | r-base-dup-a-3:建议拆除废弃 | r-base-dup-a-1:可直接再利用 | r-base-dup-a-2:修复后可再利用 | r-base-dup-a-3:建议拆除废弃 | r-base-dup-a-1:可直接再利用 | r-base-dup-a-2:修复后可再利用 | r-base-dup-a-3:建议拆除废弃
- ✅ [R6] 边界形态受限平板展开 p95≤1200ms 且 max≤2500ms — p95=229.7 max=229.7 n=12
- ✅ [R6] 边界形态首屏字节与未呈现占比仍达标 — maxKiB=20.86 ratioMax=0
- ✅ [R6] 边界流程无错误 — []
- ✅ [R4] base 面板尺寸/材料/结论等逐字段零错配 — checked=240/240 fields=2880/2880 mismatches=0 clickFailures=0 photoFailures=0
- ✅ [R4] triple 面板尺寸/材料/结论等逐字段零错配 — checked=720/720 fields=8640/8640 mismatches=0 clickFailures=0 photoFailures=0
- ✅ [R8] 同产物切换平板视口与受限网络后仍可展开 — switched=207.9999999970198ms ratio=1
- ✅ [R5] 三倍量渲染进程峰值常驻内存≤512MiB — renderer=289.2MiB tree=868.7MiB
- ✅ [R5] 三倍量首次展开 p95 增幅≤1.6× — {"normal/tablet":0.993,"normal/desktop":1.003,"restricted/tablet":1.022,"restricted/desktop":1.01}
- ✅ [R5] 三倍量首屏可读/可筛选 p95 增幅≤1.5× — {"normal/tablet":1.049,"normal/desktop":0.957,"restricted/tablet":1.153,"restricted/desktop":1.157}

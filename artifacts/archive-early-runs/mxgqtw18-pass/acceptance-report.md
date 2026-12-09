# 盲文版面预览两档交付验收报告

- 生成时间：2026-12-09T23:14:22.809Z
- 总体裁定：**PASS · 两档可交付**
- Chromium：159.0.8154.6 @ `/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`
- Node：v20.19.5 / linux x64
- 当前构建：`braille-240-ab4afe4c6a-baefbff6-mxgqtw18`
- 样例指纹：`ab4afe4c6a0abb601cdd31dd`；240 行 / 60 注音
- IME 序列：84 会话（60 候选上屏 / 24 取消）

## 主要指标

| 轮次 | 首正确点阵 ms | 未样式化窗口 ms | 首屏字体+图例 KiB | IME p95 ms | IME max ms | >60ms 占比 | CLS | 行跳变 | 结论 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 6 Mbps / RTT 150 ms / 240 行 | 562.7 | 0.0 | 5.083 | 24.5 | 33.2 | 0.00% | 0 | 0 | PASS |
| 1 Mbps / RTT 150 ms / 240 行 | 723.7 | 0.0 | 5.083 | 24.6 | 33.2 | 0.00% | 0 | 0 | PASS |
| 1 Mbps / RTT 150 ms / 720 行（三倍） | 728.6 | 0.0 | 5.083 | 21.4 | 66 | 1.19% | 0 | 0 | PASS |

## 三倍 / 1 Mbps 对照增幅

- 首条目正确点阵时刻倍率：1.295（上限 1.55，允许增幅 55%）→ PASS
- IME 上屏延迟 p95 倍率：0.874（上限 1.65，允许增幅 65%）→ PASS
- 首屏字体与图例字节倍率：1.000（上限 1.4，允许增幅 40%）→ PASS

## 组合与取消阶段输出

每会话一行写入 `artifacts/raw/ime-events-<scenario>.jsonl`；每次 compositionupdate 的帧延迟写入 `artifacts/raw/ime-update-samples-<scenario>.jsonl`。下表为主轮 `baseline-6m-240` 的分阶段汇总。

| 阶段 | 会话数 | p50 ms | p95 ms | max ms | >60ms | 平均 CLS 增量 | 行跳变 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 候选选择上屏 | 60 | 8.9 | 15.8 | 17.9 | 0 | 0.000000 | 0 |
| 取消组合回退 | 24 | 16.5 | 25.1 | 33.2 | 0 | 0.000000 | 0 |
| 全部终端画面更新 | 84 | 9 | 24.5 | 33.2 | 0 | 0.000000 | 0 |

- 全部 compositionupdate 帧延迟样本：n=521，p95=33 ms，max=33.7 ms。
- 交互窗口 CLS：0（其中近期输入排除后 0）；最大区域几何位移 0 px；最大当前行/滚动位移 0 px。

## 字体与图例抵达时序归属

### 6 Mbps / RTT 150 ms / 240 行

| 资源 | 角色 | 声明字节 | 浏览器传输字节(RT) | CDP 字节 | requestStart | responseEnd | 发起方 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `/resources/fonts/braille-subset.woff2` | braille-font | 3764 | 4064 | 4019 | 161.9 | 328.7 | link |
| `/resources/legend/dot-matrix-legend.svg` | dot-matrix-legend | 2858 | 1141 | 1122 | 162.5 | 318.8 | link |
| `/resources/legend/pagination-legend.svg` | pagination-legend-lazy | 1740 | 1087 | 1068 | 33393 | 33546.9 | img |

- FCP=572 ms；首个正确点阵标记=562.7 ms；字体生效=341.70000000298023 ms；未样式化窗口=0 ms。
- 字体 responseEnd=328.7 ms，相对 FCP -243.3 ms；点阵图例 responseEnd=318.8 ms，相对首正确点阵 -243.9 ms。
- 分页图例首屏请求数=0，首屏字节=0；展开后请求字节=1087。

### 1 Mbps / RTT 150 ms / 240 行

| 资源 | 角色 | 声明字节 | 浏览器传输字节(RT) | CDP 字节 | requestStart | responseEnd | 发起方 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `/resources/fonts/braille-subset.woff2` | braille-font | 3764 | 4064 | 4019 | 170.9 | 417.7 | link |
| `/resources/legend/dot-matrix-legend.svg` | dot-matrix-legend | 2858 | 1141 | 1122 | 171.4 | 370 | link |
| `/resources/legend/pagination-legend.svg` | pagination-legend-lazy | 1740 | 1087 | 1068 | 33767 | 33922.1 | img |

- FCP=732 ms；首个正确点阵标记=723.7 ms；字体生效=480.30000000074506 ms；未样式化窗口=0 ms。
- 字体 responseEnd=417.7 ms，相对 FCP -314.3 ms；点阵图例 responseEnd=370 ms，相对首正确点阵 -353.7 ms。
- 分页图例首屏请求数=0，首屏字节=0；展开后请求字节=1087。

### 1 Mbps / RTT 150 ms / 720 行（三倍）

| 资源 | 角色 | 声明字节 | 浏览器传输字节(RT) | CDP 字节 | requestStart | responseEnd | 发起方 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `/resources/fonts/braille-subset.woff2` | braille-font | 3764 | 4064 | 4019 | 171.6 | 418.8 | link |
| `/resources/legend/dot-matrix-legend.svg` | dot-matrix-legend | 2858 | 1141 | 1122 | 172.5 | 358.9 | link |
| `/resources/legend/pagination-legend.svg` | pagination-legend-lazy | 1740 | 1087 | 1068 | 37668.8 | 37827.7 | img |

- FCP=744 ms；首个正确点阵标记=728.6 ms；字体生效=481 ms；未样式化窗口=0 ms。
- 字体 responseEnd=418.8 ms，相对 FCP -325.2 ms；点阵图例 responseEnd=358.9 ms，相对首正确点阵 -369.7 ms。
- 分页图例首屏请求数=0，首屏字节=0；展开后请求字节=1087。

## 归因结论

缺字方框对应盲文字体资源（本工程为首屏 `braille-subset.woff2`；旧版完整字体或与 JS/数据争抢的字体请求）晚于含 U+2800 字符的首次绘制。当前实现用 `<link rel=preload>` 提前发起 3.7 KB 子集，CSS `@font-face font-display: swap`，而六点点阵由固定 CSS Grid 圆点独立绘制并逐点自检，因此字体迟到不会使首条目点阵不正确。

整页重排并丢失当前点校行对应旧实现在 `document.fonts.ready`/字体加载完成后执行全量 `renderAll()`，并重置列表、滚动或选中行；点阵图例或多张贴图晚到后替换/插入节点也会挤动图例。当前 `src/main.ts` 先渲染首块并记录 `E001`，字体 Promise 只更新状态，不触发列表重建；`src/ime-controller.ts` 只切换固定 12 格矩阵的 `is-on` 类名，候选条与图例尺寸预留，分页图例仅在点击展开后加载。

## 构建与复验

- 工程根：`/home/liang/feedback/uid42a8691e-default-1273`
- Git HEAD：`9074a15f6cf8aeef4d6c9be0d50cc6de766d7013`，工作区脏标记：是（含本次新增工程与证据）
- `resources/fonts/FONT-PROVENANCE.txt` 402B/462657bc97ce；`resources/fonts/braille-subset.woff2` 3764B/ba9c79fabda9；`resources/legend/dot-matrix-legend.svg` 2858B/f4ae6a234df8；`resources/legend/pagination-legend.svg` 1740B/558e337af35c
- dist/index.html SHA256=`f0e845994e6a1415ba53f41a03ac1f97c320883f98c49aa1d0db30f999c80be1`；引用产物 /assets/index-DHMmv-EM.js, /assets/style-A5PniSIQ.css。
- 复验命令：`npm run build && npm run acceptance`；验收器为每轮启动独立本地静态服务与全新 Chromium profile，CDP 设定对应带宽/150 ms RTT 并禁用缓存。
- 全部原始观测保留在 `artifacts/raw/`，截图在 `artifacts/screenshots/`；事件记录按固定 84 会话与至多 2000 条更新样本环形截断，异常条目增多不会使单次输出无限增长。

## 门禁明细

### 6 Mbps / RTT 150 ms / 240 行
- [x] first-correct-dot <=2000ms：observed=562.7 limit=2000 ms
- [x] unstyled-window <=300ms：observed=0 limit=300 ms
- [x] first-screen font+legend bytes <=420KiB：observed=5205 limit=430080 bytes
- [x] pagination legend first-screen initiated bytes = 0：observed={"requests":0,"bytes":0} limit={"requests":0,"bytes":0}
- [x] IME terminal response p95 <=60ms：observed=24.5 limit=60 ms
- [x] IME terminal max <=220ms：observed=33.2 limit=220 ms
- [x] over-60ms session ratio <=3%：observed=0 limit=0.03 ratio
- [x] IME CLS total <=0.1：observed=0 limit=0.1 cls
- [x] current row jump count = 0：observed={"count":0,"maxPx":0} limit={"count":0,"maxPx":1}
- [x] fallback IME p95 <=80ms：observed=24.5 limit=80 ms
- [x] batch fully rendered：observed={"ready":{"ready":true,"totalEntries":240,"renderedEntries":240,"chunksLoaded":4,"chunksTotal":4,"activeRowId":"E001","error":null},"domRows":240,"expected":240} limit={"renderedEntries":240,"domRows":240}
- [x] first entry matrix self-verification：observed={"ok":true,"verifiedDots":72,"mismatches":[]} limit={"ok":true,"verifiedDots":72}
- [x] all IME preview signatures match recorded cells：observed={"correct":84,"total":84,"mismatches":[]} limit={"correct":84}
- [x] no failed HTTP resources：observed=[] limit=[]
- [x] no browser console errors：observed={"consoleErrors":[],"pageErrors":[]} limit=[]
- [x] lazy pagination legend loaded only after expansion：observed={"legendLoad":{"requestedAt":33390.8,"complete":true,"naturalWidth":560},"pagination":{"startTime":33391.3,"requestStart":33393,"responseStart":33543.2,"responseEnd":33546.9,"transferSize":1087,"encodedBodySize":787,"decodedBodySize":1740,"initiatorType":"img","protocol":"http/1.1"},"domNaturalWidth":560} limit={"complete":true,"naturalWidth":560}
- [x] Chinese CJK font available for sample and UI glyphs：observed={"cjkNoto":true,"cjkWenQuanYi":true,"fontConfig":"/home/liang/feedback/uid42a8691e-default-1273/artifacts/fontconfig/fonts.conf"} limit={"cjkAvailable":true}
### 1 Mbps / RTT 150 ms / 240 行
- [x] first-correct-dot <=2000ms：observed=723.7 limit=2000 ms
- [x] unstyled-window <=300ms：observed=0 limit=300 ms
- [x] first-screen font+legend bytes <=420KiB：observed=5205 limit=430080 bytes
- [x] pagination legend first-screen initiated bytes = 0：observed={"requests":0,"bytes":0} limit={"requests":0,"bytes":0}
- [x] IME terminal response p95 <=60ms：observed=24.6 limit=60 ms
- [x] IME terminal max <=220ms：observed=33.2 limit=220 ms
- [x] over-60ms session ratio <=3%：observed=0 limit=0.03 ratio
- [x] IME CLS total <=0.1：observed=0 limit=0.1 cls
- [x] current row jump count = 0：observed={"count":0,"maxPx":0} limit={"count":0,"maxPx":1}
- [x] fallback IME p95 <=80ms：observed=24.6 limit=80 ms
- [x] batch fully rendered：observed={"ready":{"ready":true,"totalEntries":240,"renderedEntries":240,"chunksLoaded":4,"chunksTotal":4,"activeRowId":"E001","error":null},"domRows":240,"expected":240} limit={"renderedEntries":240,"domRows":240}
- [x] first entry matrix self-verification：observed={"ok":true,"verifiedDots":72,"mismatches":[]} limit={"ok":true,"verifiedDots":72}
- [x] all IME preview signatures match recorded cells：observed={"correct":84,"total":84,"mismatches":[]} limit={"correct":84}
- [x] no failed HTTP resources：observed=[] limit=[]
- [x] no browser console errors：observed={"consoleErrors":[],"pageErrors":[]} limit=[]
- [x] lazy pagination legend loaded only after expansion：observed={"legendLoad":{"requestedAt":33764.8,"complete":true,"naturalWidth":560},"pagination":{"startTime":33765.2,"requestStart":33767,"responseStart":33917.1,"responseEnd":33922.1,"transferSize":1087,"encodedBodySize":787,"decodedBodySize":1740,"initiatorType":"img","protocol":"http/1.1"},"domNaturalWidth":560} limit={"complete":true,"naturalWidth":560}
- [x] Chinese CJK font available for sample and UI glyphs：observed={"cjkNoto":true,"cjkWenQuanYi":true,"fontConfig":"/home/liang/feedback/uid42a8691e-default-1273/artifacts/fontconfig/fonts.conf"} limit={"cjkAvailable":true}
### 1 Mbps / RTT 150 ms / 720 行（三倍）
- [x] first-correct-dot <=2000ms：observed=728.6 limit=2000 ms
- [x] unstyled-window <=300ms：observed=0 limit=300 ms
- [x] first-screen font+legend bytes <=420KiB：observed=5205 limit=430080 bytes
- [x] pagination legend first-screen initiated bytes = 0：observed={"requests":0,"bytes":0} limit={"requests":0,"bytes":0}
- [x] IME terminal response p95 <=60ms：observed=21.4 limit=60 ms
- [x] IME terminal max <=220ms：observed=66 limit=220 ms
- [x] over-60ms session ratio <=3%：observed=0.0119 limit=0.03 ratio
- [x] IME CLS total <=0.1：observed=0 limit=0.1 cls
- [x] current row jump count = 0：observed={"count":0,"maxPx":0} limit={"count":0,"maxPx":1}
- [x] fallback IME p95 <=80ms：observed=21.4 limit=80 ms
- [x] batch fully rendered：observed={"ready":{"ready":true,"totalEntries":720,"renderedEntries":720,"chunksLoaded":12,"chunksTotal":12,"activeRowId":"E001","error":null},"domRows":720,"expected":720} limit={"renderedEntries":720,"domRows":720}
- [x] first entry matrix self-verification：observed={"ok":true,"verifiedDots":72,"mismatches":[]} limit={"ok":true,"verifiedDots":72}
- [x] all IME preview signatures match recorded cells：observed={"correct":84,"total":84,"mismatches":[]} limit={"correct":84}
- [x] no failed HTTP resources：observed=[] limit=[]
- [x] no browser console errors：observed={"consoleErrors":[],"pageErrors":[]} limit=[]
- [x] lazy pagination legend loaded only after expansion：observed={"legendLoad":{"requestedAt":37631.4,"complete":true,"naturalWidth":560},"pagination":{"startTime":37645,"requestStart":37668.8,"responseStart":37819.6,"responseEnd":37827.7,"transferSize":1087,"encodedBodySize":787,"decodedBodySize":1740,"initiatorType":"img","protocol":"http/1.1"},"domNaturalWidth":560} limit={"complete":true,"naturalWidth":560}
- [x] Chinese CJK font available for sample and UI glyphs：observed={"cjkNoto":true,"cjkWenQuanYi":true,"fontConfig":"/home/liang/feedback/uid42a8691e-default-1273/artifacts/fontconfig/fonts.conf"} limit={"cjkAvailable":true}

聚合门禁：scale3-1m first ratio <=1.55=PASS；scale3-1m IME p95 ratio <=1.65=PASS；scale3-1m critical bytes ratio <=1.40=PASS；all scenario gates pass=PASS

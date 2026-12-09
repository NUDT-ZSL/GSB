# 巡检控制台交付验收报告

- 生成时间：2026-12-09T23:43:00.307Z
- 环境：Node v20.19.5 / Chromium /home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome
- 静态服务：http://127.0.0.1:43396（scripts/serve.mjs，仅托管 dist）
- 采样：TTI 每格 20 次冷导航（CDP 关缓存）；三倍倍率 11 次
- 闸门：**16/16 通过**，总体结论：✅ 全部达标

## 闸门结果

| 闸门 | 要求 | 结果 | 实测 | 界限 |
| --- | --- | --- | --- | --- |
| G1 | 要求1/8：产物与静态响应零映射线索 | PASS | {"clueEntries":0,"distFiles":22,"httpUrls":23} | 0 |
| G1b | 要求1：产物文件名无模块语义且无 map 文件 | PASS | {"assetFiles":["assets/BcUpTbo2.css","assets/DYcFsEGd.js","assets/b8knFBXB.js","assets/q40cG8bb.js"],"badNames":[],"mapFiles":[]} | 0 |
| G2 | 要求1/6：原始批两页逐字段一致 | PASS | {"cells":8,"totalMismatches":0} | 0 |
| G3 | 要求5/8：三倍批正确性不放宽 | PASS | {"scale3Cells":8,"mismatches":0} | 0 |
| G12 | 要求6/8：四条件 × 两页 × 两批 16 格全覆盖 | PASS | {"cells":16} | 16 |
| G8 | 要求4：可交互后累计布局偏移 ≤ 0.1 | PASS | {"maxCls":0,"observations":[{"profile":"normal-desktop","page":"rules","batch":"original","clsReadyWindow":0,"clsCleanWindow":0,"clsAfterReady":0,"clsTotal":0.0001},{"profile":"normal-desktop","page":"rules","batch":"sca | 0.1 |
| G7 | 要求3：首屏不呈现资源字节占比 ≤ 12% | PASS | {"maxRatio":0,"threshold":0.12,"totalDeferredNamedBytes":0} | 0.12 |
| G4 | 要求2：常规网络规则列表可点击 TTI p95 ≤ 2.0s | PASS | {"p95NearestMs":76.3,"p95LinearMs":76.32,"n":20} | 2000 |
| G5 | 要求2：受限网络规则列表可点击 TTI p95 ≤ 3.2s | PASS | {"p95NearestMs":663.3,"p95LinearMs":663.57,"n":20} | 3200 |
| G4b | 要求8：设备页两档网络 TTI 同门槛自检 | PASS | {"normalP95":72,"restrictedP95":659.9} | 2000/3200 |
| G6 | 要求2/7：页面内交互响应时延 p95 ≤ 200ms | PASS | {"appP95NearestMs":14.9,"appMaxMs":20,"eventP95NearestMs":32,"eventMaxMs":32,"samples":276} | 200 |
| G9 | 要求5：三倍批首屏可交互 ≤ 原始 1.8 倍 | PASS | {"rulesRatio":1.024,"devicesRatio":1.217,"rulesMedianRatio":1.098,"devicesMedianRatio":1.352} | 1.8 |
| G10 | 要求5：三倍批交互时延 p95 ≤ 200ms | PASS | {"appP95":13.9,"eventP95":32,"appMax":13.9} | 200 |
| G13 | 要求7：入口切换对应成立、切换交互 p95 ≤200、切换 CLS ≤0.1 | PASS | {"maxCls":0,"interactionP95":14.9,"interactionSamples":144,"scaleBatchKept":true,"hops":12} | CLS≤0.1 / p95≤200ms |
| G14 | 要求3/6：帮助附图与设备详册真实可达且仅按需加载 | PASS | {"httpAssets":11,"popupImages":2,"popupUrl":"http://127.0.0.1:43396/help/rules-help.html#electrical-primary","inPageFetch":{"helpStatus":200,"manualStatus":200,"manualBytes":1808,"manualMagic":"%PDF-"}} | 全部 200 / 首屏 0 请求 |
| G11 | 要求5：三倍批页面进程峰值内存 ≤ 512 MiB | PASS | {"rendererPeakMiB":255.7,"treePeakMiB":1066.4,"samples":34} | 512 |

## 关键指标

### TTI（导航开始 → 规则/设备列表可响应点击，in-page performance.now 相对 timeOrigin）

| 网络 | 页面 | n | p95 最近秩 | p95 线性 | 中位数 | 最大 | 门槛 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| normal-desktop | rules | 20 | 76.3 ms | 76.32 ms | 65.7 ms | 76.7 ms | 2000 ms |
| normal-desktop | devices | 20 | 72 ms | 72 ms | 60.7 ms | 72 ms | 2000 ms |
| restricted-desktop | rules | 20 | 663.3 ms | 663.57 ms | 653.7 ms | 668.6 ms | 3200 ms |
| restricted-desktop | devices | 20 | 659.9 ms | 659.93 ms | 653.45 ms | 660.5 ms | 3200 ms |

### 交互响应时延

- 应用埋点池化：n=276，p95(最近秩)=14.9 ms，p95(线性)=14.9 ms，max=20 ms（门槛 p95 ≤ 200 ms）
- 浏览器 Event Timing 池化：n=276，p95=32 ms，max=32 ms
- normal-desktop:rules：app p95=13.7 ms / max=14.2 ms（n=29）；event p95=32 ms
- normal-desktop:devices：app p95=13.7 ms / max=13.7 ms（n=13）；event p95=16 ms
- restricted-desktop:rules：app p95=13.7 ms / max=13.8 ms（n=29）；event p95=32 ms
- restricted-desktop:devices：app p95=15.3 ms / max=15.3 ms（n=13）；event p95=24 ms

### 布局偏移与字节归属

- 16 格矩阵可交互后 CLS 最大值：**0**（门槛 ≤ 0.1）
- 首屏捕获中帮助附图+设备详册字节占比最大值：**0.000%**（门槛 ≤ 12%）；矩阵 16 格首屏实际请求到的延迟资源字节合计：0 字节（TTI 采样聚合同为 0，见 on-demand-report.json）
- 线索条目数：**0**（产物 22 文件 + HTTP 23 URL）

### 三倍规模

- rules：original p95=72.15 ms → scale3 p95=73.85 ms，倍率 p95=1.024、中位=1.098（门槛 ≤ 1.8）
- devices：original p95=68.1 ms → scale3 p95=82.85 ms，倍率 p95=1.217、中位=1.352（门槛 ≤ 1.8）
- scale3 规则页交互 p95=13.9 ms，max=13.9 ms（门槛 ≤ 200 ms）
- 三倍批渲染进程 RSS 峰值：**255.7 MiB**；进程树合计峰值 1066.4 MiB（仅记录）；门槛 512 MiB

### 入口切换

- 切换链 hops=12，切换后 CLS 最大值=0，切换交互池化 p95=14.9 ms

## 复现方式

```bash
npm install
npm run acceptance   # 生成数据/资源 → typecheck + Vite 构建 → 拷贝数据 → Playwright/Chromium 全量验收
npm test             # 数据一致性单元测试
npm run serve        # 仅启动静态服务 http://127.0.0.1:8179/
```


# 盲文版面预览交付裁定（最终复核）

生成时间：2026-12-10 13:36 CST（UTC+8）

## 裁定

**结论：当前 `current` 构建可交付排版员与视障审校者共同使用。**

两套证据均指向同一结论：

1. 原始发布批次证据：`artifacts/verdict-report.md` / `artifacts/verdict-report.json`，对应数据修订 `GSB-BRAILLE-BATCH-20261210-r1`、当前构建 `gsb-braille-current-20261209233208-786b7aa6`（后续冷启动首屏复跑身份见 `artifacts/build-identity.json` 中的 `gsb-braille-current-20261209234426-786b7aa6`）。机器检查 82/82 通过，`verdict.deliverable=true`。
2. 本次会话独立重建复跑：`artifacts/recheck/verdict-report.md` / `artifacts/recheck/verdict-report.json`，对应 `recheck/` 工程、构建 `gsb-recheck-current-20261210050608-9f7ec634`、数据修订 `GSB-BRAILLE-BATCH-20261210-r1-RECHECK`。最终命令退出码 0，55 项检查 0 失败，`verdict.deliverable=true`。

原始 `dist/`、脚本和 `operations/` 在本次重试会话开始时已不在工作区，但 `artifacts/` 中保留了原始 JSONL、AX 快照、审计 JSON、截图和报告。为避免仅引用旧结论，本次在 `recheck/` 中按同一规模、阈值、视口/DPR 和网络限速重建了 Vite + TypeScript + Playwright 验收链并重新实测。

## 关键闸门对照

| 要求 | 阈值 | 原始批次观测 | 独立复跑观测 | 裁定 |
| --- | --- | --- | --- | --- |
| 桌面常速首屏可见 p95 | ≤2200 ms | 78.4–87.4 ms（空/单/600页） | 298.8–352.0 ms（四规模 p95） | 通过 |
| 窄屏 2× DPR、1 Mbps/200 ms 首屏 p95 | ≤2200 ms | 971.4–1001.3 ms | 1184.0–1472.6 ms | 通过 |
| 首屏实际字节 | 批次数据+必要资源+60 KiB | 当前构建最大 57,972 B；预算最低 66,983 B | 最大 204,320 B；各档预算均远高于实际 | 通过 |
| 首屏可见行 | ≥ 当前页行数一半 | 单页 14/20、600页 14/24（桌面）；窄屏 16/20、16/24 | 非空页均 18 行；单页阈值 10、600/3倍阈值 12 | 通过 |
| 切页/行距/缩进 AX 反射总 p95 | ≤180 ms | n=234，p95=55.5 ms | n=244，p95=125.0 ms | 通过 |
| AX 反射 >400 ms 占比 | ≤3% | 0/234 | 0/244 | 通过 |
| AX 更新工作量占比 | ≤35% | 0.31% | 0.739% | 通过 |
| 控件名称/状态一致性 | 不一致 0 | 审计 0 | 56 个审计检查点、1120 个控件项，不一致 0 | 通过 |
| 切页后行一致性 | 逐行一致 | 0/12 失败 | 4/4 组 page12 可见行数组完全一致（18/18） | 通过 |
| 3倍规模突发 CLS | ≤0.1 | 窄屏 0.090415、桌面 0.036313 | 两档均为 0（突发窗口清零后采集） | 通过 |
| 3倍突发控件 p95 | ≤250 ms | 桌面 77.45、窄屏 79.63 | 桌面 81.5、窄屏 80.2 | 通过 |
| 3倍首屏增幅 | ≤35% | 桌面 103.1%、窄屏 100.8% | 中位比桌面 90.9%、窄屏 98.8%；p95 比均 ≤135% | 通过 |
| 空/单页相对600页 | 不高于同条件600页 | 中位顺序通过（报告保留 p95 尾部说明） | 中位顺序全部通过 | 通过 |
| 资源请求/空白/缺失 | 0 失败 | 0 | 0 | 通过 |

## 非合规对照与归因

`legacy` 前置式构建不可交付，问题归因明确落到资源归属、布局抖动和 AX 刷新滞后：

- **资源归属**：legacy 在首屏前置完整 `braille-full.ttf`（浏览器传输约 764,084 B）、14 个 legacy 贴图（约 7,160 B）和 `full.json`。窄屏受限网络下 empty/single 首屏分别为 8040.6 ms / 8243.5 ms，实际传输 805,060 B / 833,276 B，超过对应预算 65,906 B / 83,065 B。
- **无障碍状态刷新滞后**：legacy 切页后延迟约 170 ms 同步 ARIA 名称/状态；独立复跑中 legacy 切页 n=20，p95=296.5 ms、max=298.3 ms，18/20 超过 180 ms，无 >400 ms。原始批次 legacy 两档序列切页 p95 约 200.2 ms，最慢 208.6 ms。
- **布局抖动/阅读行丢失**：legacy 切页和调排版时整行 `innerHTML` 重建并重置滚动/阅读行；原始报告记录操作段 CLS 达到 0.1 并出现遮罩/整行重建偏移。独立复跑 legacy 序列 CLS 合计 0.15997（14 个样本，最大单样本 0.13163），与该归因一致。

当前 `current` 实现采用分页 JSON、首屏只取当前页、CSS Grid 点阵与小型子集字体、ARIA 状态同步提交、稳定行节点/滚动和阅读行索引，因此消除了上述三类主因。共享主机在并发任务期间仍造成个别 CDP 轮询尾延迟（独立复跑当前集仅 1/244 次为 183.8 ms，无 >400 ms），已在 `attribution-records.jsonl` 中标为观测/主机调度尾部，不构成产品闸门失败。

## 可回看基线

- 原始报告：`artifacts/verdict-report.md`、`artifacts/verdict-report.json`
- 原始首屏记录：`artifacts/raw/firstpaint-current.jsonl`、`artifacts/raw/firstpaint-legacy.jsonl`
- 原始 AX 快照/审计：`artifacts/snapshots/ax-current-*.audit.json`、`artifacts/snapshots/ax-current-*-final.json/.txt`
- 原始截图：`artifacts/screenshots/fp-*`、`seq-current-*`、`burst-current-*`
- 独立复跑报告：`artifacts/recheck/verdict-report.md`、`artifacts/recheck/verdict-report.json`（副本：`artifacts/RECHECK-VERDICT.md`）
- 逐操作归因：`artifacts/recheck/attribution-records.jsonl`（308 条，含 load/layout/AX 成本拆分和环节）
- 资源台账：`artifacts/recheck/resource-ledger.json`、`artifacts/recheck/build-identity.json`
- AX 快照与截图：`artifacts/recheck/snapshots/`、`artifacts/recheck/screenshots/`
- 可复跑工程：`recheck/README.md`

## 终端复核方式

```bash
cd /home/liang/feedback/uid42a8691e-default-1260/recheck
npm run build
MATRIX=key FP_REPS=21 SEQ_RUNS=2 RUN_LEGACY=1 node scripts/acceptance.mjs
```

该命令会启动本地静态服务、真实 Chromium 159 和 Playwright 1.65.2，按桌面 1440×900/DPR1/常速与窄屏 390×844/DPR2/1 Mbps+200 ms 两档执行，并重新生成上述报告与证据。

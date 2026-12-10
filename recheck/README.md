# 盲文版面预览独立复核工程

本目录是对 `artifacts/verdict-report.*` 中原始发布批次证据的独立可复跑重建。它使用同一组业务阈值、四档规模和两档必测终端/网络，重新生成确定性 JSON 版面、小型盲文字体子集、点阵贴图、Vite/TypeScript 构建和 Playwright/Chromium 验收器。

## 一键复跑

```bash
cd /home/liang/feedback/uid42a8691e-default-1260/recheck
npm run build
MATRIX=key FP_REPS=21 SEQ_RUNS=2 RUN_LEGACY=1 node scripts/acceptance.mjs
```

结果写入 `../artifacts/recheck/`，并复制 Markdown 到 `../artifacts/RECHECK-VERDICT.md`。

快速冒烟：

```bash
cd /home/liang/feedback/uid42a8691e-default-1260/recheck
ACCEPT_QUICK=1 MATRIX=key SEQ_RUNS=1 RUN_LEGACY=0 node scripts/acceptance.mjs
```

## 目录

- `scripts/generate-data.mjs`：生成 empty/single/p600/scale3 四档 JSON，规模为 1/1/600/1800 页、0/20/14400/43200 点阵行。
- `scripts/generate-assets.py`：生成首屏点阵 PNG、遗留全量贴图清单，并核对字体/素材哈希。
- `src/main.ts`、`src/styles.css`：当前合规实现与 legacy 对照行为分支。
- `operations/ops-sequence.txt`：73 步固定操作序列，覆盖切页、行距、缩进、焦点和开关。
- `scripts/acceptance.mjs`：Chromium 视口/DPR/网络限速、Resource Timing 字节、CDP AX 树、CLS、突发、行一致性和报告汇总。
- `dist/`、`dist-legacy/`：当前与遗留对照的 Vite 产物。

## 环境说明

- Node v20.19.5、Playwright Core 1.65.2、Chromium 159.0.8154.6。
- 当前机器的 Chromium 需要本地 NSPR/NSS 库；验收脚本会注入 `/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu`。
- 中文字体配置使用 `../artifacts/recheck/fontconfig/fonts.conf` 和本工程 `vendor/fonts/wqy-microhei.ttc`。
- `node_modules` 在本环境中符号链接到同机相邻任务的已安装依赖；新环境可直接 `npm install`。

## 结论

最终 tuned 运行退出码为 0：`artifacts/recheck/verdict-report.json` 中 55 项检查全部通过，AX 不一致 0，页 12 行一致性 4/4 匹配，R1–R8 量化闸门共同达标。遗留 profile 复现资源归属超限、切页 AX 刷新滞后和布局重建抖动。

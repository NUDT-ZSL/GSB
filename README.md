# GSB 字库资源版本编排与整代收敛演示台

本项目从空工作区构建一套字库换代资源编排服务和浏览器演示客户端，解决三类问题：发布产物名不稳定、资源代际无法逐项核对、浏览器步进后新旧字形卷/字重/码点片段混代。

核心保证：

- 每个资源标识都有确定性、全局唯一的发布产物名、SHA-256 摘要、所属代和可追溯冲突归类。
- 重复发布相同清单、摘要与依赖时，`releaseKey`、逐资源映射和按类型在用代结论完全一致。
- 浏览器一次步进先并发预载并校验目标代全部 mapped 产物，再原子切换活动注册表和可见 DOM；不整页重载、不清空页面、不隐藏演示内容。
- 跨代依赖通过稳定 `lineageId + 资源类型 + 目标代` 重写到同代产物；不完整依赖进入待裁定清单，但不拒绝整批发布。
- 内置 40/100/200/400 资源、2/6/12 代、空清单、单资源、全同摘要和 400/12 跨代压力语料。

## 环境

- Linux/WSL Ubuntu，Node.js `>= 20.19`，npm。
- TypeScript 已作为开发依赖；运行时无第三方服务依赖。
- 真实 Chromium：验收默认使用本机 Playwright Chromium `chromium-1255`，并自动补充 `/home/liang/.cache/gsb-browser-libs` 下的运行库；也可用 `CHROME_BIN=/path/to/chrome` 指定。

## 一键验证

```bash
npm install
npm run typecheck
npm test
npm run acceptance
```

`npm run acceptance` 会：

1. 编译 TypeScript；
2. 生成 9 个确定性语料清单和 1187 个资源产物；
3. 启动本地编排服务并通过 HTTP 发布全部清单；
4. 重复发布关键清单并比较逐资源映射；
5. 独立复核全部发布文件 SHA-256；
6. 用真实 Chromium 执行 40、400 和 400/12 压力三档浏览器步进；
7. 测量发布/浏览器耗时比、服务与页面进程峰值 RSS；
8. 写入 `artifacts/acceptance-report.json`、`artifacts/result.json`、`artifacts/acceptance-summary.md` 和截图。

完整链路可运行：

```bash
npm run verify
```

## 本地手动演示

```bash
npm run build
npm run generate
npm run publish -- --all data/corpus --release-root releases
npm run serve --port 4317
```

也可以直接运行 `npm run demo`，它会构建、生成、批量发布并启动服务。

打开压力批次（Release Key 以 `releases/*/release.json` 或 `artifacts/acceptance-report.json` 为准）：

```text
http://127.0.0.1:4317/?manifest=gsb-font-stress-400-g12-<fingerprint12>&from=11&to=12
```

页面加载后先显示第 11 代在用集合；点击“执行整代步进”后切换到第 12 代。页面顶部和“排印交付判定”按 `glyph-volume`、`weight-file`、`coverage-list` 分别显示在用代次、资源数、待裁定数和交付范围。底部 JSON 审计包含活动资源、混代、陈旧引用、逐项错配、隐藏卡片、网络请求字节和耗时。

不带 `manifest` 查询参数时，页面会调用 `/api/releases` 并选择最近发布批次。

## 目录

- `src/core/types.ts`：清单、映射、审计和报告类型。
- `src/core/normalize.ts`：兼容中文/英文/常见字段别名的清单归一化。
- `src/core/generation.ts`：世代解析与代际标记识别。
- `src/core/orchestrator.ts`：唯一产物命名、世代归属、摘要碰撞、跨代依赖重写和检查。
- `src/core/publisher.ts`：确定性发布目录、硬链接优先/字节回退、映射与报告落盘。
- `src/core/plan.ts`：浏览器目标代步进计划。
- `src/core/corpus-generator.ts` / `corpus-writer.ts`：验收语料生成与落盘。
- `src/core/server.ts`：静态产物托管与发布 API。
- `src/web/app.ts`：浏览器协调器、SHA-256 校验、原子提交、DOM 审计和演示 UI。
- `web/index.html`、`web/styles.css`、`web/fonts/NotoSansSC.ttf`：静态演示页与中文字体。
- `src/cli/generate.ts`、`publish.ts`、`serve.ts`、`bench.ts`、`acceptance.ts`：命令行入口。
- `tests/orchestrator.test.ts`：核心契约和边界测试。
- `scripts/smoke-browser.mjs`：单页冒烟探针。
- `docs/manifest-contract.md`：完整清单格式、API 与输出契约。
- `artifacts/acceptance-report.json`：最近一次机器验收的完整证据。
- `artifacts/acceptance-summary.md`：人类可读验收摘要。
- `artifacts/screenshots/`：初始与步进后真实 Chromium 截图。

## 最近验收结果

最近一次 `node dist/cli/acceptance.js` 结果为 `ok=true`、退出码 0：

- 9 份清单共 1187 个映射条目，重名产物占用为 0，缺失映射为 0，字段错误为 0。
- 6 组重复发布的逐资源映射差异为 0，结论一致，Release Key 稳定。
- 1187 个发布产物逐文件 SHA-256 复核 mismatch 为 0。
- 400/12 压力清单：8 条冲突（4 个摘要碰撞 + 4 个依赖不完整待裁定），冲突率 2.0%；4 个待裁定资源的 `dependencyComplete` 全为 false。
- 222 条完整跨代依赖全部按血缘重写；第 12 代 44 个 mapped 资源全部在浏览器在用，逐项错配为 0；字形卷 G12 共 18 项，码点覆盖 G12 共 13 项。
- 浏览器步进耗时比 400/40 为 `1.371x`；发布服务端编排耗时比为 `2.088x`，CLI 发布进程内核耗时比为 `2.176x`，均低于 `2.5x`。
- 峰值 RSS：编排服务 `75.0 MiB`；CLI 发布进程 40/400 为 `53.6/64.4 MiB`，增幅 `1.201x`；页面渲染进程 40/400 为 `213.1/227.3 MiB`，增幅 `1.067x`；400/12 压力页峰值 `265.1 MiB`，均低于 `384 MiB`。

上述结果来自最终代码状态下的 `npm run typecheck`、`npm test` 与 `node dist/cli/acceptance.js`；此前完整 `npm run verify` 也已通过。

性能数值随共享机器负载变化，完整原始样本和进程内存见 `artifacts/acceptance-report.json`；独立发布基准见 `artifacts/bench-report.json`。

## 业务要求映射

- 要求 1、6：`mapping.json` 为每个资源给出产物名、摘要、世代、状态和冲突分类；`conflicts.json` 与页面 Trace 面板给出原因和证据。
- 要求 2、5：`BrowserAudit` 记录 `mixedGenerationEntries`、`staleReferences`、`mismatches`、`hiddenActiveCards`、请求世代和字节；验收脚本断言全部为零。
- 要求 3：指纹只依赖清单语义、摘要和依赖；重复发布测试与验收比较规范化映射。
- 要求 4：`acceptance.ts` 同时测量发布和浏览器步进比值，并用 `/proc/<pid>/status` 的 `VmHWM` 与 Playwright CDP 进程信息测量峰值内存。
- 要求 7：`release.json`、每个 `generation-<n>.json` 和每条映射都带 `manifestId`、`manifestFingerprint`、`releaseKey`、世代索引/ID。
- 要求 8：页面和报告按 `glyph-volume`、`weight-file`、`coverage-list` 输出目标代次与交付范围。

## 实现说明

生成的 `.gfr` 产物是带格式魔数和版本的确定性 JSON 包，内含码点区间、字形记录、字重和样例文本；浏览器读取字节后先校验 SHA-256，再解码渲染。项目内 Noto Sans SC 仅用于页面和中文码点字形显示，不属于清单版本资源。

发布落盘优先使用同文件系统硬链接，避免复制小文件数据；跨设备或不支持硬链接时自动回退为字节写入。发布编排可使用清单中已声明的 64 位 SHA-256 快速路径，验收会独立读取全部落盘文件重新计算哈希。

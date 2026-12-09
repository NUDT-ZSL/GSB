历史地图研究与测绘档案共享平台的专题编辑流程里，研究员把地名注记、图幅编号与指向馆藏图幅的站内链接整理成富文本片段，经净化后渲染到对外共享专题页，同一批片段还会以只读快照与离线包分发。链接在跨系统流转中被多轮百分号编码、HTML 实体嵌套与协议相对写法叠加，编辑端预览看上去正常，投放后却出现部分图幅链接点击落到与声明不同的主机，另一些合法站内链接不可达或整段消失。平台工程师需要在真实 Chromium 中反复投放并从会话记录判断哪批片段可以对外共享，而不同批次的编码深度、片段组合与规模差异会让同一处理结果出现分歧，仅凭静态检查无法确定落点与保留结论。

运行条件：
运行环境为 WSL Ubuntu Linux，Node.js 与 TypeScript 工具链可用，Vite 与 Express 可从本地包仓库获取并用于前端工程构建与静态托管。
本地 Chromium 由 Playwright 驱动，可取得真实浏览器会话中的导航目标与请求主机记录。
输入片段批次、来源与声明目标路径清单、期望呈现对照、两档视口、两档带宽与片段量档位均为符合题面定义的本地资料，可在授权素材内自包含构造。

业务要求：
1. 在两档视口与两档带宽下，每个片段经再编码后的最终协议、主机与路径归属须逐条给出并与来源声明对照；多层编码嵌套由一层提高到三层、编码片段占比提高到四成时，越界落点条数为零，判定一致率不低于 99.9% 且偏差不集中于单一来源批次。
2. 合法片段的地名注记、图幅编号与站内链接目标在浏览器实际呈现中与期望对照逐字段一致，合法链接可点击且落地路径与声明相符，保留率不低于 98%；不得以内联转义、移除链接目标或整段丢弃换取越界落点归零。
3. 浏览器会话中指向授权范围外主机的请求数为零；为核验落点而发生的站内请求条数在同一片段批次内不得超过声明链接数，且会话中不得出现由片段内容触发的脚本执行事件。
4. 单批次片段处理耗时的中位数相对同轮不受控基线不高于 2 倍，浏览器进程峰值内存在三倍片段量档位下的增幅不超过片段量增幅的 1.5 倍；允许增加处理时间换取编码层级判定更完整，但耗时须保持在该倍数内，越界落点判定一致率不得因提速低于 99.5%。
5. 同一批片段与同一构建在重复运行中，越界落点条数、合法保留率、站外请求数与处理耗时所属判定分档保持一致，不得跨越对外共享的放行界限。
6. 逐片段记录须标明该链接在第几层解码后落到何处并对应回具体来源批次，使研究员可只退回归属明确的来源批次，而不必整体停用整个专题页或把可疑批次一并退掉。
7. 浏览器实际导航与请求归属说明须来自真实会话记录，且说明被访问页面确由当前 TypeScript 工程构建得到，使落点判定与合法保留率结论能被其他终端复核而不依赖编辑端预览。
8. 规模与网络档位记录须标明每轮所用视口、带宽与片段量档位，使三倍片段量与弱网条件下的耗时、内存与判定结论能对应到实际共享负载，便于在评审中重现。
9. 净化前后片段的文本、可见样式与链接目标须可供对照，合法注记在含特殊字符与嵌套标记时仍完整显示，异常片段被替换的范围须在对照中可辨认且不与合法保留混淆。

验收：
真实 Chromium 中越界落点归零、合法片段保留与站外请求为零共同成立，且耗时、内存与重复判定分档均在界限内。

---

## 交付工程与复现

本工作区已实现“语料生成 → 多层解码归属 → 白名单净化 → Vite/Express 构建托管 → 真实 Chromium 矩阵点击 → 性能/内存/重复核验 → 验收报告”的完整可复现流水线。

```bash
npm install
npm run verify
```

`npm run verify` 依次执行：

1. `npm run typecheck`：TypeScript 严格类型检查。
2. `npm run generate`：生成 10 个来源批次、100 条投放片段，以及 2000 条编码矩阵样本；三层/40% 编码压力场景精确包含 400 条编码片段。
3. `npm run core`：逐片段追踪 HTML 实体/百分号编码的每一层解码，判定协议、主机、路径与声明是否一致，并生成净化前后对照。
4. `npm run build`：构建当前 TypeScript + Vite 前端，写入 Express 数据视图、10 个只读批次快照、净化对照页、离线包和 `BUILD_MANIFEST.json`。
5. `npm run audit`：用 Playwright 驱动本地真实 Chromium，在 `1440×900` 与 `390×844`、宽带与弱网、基准 100 片段与三倍 300 片段共 8 轮中检查 DOM 字段、点击全部合法链接、记录导航/请求/脚本/金丝雀和截图，并检查离线包。
6. `npm run bench`：对比增强流水线与标准 HTML 解析基线的单批次中位数耗时；用两个独立 Chromium 实例测量 1×/3× 片段量的进程树峰值 RSS。
7. `npm run repeat`：两次核心判定哈希、两次处理分档，以及 3 次同构建真实浏览器重复投放。
8. `npm run report` 与 `npm run acceptance`：汇总 `artifacts/verdict.json` 和 `artifacts/ACCEPTANCE_REPORT.md`，独立校验阈值与证据文件。

## 关键代码

- `src/core/codec.ts`：多层编码解码轨迹、协议相对 URL 归一化、授权主机与 `/catalog/sheets/` 路径归属。
- `src/core/sanitize.ts`：无依赖白名单 HTML 净化、事件属性/危险标签移除、安全链接重写和可辨认隔离替换。
- `src/core/corpus.ts`：确定性来源批次、特殊字符注记、一层至三层编码、40% 编码占比和两档视口/带宽/规模矩阵。
- `src/core/browser-audit.ts`：真实会话采集、逐字段 DOM 对照、弹出页真实点击落地、批次请求配额和脚本事件判定。
- `src/server/archive-server.ts`：Express 静态托管 Vite 产物、图幅落地路由和安全响应头。
- `src/web/`：当前 TypeScript + Vite 专题页，浏览器内复用同一净化/归属核心。
- `scripts/`：生成、核心审计、构建、浏览器审计、基准、重复、报告和验收闸门。

## 证据位置

- `artifacts/ACCEPTANCE_REPORT.md`、`artifacts/verdict.json`：最终验收结论与逐项检查。
- `artifacts/link-attribution.jsonl`：每条记录的解码层级、最终协议/主机/路径、落点层、来源批次和裁定。
- `artifacts/sanitization-comparison.html`、`artifacts/sanitization-comparison.jsonl`：净化前后文本、样式、原始 href、最终 href 与替换范围。
- `artifacts/browser-audit.json`、`browser-rounds.jsonl`、`browser-requests.jsonl`、`browser-clicks.jsonl`、`browser-field-checks.jsonl`：真实 Chromium 会话记录。
- `artifacts/screenshots/`：八档视口/带宽/规模截图。
- `artifacts/benchmark.md`、`artifacts/repeat-check.md`、`artifacts/batch-rollback-plan.json`：性能内存、重复稳定性和按来源批次退回计划。
- `dist/app/`：当前构建与托管产物；`dist/offline-package/` 和 `artifacts/map-topic-offline-package.tar.gz`：只读离线分发物。

## 环境说明

- 本地 Chromium 位于 `~/.cache/ms-playwright/chromium-1255`；工程内置 `runtime/chromium-libs/` 提供其所需 NSS/NSPR 运行库。
- 中文字体使用 `/home/liang/.local/share/fonts` 中的 Noto Sans/Serif SC 与文泉驿微米黑；浏览器启动时会将该目录加入 `XDG_DATA_HOME`。
- 所有网络监听均绑定 `127.0.0.1`；页面和离线包不引用外部主机资源。

# 验收映射

`npm run acceptance` 依次执行生产构建、内核测试、Node 基准、全量审计、
公开产物线索审计与真实 Chromium 矩阵。所有检查必须同时为真。

| 业务要求 | 实现与证据 |
| --- | --- |
| 1. 逐条净化结构与承载归属一致；层数、实体层数、截断不翻转类别 | `adjudicateFragment` 纯函数；`audit-report.json` 的 verdict/placement mismatch 均为 0；乱序与深度收紧检查为 0 翻转 |
| 2. 三处可见文字与替代文本零偏差；零外联零执行 | `runPlacementMatrix` 逐片段重建三个独立 DOM 容器；Chromium 报告 `compactMismatches=0`、`matrixMismatches=0`、`external=0`、`scriptNodes=0` |
| 3. 对抗语料退回全覆盖，合法误退 ≤2；收紧深度后仍成立 | 生成器与 `audit-cli` 同时校验；基准/三倍合法误退 0，不可发布漏放 0；深度 3 层保持裁定类别与文字/替代文本/链接 |
| 4. 公开产物零内部映射线索，且与三处呈现同一产物 | `audit:dist` 扫描 `dist/`；验收报告与三处呈现均使用同一 `dist/`；source map/映射引用/内部线索均为 0 |
| 5. 三倍档受限网络 p95 ≤120 ms、峰值 RSS ≤384 MiB；或 ≤60 ms/≤512 MiB | Chromium 三倍档 p95 0.1 ms；渲染进程峰值 256.8–277.8 MiB；两组组合同时满足 |
| 6. 每条退回/改写可定位到四类原因与片段内位置 | 每条 issue 带 category、code、line、column、offset、token、suggestion；`untraceableIssues=0`；三档计数和等于总数 |
| 7. 每条片段附承载适用说明；编辑端可用但嵌入不适用不整条退回 | 每张卡片三个 pane 均显示“位置适用/位置不适用”与原因；SVG/样式片段在嵌入容器不适用但仍是 `release` |
| 8. 乱序/规模变化不翻转；深度上限收紧只在“不适用/可发布”间移动 | `audit-cli` 对 1000/3000 条乱序重算，`orderFlips=0`；深度 3 层 `depthFlips=0`；Chromium 深度收紧后计数与文字/替代文本/链接不变 |

## 代表性报告摘要

```
base-desktop-regular      1000  424/176/400   p95≈0.1ms  RSS≈207–215MiB  external=0
base-tablet-regular       1000  424/176/400   p95≈0.1ms  RSS≈207–215MiB  external=0
base-desktop-restricted   1000  424/176/400   p95≈0.1ms  RSS≈207–215MiB  external=0
triple-desktop-regular    3000 1272/528/1200  p95≈0.1ms  RSS≈257–281MiB  external=0
triple-tablet-regular     3000 1272/528/1200  p95≈0.1ms  RSS≈257–281MiB  external=0
triple-desktop-restricted 3000 1272/528/1200  p95≈0.1ms  RSS≈257–281MiB  external=0
```

公开产物：source map 0，映射引用 0，内部线索 0。

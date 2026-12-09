# 研究海报共享片段发布与验收

本工程把带内嵌 SVG、化学结构式文字块和目录锚点的海报片段，转换为可由共享链接直接访问的静态发布候选，并对结构判定、渲染保真、外联/脚本、产物线索、弱网首屏和批处理性能做可复核验收。

## 快速运行

```bash
npm install
npm run verify
```

`npm run verify` 依次执行：

1. TypeScript 类型检查。
2. 生成 baseline（360 条）、三倍规模（1080 条）、3000 条批次和 12000 条四倍批次语料及其独立参考结论。
3. 逐片段结构判定，构建静态发布候选到 `dist/`。
4. 启动 Vite 静态预览，用本地 Chromium/Playwright 在同一共享会话中审计托管哈希、源码映射候选、外联、脚本、渲染保真和锚点。
5. 另建冷缓存受限网络上下文，验证 1.5 Mbps、200 ms RTT 首屏。
6. 运行 3000/12000 单进程基准与 4 进程并发基准。
7. 汇总八条要求的机器可读验收表。

主要结果：

- `artifacts/acceptance.json`、`artifacts/acceptance.md`
- `artifacts/structural-baseline.jsonl`、`artifacts/structural-scale3.jsonl`
- `artifacts/browser-audit.json`、`artifacts/browser-audit.md`
- `artifacts/performance-report.json`、`artifacts/performance-report.md`
- `provenance/release.json`

## 目录

- `src/validator.ts`：流式、逐片段的结构判定器，输出层次决定、问题类别、片段内位置和修复依据。
- `src/svg.ts`：多层转义归一化、SVG 标记/变换/路径包围盒解析。
- `src/sanitize.ts`：发布边界清洗，移除活动内容与非本地引用，并重写内部 ID。
- `src/render.ts`：无脚本静态页面渲染；SVG、文字块、上下标和锚点全部内联。
- `scripts/generate-corpus.ts`：确定性语料与故障注入参考生成器。参考结论不导入判定器。
- `scripts/build-release.ts`：生成不透明共享 token、Vite 发布产物和内部来源映射。
- `scripts/audit-release.ts`：真实 Chromium 发布审计。
- `scripts/measure-batch.ts`：单进程流式批处理测量。
- `scripts/benchmark.ts`：3000/12000 扩展与 4 进程并发基准。
- `scripts/finalize-acceptance.ts`：把八条业务要求汇总为最终验收表。

## 判定语义

片段出现下列任一问题即进入退回分区，每条退回均至少带一项可定位依据：

- `svg-reference-out-of-bounds`：本地 SVG 引用目标缺失，或元素变换后的绘制包围盒越出 `viewBox`。
- `transform-stack-anomaly`：嵌套变换深度超过稳定上限，或累计缩放/行列式超出安全范围。
- `text-block-overlap`：两个文字块（含结构式上下标和脚注）最终盒相交。
- `anchor-target-missing`：目录锚点目标不在当前语料的目标注册表。
- `external-resource-reference`：属性或样式引用片段外资源。
- `active-content`：脚本、事件处理器或可执行嵌入元素。

放行与退回数量之和始终等于片段总数。问题位置使用 `svg:<id>`、`text:<id1>,<id2>`、`anchor:<id>` 形式，可直接定位到片段内部元素。

## 发布与安全边界

发布页是 Vite 构建的纯静态 MPA：

- 无 JavaScript 资源、无脚本标签、无 source map。
- 页面与 Vite 预览响应均声明只允许内联样式的 CSP，`script-src 'none'`、`connect-src 'none'`。
- 合法 SVG 仅保留本地几何、样式和片段内引用；内部 ID 通过发布 salt 重写为不透明 token。
- 公开页面文件名和锚点别名不含片段编号、模块名或源码路径。
- 内部 token 映射、语料、参考结论、源码和工作目录均在 `dist/` 外，Vite 预览不可达。

## 本地 Chromium 运行库

当前环境提供 Chromium，但系统未安装全局 NSS/NSPR。工程把所需运行库解包到 `runtime/chromium-libs/`，审计脚本通过 `LD_LIBRARY_PATH` 注入；不修改系统包，也不使用外部站点参与验收。

## 来源复核

结构参考由生成阶段显式故障赋值独立产出，判定器不能读取该参考。发布来源通过语料 SHA-256、参考 SHA-256、工程文件摘要、发布 token 和逐文件响应 SHA-256 交叉复核。若工程或语料在构建后变化，`npm run release:audit` 会将 `provenanceReproducible` 判为失败。

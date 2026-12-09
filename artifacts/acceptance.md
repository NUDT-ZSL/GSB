# 共享海报发布验收

- 发布 token: `6aedc953c1c04bf853c9`
- 工程摘要: `a0ee05f3ae86e93c5b400150fad1eb679027ae2113cfbeb1656792f734e17c55`
- 语料摘要: `52a7db34df1ab00757a4c316a990e001ae55cbd5ebad06aaf2a9f704d2e484f9`
- 八项要求通过: 8/8

## 验收矩阵

| 编号 | 要求 | 结果 |
|---:|---|---|
| 1 | 逐片段结构判定与独立参考零差异 | 通过 |
| 2 | 真实 Chromium 零外联零执行且合法片段渲染保真 | 通过 |
| 3 | 发布产物无源码映射与内部结构线索 | 通过 |
| 4 | 弱网冷缓存首屏时延与首屏完整片段 | 通过 |
| 5 | 3000/12000 批处理 p95、内存与扩展倍率 | 通过 |
| 6 | 4 进程并发零差异且总时延不劣化超过 2 倍 | 通过 |
| 7 | 放行/退回分区完整且退回均有可定位依据 | 通过 |
| 8 | 发布来源可复核且公开/内部路径范围明确 | 通过 |

## 核心读数

- 结构判定: baseline 0 差异 / 360 片段；scale3 0 差异 / 1080 片段。
- 分区: baseline 300 放行 + 60 退回；scale3 900 放行 + 180 退回；无依据退回 0。
- Chromium: 外联 0；内容脚本解析 0；渲染保真 100.000%；锚点 300/300。
- 产物: 可取得源码映射 0；内部结构线索 0；公开文件哈希一致 是。
- 弱网: 首屏可读 273 ms；首屏完整片段 6。
- 批处理: p95 0.2105 ms；12000 扩展倍率 0.715；峰值 RSS 75.988/90.582 MiB；内存倍率 1.1921。
- 并发: 4 进程差异 0；总时延倍率 0.5854。

## 路径归属

| 路径模式 | 归属 | 覆盖范围 | 依据 |
|---|---|---|---|
| `dist/index.html` | public-shared | 共享链接首页，承载第一组合法片段和本页目录锚点。 | Vite build 的 index 入口，位于实际托管的 dist 根目录。 |
| `dist/pages/*.html` | public-shared | 全部合法片段的分页共享视图；文件名与片段编号无关。 | Vite build 的 page 入口，位于实际托管的 dist/pages。 |
| `dist/**` | public-shared | Vite 实际产物根；审计逐文件枚举，不依赖目录声明。 | vite preview 仅以 dist 为服务根。 |
| `corpus/**` | internal-only | 输入语料、规模档与批次语料。 | 不复制进 dist，vite preview 无法访问。 |
| `reference/**` | internal-only | 独立结构参考结论。 | 仅构建与判定进程读取。 |
| `src/**` | internal-only | 判定、清洗、渲染源码与内部模块标识。 | Vite 页面不含模块脚本，源码不复制进 dist。 |
| `scripts/**` | internal-only | 生成、构建、审计与基准脚本。 | 位于 dist 外，静态服务不可达。 |
| `provenance/**` | internal-only | 发布 token 到片段、页面、源码的复核映射。 | 仅内部保留，不进入 dist。 |
| `runtime/**` | internal-only | 本地 Chromium 的隔离 NSS/NSPR 运行库。 | 位于 dist 外，仅注入浏览器进程的 LD_LIBRARY_PATH。 |
| `dist/**/*.map` | forbidden | 任意 source map 候选路径。 | sourcemap=false 且 emptyOutDir=true；审计对响应逐一确认 404。 |

## 冲突裁决

| 路径模式 | 公开候选 | 内部候选 | 最终归属 | 依据 |
|---|---|---|---|---|
| `dist/**/*.map` | dist/** 作为托管根目录时会被视作公开候选。 | source map 只在内部保留，发布构建明令禁止。 | forbidden/not-served/404 | build.sourcemap=false、emptyOutDir=true，且审计逐条请求所有 map 候选并核对 404。 |
| `work/editor-pages/*.html` | 与共享页同源的渲染对比页。 | 包含原始片段标识，仅用于编辑端对照。 | internal-only | 位于 dist 外，vite preview 服务根仅覆盖 dist。 |

## 产物范围

- 对外共享：`dist/index.html` 与 `dist/pages/*.html`，共 25 个 HTML 文件，均无 JS、无 source map、无外部资源引用。
- 仅内部：`corpus/`、`reference/`、`src/`、`scripts/`、`provenance/`、`runtime/`、`work/`、`tooling-build/`；均不在 Vite 预览服务根下。

## 锚点与共享链接复核

- 共享链接片段锚点：300/300 全部可跳转。
- 片段内目录链接目标：719/719 全部可跳转，覆盖 600 个唯一目标 URL。
- 内部可复核共享链接映射：300 条。

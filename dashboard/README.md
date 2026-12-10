# 楼栋电梯运行状态看板（弱网性能验收工程）

面向电梯机房弱网环境的看板与配套本地测量工程。同一构建在
**弱网（下行 1.5 Mbps、RTT 160 ms）/ 常速 × 机房笔记本 / 2560px 大屏 × base / 三倍规模**
下同时满足首屏字节、可交互时刻、预连接复用、分片字节与平移重复取得比例等全部约束。

## 目录结构

```
dashboard/
├── src/                  前端看板（原生 TypeScript，无框架运行时）
│   ├── config.ts         三个跨源来源、字体/瓦片/状态 URL 与首屏字体清单
│   ├── data-client.ts    内存缓存 + 并发请求合并（平移零重复取片的核心）
│   ├── font-loader.ts    FontFace API 按需加载分语种分字重分片
│   ├── app.ts            视口虚拟化、分片并行加载、读数渲染与平移
│   └── i18n.ts           中英双语文案与时间格式化
├── public/               index.html（仅 3 个首屏 preconnect）与样式
├── server/
│   ├── dev-server.ts     四来源本地服务（静态/瓦片/字体/状态，四个端口）
│   └── http-util.ts      统一响应出口，按响应记录真实出网字节
├── tools/
│   ├── build-data.ts     确定性生成 base 与 scale3x 楼栋/瓦片/状态数据
│   ├── gen-font-config.ts 汇总界面字符集，驱动字体子集化
│   ├── build-fonts.py    生成 zh/en × regular/bold 四个 woff2 分片
│   └── copy-static.ts
├── bench/
│   ├── lib.ts            Playwright + CDP 弱网节流、网络事件与连接采集
│   ├── run-bench.ts      性能矩阵与八项业务要求的阈值判定
│   ├── functional-check.ts 读数归属、无记录标注、字体按需加载专项
│   └── screenshot*.ts    笔记本/大屏截图
└── generated/ dist/ reports/   数据与字体产物、构建产物、测量报告
```

## 本地运行

```bash
cd dashboard
npm install
npm run build           # 生成数据、字体分片并编译前端
npm run serve           # 启动 8080~8083 四个来源
# 浏览器打开 http://127.0.0.1:8080/?scale=base 或 ?scale=scale3x

npm run bench           # 性能矩阵（自动按需起服务，输出 reports/benchmark.json）
npm run bench:functional
npm run bench:all       # 性能 + 功能一并验收
```

Chromium 由 Playwright 安装；其 NSS/NSPR 运行库通过 `apt-get download` 解包到
`.locallibs/`，浏览器启动时注入 `LD_LIBRARY_PATH`，无需 root。浏览器以
`--no-proxy-server` 启动并清空代理环境变量，直连本地四个来源。

## 四个来源

| 来源 | 地址 | 内容 |
| --- | --- | --- |
| 静态 | `http://127.0.0.1:8080` | 前端构建产物 |
| 瓦片 | `http://127.0.0.1:8081` | 按 `tileIndex` 切分的楼层图层 JSON |
| 字体 | `http://127.0.0.1:8082` | `zh/en` × `regular/bold` 四个 woff2 |
| 状态 | `http://127.0.0.1:8083` | manifest、按楼栋/楼层分片的维保与故障 JSON |

## 关键获取策略（对应问题根因）

1. **预连接只声明首屏必用来源**：`index.html` 仅 preconnect 瓦片、字体、状态三个来源，
   每个来源首屏都承载真实请求，复用率 100%、未复用 0 个，不浪费连接预算。
2. **瓦片/状态内存缓存 + inflight 合并**：以 URL 为键缓存，平移或回扫到已取瓦片时
   直接命中，绝不重新整份拉取；同键并发请求只发一次。
3. **字体按需分片**：首屏只加载中文常规/粗体两个分片（约 82 KiB），英文分片在用户
   切换语言后才请求；切回语言不再发起任何字体请求。
4. **视口窗口化**：横向只挂载与视口相交的楼栋，垂直只提前取视口高度内的分片，
   超多电梯/三倍规模的剩余楼层在可交互后增量补齐，不拖垮首屏 TTI 与字节。
5. **测量阶段透传**：请求以 `_phase` 查询参数标注 `first-screen-* / pan / background-fill`，
   服务端按响应记录压缩后真实字节，作为首屏字节、分片字节与重复取得比例的统一口径。

## 数据规模

| 规模 | 楼栋 | 楼层 | 电梯条目 | 瓦片数 |
| --- | --- | --- | --- | --- |
| base | 3（单部/无维保/超多电梯） | 62 | 379 | 11 |
| scale3x | 9 | 261 | 1247（约 3.3×） | 46 |

## 验收口径与最新结果

测量口径：冷缓存（每用例独立浏览器上下文且禁用 HTTP 缓存）、弱网 187500 B/s + 160ms 延迟；
首屏字节为导航至 `__appReady`（TTI）期间服务端实际响应的压缩后字节合计。

| 指标 | 上限 | 弱网笔记本 base | 弱网笔记本 scale3x |
| --- | --- | --- | --- |
| 首屏传输字节 | 900 KiB（3x 为 1080 KiB） | ~95 KiB | ~98 KiB |
| 可交互时刻 | 2.6 s（3x 为 3.51 s） | ~1.5 s | ~1.6 s |
| 被使用瓦片+字体分片 | 520 KiB | ~83 KiB | ~85 KiB |
| 预连接复用率 / 未复用 | ≥80% / ≤1 | 100% / 0 | 100% / 0 |
| 平移瓦片重复取得比例 | ≤15%（大屏 25%） | 0% | 0% |
| 规模增幅 | TTI ≤1.35×、字节 ≤1.20× | — | TTI ~1.1×、字节 ~1.03× |

完整逐用例数值见 `reports/benchmark.json`，功能验收见 `reports/functional.json`，
渲染截图见 `reports/dashboard-*.png`。

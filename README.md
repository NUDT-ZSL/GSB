# 断面读图工作台

面向船岸弱网的海图断面读图与当日读数核对工作台。页面由本地静态服务托管，图幅底图、附加样式与字体均为增强资源；断面编号检索、浮标要素与观测记录归属不依赖图幅和样式资源。

## 启动

```bash
npm run build
npm start
```

默认地址为 `http://127.0.0.1:4173/`。端口被占用时可指定：

```bash
node server.mjs 5199
```

服务提供 Brotli / gzip 压缩、正确的字体 MIME 类型与 `/health` 健康检查。页面无需前端框架或运行时下载依赖。

## 工作台能力

- 按断面编号精确检索；同时支持编号去分隔符、数字补零和断面名称匹配。
- 断面定位后逐条呈现浮标读数条目、观测记录、记录归属与核对状态。
- 收起/展开浮标要素只切换可见性，不重建或删除读数节点。
- 图幅底图不可得时停止断面几何绘制，切换为“编号—浮标—记录”读数定位；样式资源不可得时保留内置可读结构。
- “判定与原因”回读面板逐条列出读数、记录归属、可完成/待确认/不可完成判定和工作区缺口。
- 零断面、单断面、240 断面和 3200 条超长观测序列均有内置验收场景。
- 用户可在“导入数据”中载入本地结构化 JSON；较小文件会保存在本机 `localStorage`，不向服务端上传。

## 内置场景与失败注入

```text
?scenario=default     综合断面 40
?scenario=scale240    规模验收 240
?scenario=single      单断面
?scenario=long        首断面 3200 条记录
?scenario=empty       零断面
?fail=map             图幅底图不可得
?fail=style           样式资源不可得
?fail=both            两种资源同时不可得
?network=shore        切换链路标识
?section=SD-017       初始定位指定断面
```

也可在“链路诊断”中直接切换两种失败条件和链路档位。失败注入不会修改任何断面、浮标或观测记录数据。

## 结构化描述文件

完整示例见 `data/workspace.json`。最小结构：

```json
{
  "workspace": {
    "name": "东海浮标断面日核工作区",
    "station": "岸基海洋观测中心",
    "date": "2026-12-11"
  },
  "sections": [
    {
      "id": "SD-001",
      "name": "长江口外断面",
      "region": "长江口外",
      "geometry": [[122.34, 30.95], [122.67, 31.02]],
      "buoy": {
        "id": "YB-001",
        "name": "长江口外浮标",
        "lat": 31.02,
        "lon": 122.67,
        "elements": [
          { "id": "sst", "label": "表层水温", "value": 18.2, "unit": "°C", "quality": "已校验" }
        ]
      },
      "observations": [
        {
          "id": "SD-001-R001",
          "time": "2026-12-11T00:00:00+08:00",
          "source": "浮标自动站",
          "status": "已核对",
          "items": [
            { "label": "表层水温", "value": 17.9, "unit": "°C", "quality": "已校验" }
          ]
        }
      ],
      "verification": {
        "status": "complete",
        "checkedRecords": 1
      }
    }
  ]
}
```

导入器也接受根数组，以及以下常见别名：

- 断面：`id` / `sectionId` / `code` / `number`，`name` / `title`，`geometry` / `points` / `coordinates`
- 浮标：`buoy` / `float` / `platform`，`elements` / `readings` / `metrics` / `indicators`
- 记录：`observations` / `records` / `observationRecords` / `logs`
- 记录读数：`items` / `readings` / `values` / `data` / `metrics`

缺少几何、缺少坐标或缺少单条记录读数时仍保留断面对应性；不会因为图幅无法绘制而减少可定位断面数。`verification.status` 支持 `complete`、`pending`、`unavailable`。

修改 `data/workspace.json` 后运行 `npm run build`。构建会生成默认、240、单断面、超长和零断面场景，并采用无损紧凑数组编码降低弱网首屏字节；浏览器端展开后归属字段仍逐条保留。

## 页面可观测接口

Chromium 控制台可使用：

```js
window.__workbench.getState()
window.__workbench.getMetrics()
window.__workbench.verify()
window.__workbench.getSection("SD-017")
window.__workbench.getAudit("SD-017")
window.__workbench.selectSection("SD-017")
window.__workbench.setFailure("map", true)
window.__workbench.setFailure("style", true)
```

`getMetrics()` 返回首屏可读时刻、首屏传输字节、交互延迟 p95/最大值、错配数、断面前数量和 JS 堆信息。`verify()` 同时检查内存模型与 DOM 中的断面、浮标、读数和记录归属。

## 验证

```bash
npm test
```

`npm test` 检查静态服务、Brotli 压缩、字体 MIME、紧凑数据结构和边界场景。真实 Chromium 验收使用同批数据检查：

- 默认 40 断面弱网首屏可读、传输字节与 240 断面增幅。
- `map` / `style` / `both` 三种实际请求失败组合下的检索与逐条归属。
- 240 断面失败后的搜索 p95 与最大值。
- 3200 条记录下收起/展开的读数条目数量与 ID 完全不变。
- 自定义结构化文件的导入、零断面空状态与单断面边界。

字体采用两级加载：首屏仅预载工作台与内置数据所需的精简子集；常用汉字扩展字体在首屏可读后延迟加载，避免弱网首屏被大字体阻塞，同时保证后续导入的中文断面名称可辨。

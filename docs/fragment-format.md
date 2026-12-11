# 片段格式、净化与承载契约

## 输入

运行时语料文件 `public/data/fragments-{base,triple}.json`：

```json
{
  "profile": "base",
  "count": 1000,
  "fragments": [
    {
      "id": "SP-B-0001",
      "batch": "base",
      "ordinal": 0,
      "kind": "plain",
      "title": "单层纯文本",
      "text": "物种 0 的叶片呈披针形……"
    }
  ]
}
```

公开语料不包含期望结论。独立核定数据位于 `data/oracle/fragments-*.oracle.json`，
不会进入 Vite 的 `public/` 目录，也不会被静态服务公开。

`text` 是单条简介片段原文，可包含：

- 行内标签：`span`、`em`、`strong`、`b`、`i`、`code`、`a`、`img`、`br` 等；
- 内嵌 SVG 图标：`svg`、`g`、`path`、`circle`、`rect`、`text` 等静态形状；
- 安全内联样式：颜色、字体、字重、行高、文本装饰等；
- 单层或多层实体编码；
- 提交时被截断的半段标记。

## 判定结果

```ts
type Verdict = 'release' | 'rewrite' | 'reject';
type Placement = 'editor' | 'entry' | 'embed';
```

每条结果包含：

```ts
interface AdjudicationResult {
  id: string;
  verdict: Verdict;
  issues: AdjudicationIssue[];
  canonical: PlacementResult;       // 编辑端净化树
  placements: Record<Placement, PlacementResult>;
  maxDepth: number;
  fingerprint: string;
}
```

`PlacementResult` 包含 `applicable`、`reason`、DOM 可直接构建的 `root`、
`visibleText`、`imageAlts`、`linkTargets`、`maxDepth`、`depthLimit` 与 `flattened`。

## 问题类别与定位

四类问题与题面口径一一对应：

| `category` | 含义 | 典型代码 |
| --- | --- | --- |
| `link-protocol` | 异常链接协议或站外目标 | `DANGEROUS_URL_SCHEME`、`EXTERNAL_URL`、`UNSUPPORTED_URL_SCHEME` |
| `attribute-boundary` | 属性边界越界或活动属性 | `EVENT_HANDLER_ATTRIBUTE`、`TAG_QUOTE_UNCLOSED`、`ATTRIBUTE_NAME_BOUNDARY`、`DUPLICATE_ATTRIBUTE` |
| `inline-vector` | 内嵌矢量承载不当 | `SVG_SCRIPT_TAG`、`SVG_ACTIVE_CONTENT`、`SVG_EXTERNAL_RESOURCE`、`FOREIGN_NAMESPACE` |
| `text-attribution` | 可见文字归属错误 | `STRAY_CLOSING_TAG`、`MISNESTED_CLOSING_TAG` |

每条 `AdjudicationIssue` 都含：

```ts
{
  code, category, severity, message, suggestion,
  location: { path, line, column, offsetStart, offsetEnd, token },
  evidence
}
```

`location` 指向原始片段文本，不指向净化后的树；志愿者可以直接按偏移/行号只改
该片段。每条非 `release` 结果至少有一个可定位问题；`release` 结果问题数为 0。

## 解码与容错

1. 实体最多解码 12 层，支持命名实体、十进制与十六进制数字实体；
2. 解码字符保留到原始片段的偏移映射，问题定位仍落在原文；
3. 解码完成后再做标签扫描，避免把实体编码的 `<script>` 当纯文本放行；
4. 未闭合容器标签按缩进栈自动闭合，合法截断不产生问题；
5. 未闭合引号、截断在危险属性中、活动元素或危险协议仍命中问题；
6. 每个片段独立建树，孤立闭合标记不会借用上一片段的节点。

## 三处承载策略

### 编辑端预览

支持受控行内标记、站内链接、图片、内嵌 SVG 与安全内联样式。默认最大深度 64；
超过深度时逐层展开容器但保留文字、图片替代文本与链接。

### 发布页条目正文

与编辑端共享同一净化树。默认最大深度 8；超过深度时展开为文字/图片叶节点并标记
该位置不适用，裁定类别不变。

### 识别键说明嵌入容器

默认最大深度 5，不保留内联 SVG 与内联样式。SVG 文本和其内部站内链接会降级为
安全文本/链接，图片保留替代文本与站内地址。只要存在 SVG/内联样式或深度超限，
该位置标记 `applicable: false`，而不是把整条片段退回。

## 安全不变量

- 净化树中不存在 `script`、事件属性、`foreignObject`、外部 `use/image`；
- 链接目标只能是空目标、`#锚点`、`/站内路径`、`./相对路径`；
- 图片 `src` 只能是站内路径或 `data:image/*` 位图；
- 样式不得含 `url()`、`expression()`、`javascript:`、`@import`、固定定位、
  宽高/边距/变换等越界声明；
- 每个承载 pane 都使用独立容器；DOM 构建过程不执行片段内容。

## 浏览器调试接口

页面加载后可通过 `window.__SPECIES_DESK__` 访问：

```ts
snapshot()                         // 计数、p95、内存无关的安全证据等
loadProfile('base' | 'triple', order?)
loadBatch(fragments, order?)
getFragment(id)
getAdjudication(id)
getCompactResults()                // 逐片段三处承载的紧凑结果
getVerdictMap()
runPlacementMatrix(ids?)           // 对每条/指定片段三处承载做真实 DOM 核对
setDepthLimit(3 | 5 | 8 | 12)
applyFilters({ verdict?, query? })
goToPage(page)
exportReport()
```

`runPlacementMatrix` 逐片段在独立 DOM 容器中重放三处承载，核对可见文字、
图片替代文本、链接目标，并统计脚本节点、事件属性、站外 URL 与危险 URL。

## 公开与内部路径

静态服务只托管 `dist/`：

- 公开：`/`、`/assets/*`、`/data/fragments-*.json`、`/data/build-manifest.json`；
- 内部保留：`data/oracle/*`、`src/*`、`scripts/*`、`tests/*`、`artifacts/*`、
  source map、`.git`。

`scripts/audit-dist.ts` 会拒绝任何含 source map、模块名、源文件路径、Oracle 路径
或预期结论字段的公开文件。

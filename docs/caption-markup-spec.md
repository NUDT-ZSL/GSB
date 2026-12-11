# 图版说明片段标记与裁定口径

## 1. 数据对象

每个片段使用 `CaptionFragment` 描述：

```ts
interface CaptionFragment {
  id: string;              // 片段编号，跨批序/承载位保持稳定
  batch: 'base' | 'triple';
  ordinal: number;
  carrier: 'body' | 'formula' | 'figure' | 'legend' | 'inline';
  partner: string;
  figureNo: string;
  kind: string;             // empty | single-text | repeated-paragraph | long-formula | ...
  text: string;             // 提交给裁定内核的完整片段文本
}
```

生成的运行时批次位于 `public/data/fragments-base.json` 与 `public/data/fragments-triple.json`；
带期望裁定和期望树的 Oracle 位于 `data/oracle/`。页面只加载运行时批次，验收器在 Node 与 Chromium 中分别回读同一内核结果。

## 2. 受控语法与退出边界

- 行内数学：`$...$` 或 `\(...\)`。
- 展示数学：`$$...$$` 或 `\[...\]`。
- 首个未转义闭合分隔符就是公式根边界；闭合符之后的文字属于原段落，是 `math` 节点的兄弟文本，不得进入 MathML 子树。
- 数学结构支持 `\frac{...}{...}`、`\binom{...}{...}`、`^{...}`、`_{...}`、`\sqrt{...}`、希腊字母、运算符和 `\text{...}`。
- 段落使用空行分隔；单个换行转换为 `<br>`。
- 行内强调使用 `**...**`，代码使用 `` `...` ``。
- 站内链接使用 Markdown：`[说明](/figures/FIG-001)`；允许 `/images/...`、`/questions/...` 和可归一为根路径的相对路径。
- 受控图形标记使用 `[[svg:chart:FIG-001|高程曲线]]`，渲染器创建 `http://www.w3.org/2000/svg` 命名空间的内联 SVG，不请求外部图形。

原始 `<script>`、事件属性、外来 SVG/MathML/HTML 元素和非站内链接不会被解析为活动 DOM；安全投影树只包含白名单语义节点。

## 3. 裁定档位

| 裁定 | 含义 | 典型条件 |
| --- | --- | --- |
| `public` | 公开 | 语法闭合、结构合法、无危险标记/链接；空片段和单文本也有确定边界 |
| `rewrite` | 改写后公开 | 可定位的非活动违规，例如数学内嵌套良性 HTML、命名空间混写但无脚本/外联、自定义 scheme 或裸外部 URL |
| `reject` | 退回 | 脚本、事件属性、`javascript:`/`data:text/html`、站外 URL、外来内容元素携带阻断向量 |

问题类别固定为四类：

1. `math-nested-markup`：数学标记内嵌套 HTML/XML 标记或数学边界未闭合。
2. `foreign-namespace-element`：原始 SVG/MathML/foreignObject/iframe/object/img 等外来命名空间或内容元素。
3. `event-attribute`：`on*` 事件属性、`<script>`、CSS `expression()`/`javascript:` 等活动脚本向量。
4. `link-writing`：危险协议、站外主机、协议相对 URL、不支持的链接 scheme 或外部 CSS `url()`。

每条问题包含 `code`、中文消息、合作机构改写建议、`path`、`line`、`column`、`offsetStart`、`offsetEnd` 和 `token`。

## 4. 归属验证

生产渲染器把 `SerializedNode` 递归创建为 HTML/MathML/SVG DOM；Playwright 通过 `dom-inspect.ts` 回读真实 DOM 树，并与 Node 端 Oracle 的 `document.root` 做 JSON 深度比较。

验收还会：

- 将每条片段放入 `body`、`formula`、`figure`、`legend`、`inline` 五个承载位各渲染一次，比较树结构；
- 逆序加载整批并比较裁定和指纹；
- 检查 Chromium 中 `mfrac` 分母位于分子下方、`msup` 指数抬高、`msub` 下标降低、SVG 尺寸和命名空间；
- 监听全部网络请求、CDP 脚本解析、对话框、CSP 违规、页面异常和控制台错误；
- 通过 CDP `SystemInfo.getProcessInfo` 与 `/proc/<pid>/status` 采样渲染进程 RSS。

## 5. 替换真实资料

若编辑部提供真实资料包，可把每条片段转换为上述 `CaptionFragment` schema，写入：

- `public/data/fragments-base.json`：`{ "profile": "base", "fragments": [...] }`
- `public/data/fragments-triple.json`：三倍规模批次

然后执行 `npm run build` 与 `npm run acceptance`。也可以在浏览器控制台调用 `window.__CAPTION_DESK__.loadBatch(fragments, 'canonical')` 直接载入内存批次；裁定内核不依赖当前自带语料。

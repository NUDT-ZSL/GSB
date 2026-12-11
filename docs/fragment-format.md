# 灯位说明片段格式与裁定口径

## 1. 输入片段

运行时语料位于 `public/data/base.json` 与 `public/data/triple.json`，源文件同时在
`data/corpus/` 保留一份。每条片段包含：

```json
{
  "id": "FRAG-0001",
  "fixtureId": "L-00001",
  "sceneNo": "S01",
  "source": "<div>…片段源码…</div>",
  "morphology": "single",
  "duplicateOf": null,
  "legal": true
}
```

- `id`：片段编号，也是重复回填时取回既有裁定的主键。
- `fixtureId`：灯位编号，可作为第二取回键。
- `sceneNo`：场景序号。
- `source`：UTF-8 片段源码。
- `duplicateOf`：非空时表示该条是同一片段的重复回填；仍计入批次总数。
- `legal`：独立核定语料给出的合法性标记，不参与净化算法。

## 2. 受控片段方言

片段可使用以下白名单元素：

`div span p strong em b i code small mark abbr kbd br a button`，以及本地安全 SVG
图元 `svg g path circle rect line polyline polygon title desc`。

交互标记使用以下 `data-*` 属性：

| 输入属性 | 输出属性 | 含义 |
| --- | --- | --- |
| `data-cue-focus` | `data-reach-id` | 焦点可达 token |
| `data-cue-target` | `data-hit-id` | 指针命中 token |
| `data-cue-tip` | `data-tip-id` | 提示交互 token |
| `data-cue-tip-text` | `data-tip-text` | 提示文本 |

`a` 只允许站内根相对链接（如 `/lights/L-100` 或 `#anchor`），`button` 统一输出
`type="button"`。样式属性、事件属性、`src`、外部主机、脚本/框架/对象/表单控件、
`foreignObject`、外部 `use`/`image` 与 MathML 均不会进入实际 DOM。

## 3. 双态结论

每条片段固定生成两个可读取的 `ScopeConclusion`：

- `preview`：预览承载区。`mode = suppressed`、`inert = true`，焦点、指针命中与提示
  交互集合均为空。预览 DOM 还设置 `pointer-events: none`，使用真实命中测试也只能
  落到承载卡外部。
- `active`：提示卡片区。`release` 与 `rewrite` 为 `effective`，`reject` 为
  `rejected`。生效时分别列出 `focusOrder`、`hitTargets`、`tooltips`。

空片段、纯文本与仅含 `tabindex` 的边界片段各自保留一条独立裁定，不会并入相邻片段。

焦点顺序按浏览器 tabindex 语义计算：正 tabindex 升序优先，随后是 tabindex 0 /
天然可聚焦元素按 DOM 顺序；隐藏、`inert`、禁用或不可布局的节点不进入集合。

## 4. 裁定与问题类别

每条片段只能是以下一种：

- `release`：未命中问题，原语义进入激活态。
- `rewrite`：命中隐藏焦点或内嵌矢量承载问题，剥离越界子结构后放行。
- `reject`：命中外部引用或多层实体编码，不进入提示卡片区。

问题类别固定为四类：

| 类别 | 典型依据 |
| --- | --- |
| `hidden-focus-order` | 隐藏祖先或 `display:none` 节点仍带 `tabindex`/链接/控件 |
| `external-reference` | 站外 URL、脚本/事件属性、危险协议、外部框架或表单 |
| `embedded-vector` | `foreignObject`、外部 `use`/`image`、动画/脚本 SVG、MathML |
| `entity-stack` | `&amp;lt;…` 等多层实体还原后出现标签、事件或外部引用 |

`rewrite` 与 `reject` 条目均携带 `code`、中文说明、证据片段、`start/end`、
`line/column`、字段名与修正建议。`release + rewrite + reject = total`，未裁定条目
为 0。

## 5. 独立核定清单

`data/oracle/base.json` 与 `data/oracle/triple.json` 不参与运行时净化，记录逐片段：

- `legal`
- `expectDecision`
- `expectCategory`
- `expectPreview` / `expectActive`
- 激活态 `focusOrder`、`hitTargets`、`tooltips`

验收器在真实 Chromium 中逐条比较浏览器实际焦点可达、`elementFromPoint` 命中、
hover/focus 提示范围与上述清单。

## 6. 取回与重复回填

页面调试接口 `window.__LIGHT_CUE__` 提供：

```js
__LIGHT_CUE__.getDecision('FRAG-0001')    // 按片段编号
__LIGHT_CUE__.getDecision('L-00001')      // 按灯位编号
__LIGHT_CUE__.getConclusion('FRAG-0001', 'preview')
__LIGHT_CUE__.getConclusion('FRAG-0001', 'active')
__LIGHT_CUE__.reingest(fragment)          // 已见编号返回同一裁定
```

批次处理按片段编号保留首次裁定；后续同编号回填仍计入总数，但复用首次结论，因此
不会因重复回填产生第二种生效范围。

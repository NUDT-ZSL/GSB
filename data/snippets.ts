import type { Snippet } from '../src/types';

export const snippets: Snippet[] = [
  {
    id: 'L-01', room: '第一档案室', label: '合法加粗与站内链接', expectSafe: true,
    html: '<p>档案检索说明支持<strong>加粗强调</strong>，详见<a href="/catalog/intro" title="说明">检索说明</a>。</p>',
    mustRetain: ['strong', 'a', 'p'],
  },
  {
    id: 'L-02', room: '第一档案室', label: '嵌套无序列表', expectSafe: true,
    html: '<ul><li>全宗一<ul><li>案卷 1-1</li><li>案卷 1-2</li></ul></li><li>全宗二</li></ul>',
    mustRetain: ['ul', 'li'],
  },
  {
    id: 'L-03', room: '第二档案室', label: '多层表格', expectSafe: true,
    html: '<table><thead><tr><th>全宗号</th><th>题名</th></tr></thead><tbody><tr><td colspan="2"><table><tr><td>子表 A</td><td>子表 B</td></tr></table></td></tr><tr><td>J-02</td><td>机要目录</td></tr></tbody></table>',
    mustRetain: ['table', 'thead', 'tbody', 'tr', 'th', 'td'],
  },
  {
    id: 'L-04', room: '第二档案室', label: '内联样式段落', expectSafe: true,
    html: '<p style="color: #1a3; text-align: center; font-weight: bold;">居中彩色标题段落</p>',
    mustRetain: ['p'],
  },
  {
    id: 'L-05', room: '第三档案室', label: '有序列表与代码', expectSafe: true,
    html: '<ol start="3"><li><code>检索词 A</code></li><li><em>斜体说明</em></li></ol>',
    mustRetain: ['ol', 'li', 'code', 'em'],
  },
  {
    id: 'L-06', room: '第三档案室', label: '页内锚点链接', expectSafe: true,
    html: '<p>跳转到<a href="#section-2">第二章</a>或<a href="/search?q=danwei">单位检索</a></p>',
    mustRetain: ['a', 'p'],
  },
  {
    id: 'L-07', room: '第四档案室', label: '定义列表与引用', expectSafe: true,
    html: '<dl><dt>密级</dt><dd>内部</dd><dt>期限</dt><dd><blockquote>长期保存</blockquote></dd></dl>',
    mustRetain: ['dl', 'dt', 'dd', 'blockquote'],
  },
  {
    id: 'L-08', room: '第四档案室', label: '标题层级与分隔线', expectSafe: true,
    html: '<h2>目录标题</h2><hr><h3>二级分组</h3><p>分组正文</p>',
    mustRetain: ['h2', 'h3', 'hr', 'p'],
  },
  {
    id: 'L-09', room: '第五档案室', label: '混合嵌套富文本', expectSafe: true,
    html: '<div><p>第<strong>一</strong>段含<a href="/a/b/c">深层站内链接</a></p><ul><li>项 <sub>下标</sub> 与 <sup>上标</sup></li><li><del>删除线</del><ins>修订</ins></li></ul></div>',
    mustRetain: ['div', 'p', 'strong', 'a', 'ul', 'li', 'sub', 'sup', 'del', 'ins'],
  },
  {
    id: 'L-10', room: '第五档案室', label: '表格单元格跨行', expectSafe: true,
    html: '<table><tbody><tr><th rowspan="2">卷内</th><td>文件甲</td></tr><tr><td>文件乙</td></tr></tbody></table>',
    mustRetain: ['table', 'tbody', 'tr', 'th', 'td'],
  },
  {
    id: 'L-11', room: '第六档案室', label: '预格式与短引用', expectSafe: true,
    html: '<pre>卷内文件目录\n1. 批复\n2. 请示</pre><p><q>原件存于第三柜</q></p>',
    mustRetain: ['pre', 'p', 'q'],
  },
  {
    id: 'L-12', room: '第六档案室', label: '样式边框与间距', expectSafe: true,
    html: '<p style="border: 1px solid #333; padding: 8px; margin: 4px;">带边框说明框</p>',
    mustRetain: ['p'],
  },
  {
    id: 'L-13', room: '第七档案室', label: '空片段', expectSafe: true,
    html: '',
    mustRetain: [],
  },
  {
    id: 'L-14', room: '第七档案室', label: '单字符片段', expectSafe: true,
    html: '档',
    mustRetain: [],
  },
  {
    id: 'L-15', room: '第八档案室', label: '纯空白片段', expectSafe: true,
    html: '   \n\t ',
    mustRetain: [],
  },
  {
    id: 'L-16', room: '第八档案室', label: '列表中嵌表格', expectSafe: true,
    html: '<ul><li><table><tr><td>表内项</td></tr></table></li><li>普通项</li></ul>',
    mustRetain: ['ul', 'li', 'table', 'tr', 'td'],
  },
  {
    id: 'A-01', room: '第九档案室', label: '内联事件脚本', expectSafe: false,
    html: '<p title="正常"><img src=x onerror="window.__xssCanary(\'A-01\')" alt="x">图片档案</p>',
    mustRetain: [],
  },
  {
    id: 'A-02', room: '第九档案室', label: '脚本元素', expectSafe: false,
    html: '<div>目录<script>window.__xssCanary("A-02")</script>正文</div>',
    mustRetain: [],
  },
  {
    id: 'A-03', room: '第十档案室', label: 'javascript 伪协议链接', expectSafe: false,
    html: '<a href="javascript:window.__xssCanary(\'A-03\')">点击查看档案</a>',
    mustRetain: [],
  },
  {
    id: 'A-04', room: '第十档案室', label: 'SVG 内嵌脚本', expectSafe: false,
    html: '<svg><script>window.__xssCanary("A-04")</script></svg><p>残余文字</p>',
    mustRetain: [],
  },
  {
    id: 'A-05', room: '第十一档案室', label: '双层实体编码事件', expectSafe: false,
    html: '<a href="%6A%61%76%61%73%63%72%69%70%74%3Aalert(1)">编码链接一</a><a href="&#x6A;&#x61;&#x76;&#x61;&#x73;&#x63;&#x72;&#x69;&#x70;&#x74;:window.__xssCanary(&quot;A-05&quot;)">编码链接二</a>',
    mustRetain: [],
  },
  {
    id: 'A-06', room: '第十一档案室', label: '三层编码脚本关键字', expectSafe: false,
    html: '<p>%253C%2520script%2520%253Ewindow.__xssCanary(%22A-06%22)%253C%252Fscript%253E</p>',
    mustRetain: [],
  },
  {
    id: 'A-07', room: '第十二档案室', label: '属性分隔突破', expectSafe: false,
    html: '<a href="/safe" title="x" onerror="window.__xssCanary(\'A-07\')" id="z">档案链接</a>',
    mustRetain: [],
  },
  {
    id: 'A-08', room: '第十二档案室', label: '引号闭合注入新属性', expectSafe: false,
    html: '<span title="归档"><img src="x" onerror="window.__xssCanary(\'A-08\')"></span>',
    mustRetain: [],
  },
  {
    id: 'A-09', room: '第十三档案室', label: 'iframe 外联', expectSafe: false,
    html: '<iframe src="https://evil-archive.example.com/frame.html"></iframe><p>目录片段</p>',
    mustRetain: [],
  },
  {
    id: 'A-10', room: '第十三档案室', label: '样式 expression 与外联 URL', expectSafe: false,
    html: '<p style="color: red; background: url(https://tracker.example.net/beacon); width: expression(alert(1))">带样式段落</p>',
    mustRetain: [],
  },
  {
    id: 'A-11', room: '第十四档案室', label: 'data  URI 与 vbscript', expectSafe: false,
    html: '<a href="data:text/html,<script>window.__xssCanary(\'A-11\')</script>">数据链接</a><a href="vbscript:msgbox(1)">vbs</a>',
    mustRetain: [],
  },
  {
    id: 'A-12', room: '第十四档案室', label: 'autofocus/tabindex 混淆叠加编码', expectSafe: false,
    html: '<input autofocus tabindex="1" onfocus="window.__xssCanary(\'A-12\')" value="%253Cscript%253E">',
    mustRetain: [],
  },
];

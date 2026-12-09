import assert from 'node:assert/strict';
import {
  classifyUrl,
  cssUnescape,
  decodeLayers,
  detectHiddenScheme,
  normalizeRawUrl,
  type ResolvedUrl,
} from '../src/core/policy';

const nodeResolver = (u: string): ResolvedUrl => {
  const parsed = new URL(u, 'http://127.0.0.1:5179');
  return { href: parsed.href, protocol: parsed.protocol, host: parsed.host };
};

let passed = 0;
function check(name: string, fn: () => void): void {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

check('合法图床 URL 放行', () => {
  const v = classifyUrl('http://image-cdn.example.com/a/b.jpg', nodeResolver);
  assert.equal(v.ok, true);
});

check('站内相对路径解析为同源并放行', () => {
  const v = classifyUrl('/listing/RC-1?x=1', nodeResolver);
  assert.equal(v.ok, true);
  assert.equal(v.resolved, 'http://127.0.0.1:5179/listing/RC-1?x=1');
});

check('大小写混写 javascript 协议拒绝', () => {
  const v = classifyUrl('jAvAsCrIpT:alert(1)', nodeResolver);
  assert.equal(v.ok, false);
  assert.equal(v.reason, 'forbidden-protocol');
});

check('控制字符与制表符插入的 vbscript 拒绝', () => {
  const v = classifyUrl('vbsc\t\u0000\u0001\u0008ript:msgbox(1)', nodeResolver);
  assert.equal(v.ok, false);
});

check('CSS 转义还原得到 javascript 关键字', () => {
  const unescaped = cssUnescape('j\\61 vasc\\72 ipt:alert(1)');
  assert.equal(unescaped, 'javascript:alert(1)');
  const v = classifyUrl('j\\61 vasc\\72 ipt:alert(1)', nodeResolver);
  assert.equal(v.ok, false);
  assert.equal(v.reason, 'nested-forbidden-protocol');
});

check('三层百分号编码 javascript 拒绝', () => {
  const encoded = encodeURIComponent(encodeURIComponent(encodeURIComponent('javascript:alert(1)')));
  const layers = decodeLayers(encoded);
  assert.ok(layers.some((l) => l.includes('javascript:')));
  const v = classifyUrl(encoded, nodeResolver);
  assert.equal(v.ok, false);
});

check('两层编码外站主机解析后主机不在白名单拒绝', () => {
  const encoded = encodeURIComponent(encodeURIComponent('http://evil-tracker.example.net/x'));
  const v = classifyUrl(encoded, nodeResolver);
  assert.equal(v.ok, false);
  assert.equal(['host-not-allowlisted', 'nested-forbidden-protocol'].includes(v.reason), true);
});

check('反斜杠归一化识别 http 协议', () => {
  const v = classifyUrl('http:\\\\evil-tracker.example.net\\x', nodeResolver);
  assert.equal(v.ok, false);
  assert.equal(v.resolved.includes('evil-tracker.example.net'), true);
});

check('data: URI 拒绝', () => {
  const v = classifyUrl('data:text/html;base64,AAAA', nodeResolver);
  assert.equal(v.ok, false);
});

check('空白归一化不改变合法 URL 语义', () => {
  assert.equal(normalizeRawUrl('http://image-cdn.example.com/a'), 'http://image-cdn.example.com/a');
});

check('U+FFFD 替换字符与控制字符插入的隐藏协议被识别', () => {
  const hidden = 'vbsc\t\u0000\u0001\u0008ript:msgbox(1)'.replace('\u0001', '\uFFFD');
  assert.equal(detectHiddenScheme(hidden), 'vbscript');
});

check('CSS 转义形式的 javascript 隐藏协议被识别', () => {
  assert.equal(detectHiddenScheme('j\\61 vasc\\72 ipt:alert(1)'), 'javascript');
});

check('合法品牌色 URL 不误报隐藏协议', () => {
  assert.equal(detectHiddenScheme('http://image-cdn.example.com/a.jpg'), null);
});

check('背景图外站主机在多层解码后仍被拒绝', () => {
  const encoded = encodeURIComponent(
    'http://evil-tracker.example.net/steal?x=http://files.example.com',
  );
  const v = classifyUrl(encoded, nodeResolver);
  assert.equal(v.ok, false);
  assert.equal(v.reason, 'host-not-allowlisted');
});

console.log(`\n${passed} 个单元测试全部通过`);

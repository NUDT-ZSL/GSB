const navigationStart = performance.now();

const params = new URLSearchParams(window.location.search);
const requestedSheet = params.get('sheet') ?? 'release';
const density = params.get('density') === 'sparse' ? 'sparse' : 'dense';

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function buildTerrain() {
  const svg = document.getElementById('terrain');
  const ns = 'http://www.w3.org/2000/svg';
  let seed = 20261211;
  const rng = () => {
    seed = (seed + 0x6d2b79f5) >>> 0;
    let t = seed;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  for (let ring = 0; ring < 22; ring += 1) {
    const cx = 180 + rng() * 920;
    const cy = 120 + rng() * 480;
    const radiusX = 60 + rng() * 260;
    const radiusY = 30 + rng() * 150;
    const points = 14;
    let path = '';
    for (let i = 0; i <= points; i += 1) {
      const angle = (i / points) * Math.PI * 2;
      const wobble = 0.82 + rng() * 0.36;
      const x = cx + Math.cos(angle) * radiusX * wobble;
      const y = cy + Math.sin(angle) * radiusY * wobble;
      path += `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)} `;
    }
    const pathEl = document.createElementNS(ns, 'path');
    pathEl.setAttribute('d', `${path}Z`);
    if (ring % 5 === 0) pathEl.classList.add('major');
    svg.appendChild(pathEl);
  }
}

function buildProbeElement(selector, ruleIndex, probeRoot) {
  if (selector === ':root' || selector === 'html') {
    document.documentElement.dataset.probeRule = String(ruleIndex);
    return;
  }
  const compounds = selector.split(/\s+/).filter(Boolean);
  let parent = probeRoot;
  let innermost = null;
  for (const compound of compounds) {
    const element = document.createElement('div');
    const tokenRegex = /(#[A-Za-z0-9_-]+|\.[A-Za-z0-9_-]+|\[[^\]]+\]|[A-Za-z][A-Za-z0-9_-]*)/g;
    let match;
    while ((match = tokenRegex.exec(compound)) !== null) {
      const token = match[0];
      if (token.startsWith('#')) {
        element.id = token.slice(1);
      } else if (token.startsWith('.')) {
        element.classList.add(token.slice(1));
      } else if (token.startsWith('[')) {
        const inner = token.slice(1, -1);
        const attrMatch = /^([A-Za-z_][\w-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\]\s]+)))?$/.exec(inner);
        if (attrMatch) {
          element.setAttribute(attrMatch[1], attrMatch[2] ?? attrMatch[3] ?? attrMatch[4] ?? '');
        }
      }
    }
    parent.appendChild(element);
    parent = element;
    innermost = element;
  }
  if (innermost) innermost.dataset.probeRule = String(ruleIndex);
}

async function main() {
  buildTerrain();
  const manifest = await fetch('data/manifest.json').then((response) => {
    if (!response.ok) throw new Error(`预览清单加载失败 ${response.status}`);
    return response.json();
  });
  const sheet = manifest.sheets.find((item) => item.id === requestedSheet) ?? manifest.sheets[manifest.sheets.length - 1];
  document.getElementById('sheet-name').textContent = `${sheet.id} · ${sheet.version} · ${sheet.declarations} 条声明`;

  document.querySelectorAll('.density-switch a').forEach((anchor) => {
    const targetDensity = anchor.dataset.density;
    anchor.href = `preview.html?sheet=${encodeURIComponent(sheet.id)}&density=${targetDensity}`;
    if (targetDensity === density) anchor.classList.add('active');
  });
  document.querySelector('.back-link').href = `index.html?sheet=${encodeURIComponent(sheet.id)}`;

  await new Promise((resolve, reject) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = sheet.css;
    link.onload = resolve;
    link.onerror = () => reject(new Error(`同源样式表加载失败：${sheet.css}`));
    document.head.appendChild(link);
  });

  const labelSet = await fetch(sheet.labels[density]).then((response) => response.json());
  const probes = await fetch(sheet.probes).then((response) => response.json());

  const labelsLayer = document.getElementById('labels');
  const fragment = document.createDocumentFragment();
  for (const label of labelSet.labels) {
    const element = document.createElement('div');
    element.className = label.classes.join(' ');
    element.textContent = label.text;
    element.style.left = `${label.x}px`;
    element.style.top = `${label.y}px`;
    for (const [name, value] of Object.entries(label.attrs ?? {})) {
      element.setAttribute(name, value);
    }
    fragment.appendChild(element);
  }
  labelsLayer.appendChild(fragment);
  window.__labelCount = labelSet.labels.length;

  const probeRoot = document.getElementById('style-probes');
  probes.forEach((probe, index) => buildProbeElement(probe.selector, index, probeRoot));
  window.__sheetSelectors = probes.map((probe) => probe.selector);
  window.__sheetId = sheet.id;
  window.__sheetSha256 = sheet.sha256;

  const legendKinds = [
    ['高程注记', '#7a4a1e'], ['山峰/山口', '#5b3a1e'], ['居民点', '#334155'],
    ['水系', '#1d6fa5'], ['道路', '#b06a2c'], ['救援点', '#c0392b'], ['等高线', '#8a6d3b'],
  ];
  document.getElementById('legend').innerHTML = legendKinds
    .map(([label, color]) => `<span class="item"><span class="swatch" style="background:${color}"></span>${escapeHtml(label)}</span>`)
    .join('');

  void labelsLayer.offsetHeight;
  try {
    await Promise.race([
      document.fonts.ready,
      new Promise((resolve) => setTimeout(resolve, 800)),
    ]);
  } catch {
    // 字体就绪等待失败不阻断绘制计时
  }

  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      window.__renderCompleteMs = performance.now();
      window.__renderElapsedSinceScriptMs = performance.now() - navigationStart;
      window.__previewReady = true;
      document.getElementById('render-stat').textContent =
        `${labelSet.count} 条注记（${density}）· 首屏绘制 ${Math.round(window.__renderCompleteMs)} ms`;
    });
  });
}

main().catch((error) => {
  window.__previewError = error instanceof Error ? error.message : String(error);
  document.getElementById('render-stat').textContent = `预览加载失败：${window.__previewError}`;
});

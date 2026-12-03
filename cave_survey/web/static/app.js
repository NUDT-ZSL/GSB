/* Cave AO diagnostic frontend: zero external dependencies. */
"use strict";

const SOURCE_COLORS = { 1: [0, 200, 255], 2: [255, 180, 0], 3: [247, 37, 200] };
const SOURCE_NAMES = { 1: "凹腔轮廓", 2: "突岩投影边缘", 3: "支洞入口" };

const state = {
  sessions: [],
  sid: null,
  bundle: null,      // decoded layers + meta
  selected: null,    // {x,y}
  trace: null,
};

const canvas = document.getElementById("viewCanvas");
const ctx = canvas.getContext("2d");
const polar = document.getElementById("polarCanvas");
const pctx = polar.getContext("2d");

function b64ToU8(b64) {
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

async function fetchJson(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`${url} -> ${resp.status}`);
  return resp.json();
}

function setStatus(text) {
  document.getElementById("status").textContent = text;
}

async function loadSessions() {
  const data = await fetchJson("/api/sessions");
  state.sessions = data.sessions;
  const sel = document.getElementById("sessionSelect");
  sel.innerHTML = "";
  for (const s of data.sessions) {
    const opt = document.createElement("option");
    opt.value = s.sid;
    const flag = s.cache_ready ? "" : "（未生成缓存）";
    opt.textContent = `${s.label} [真值 ${s.truth_pass}/${s.truth_total}]${flag}`;
    sel.appendChild(opt);
  }
  const preferred = ["st03_closeup", "st01_oblique", "st04_branch_closeup", "st05_rock_closeup", "st02_oblique"];
  const firstReady = data.sessions.find((s) => s.cache_ready);
  state.sid = (preferred.find((p) => data.sessions.some((s) => s.sid === p && s.cache_ready)) || firstReady?.sid || data.sessions[0]?.sid);
  sel.value = state.sid;
  await loadState();
}

async function loadState() {
  const sid = document.getElementById("sessionSelect").value;
  state.sid = sid;
  state.selected = null;
  state.trace = null;
  setStatus("加载 " + sid + " …");
  const data = await fetchJson(`/api/state?sid=${encodeURIComponent(sid)}`);
  canvas.width = data.width;
  canvas.height = data.height;
  state.bundle = {
    width: data.width,
    height: data.height,
    aoDen: b64ToU8(data.layers.ao_den_u8),
    aoRaw: b64ToU8(data.layers.ao_raw_u8),
    contact: b64ToU8(data.layers.contact_u8),
    source: b64ToU8(data.layers.source_u8),
    valid: b64ToU8(data.layers.valid_u8),
    meta: data.meta,
  };
  render();
  renderTruthTable();
  renderBoundaryList();
  renderNoiseReport();
  document.getElementById("inspector").innerHTML = '<div class="inspector-empty">点击图像任意像素，查看该点采样方向遮挡分布与真值对照。</div>';
  polar.hidden = true;
  document.getElementById("asciiPanel").hidden = true;
  setStatus(`${sid} · ${data.width}×${data.height} · 边界组件 ${data.meta.boundaries.kept_components}`);
}

function layerChecked(id) { return document.getElementById(id).checked; }

function render() {
  const b = state.bundle;
  if (!b) return;
  const { width: W, height: H } = b;
  const showRaw = layerChecked("layerRaw");
  const showDen = layerChecked("layerDen");
  const showContact = layerChecked("layerContact");
  const showBoundary = layerChecked("layerBoundary");
  const showAnchor = layerChecked("layerAnchor");
  const showTruth = layerChecked("layerTruth");
  const ao = showRaw ? b.aoRaw : (showDen || !showRaw ? b.aoDen : b.aoDen);

  const img = ctx.createImageData(W, H);
  const out = img.data;
  for (let i = 0; i < W * H; i++) {
    let gray = 255 - ao[i]; // ao u8 where 255 == fully occluded
    let r = gray, g = gray, bl = gray;
    if (b.valid[i] === 0) { r = 232; g = 236; bl = 244; }
    if (showContact && b.contact[i] > 40) {
      r = Math.round(r * 0.45 + 255 * 0.55);
      g = Math.round(g * 0.45 + 40 * 0.55);
      bl = Math.round(bl * 0.45 + 40 * 0.55);
    }
    if (showBoundary && b.source[i] > 0) {
      const c = SOURCE_COLORS[b.source[i]] || [255, 255, 255];
      r = c[0]; g = c[1]; bl = c[2];
    }
    const k = i * 4;
    out[k] = r; out[k + 1] = g; out[k + 2] = bl; out[k + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);

  if (showAnchor) drawAnchors();
  if (showTruth) drawTruthMarkers();
  if (state.selected) drawCrosshair(state.selected.x, state.selected.y);
}

function drawAnchors() {
  const polys = state.bundle.meta.anchor_polys_2d || {};
  const colors = { recess: "#00c8ff", rock: "#ffb400", branch: "#f725c8" };
  ctx.save();
  ctx.lineWidth = 1.4;
  ctx.setLineDash([5, 4]);
  for (const key of Object.keys(polys)) {
    ctx.strokeStyle = colors[key] || "#ffffff";
    for (const poly of polys[key]) {
      if (!poly || poly.length < 2) continue;
      ctx.beginPath();
      ctx.moveTo(poly[0][0], poly[0][1]);
      for (let i = 1; i < poly.length; i++) ctx.lineTo(poly[i][0], poly[i][1]);
      ctx.stroke();
    }
  }
  ctx.restore();
}

function drawTruthMarkers() {
  for (const t of state.bundle.meta.truth || []) {
    const [x, y] = t.pixel;
    const ok = t.within_tolerance;
    ctx.save();
    ctx.strokeStyle = ok ? "#2ecc71" : "#ff4d4d";
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.arc(x, y, 7, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = ok ? "#2ecc71" : "#ff4d4d";
    ctx.font = "bold 11px monospace";
    ctx.fillText(t.id, x + 10, y - 8);
    ctx.restore();
  }
}

function drawCrosshair(x, y) {
  ctx.save();
  ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 3]);
  ctx.beginPath();
  ctx.moveTo(x - 14, y); ctx.lineTo(x + 14, y);
  ctx.moveTo(x, y - 14); ctx.lineTo(x, y + 14);
  ctx.stroke();
  ctx.restore();
}

function renderTruthTable() {
  const tbody = document.querySelector("#truthTable tbody");
  tbody.innerHTML = "";
  for (const t of state.bundle.meta.truth || []) {
    const tr = document.createElement("tr");
    tr.style.cursor = "pointer";
    tr.innerHTML = `<td>${t.id}</td><td>${t.pixel[0]},${t.pixel[1]}</td>` +
      `<td>${t.expected_ao.toFixed(3)}</td>` +
      `<td>${t.estimated_ao_raw === null ? "—" : t.estimated_ao_raw.toFixed(3)}</td>` +
      `<td>${t.deviation_raw.toFixed(3)}</td>` +
      `<td><span class="pill ${t.within_tolerance ? "ok" : "bad"}">${t.within_tolerance ? "通过" : "超差"}</span></td>`;
    tr.addEventListener("click", () => selectPixel(t.pixel[0], t.pixel[1]));
    tbody.appendChild(tr);
  }
}

function renderBoundaryList() {
  const list = document.getElementById("boundaryList");
  const comps = state.bundle.meta.boundary_components || [];
  document.getElementById("boundarySummary").textContent =
    `共 ${state.bundle.meta.boundaries.kept_components} 条连续带 / ${state.bundle.meta.boundaries.edge_pixels} 边缘像素`;
  list.innerHTML = "";
  const sorted = [...comps].sort((a, b) => b.pixel_count - a.pixel_count).slice(0, 24);
  for (const c of sorted) {
    const color = c.source_code === 1 ? "var(--recess)" : c.source_code === 2 ? "var(--rock)" : c.source_code === 3 ? "var(--branch)" : "var(--muted)";
    const div = document.createElement("div");
    div.className = "boundary-item";
    div.style.borderLeftColor = color;
    const meds = Object.entries(c.anchor_median_dist_px).map(([k, v]) => `${k}≥${v}px`).join("  ");
    div.innerHTML = `<div class="bi-head"><span>#${c.component_id} ${c.source_name}</span>` +
      `<span>${c.pixel_count} px · 跨度 ${c.span_px_major_axis}</span></div>` +
      `<div class="bi-meta">bbox=[${c.bbox_xyxy.join(",")}] centroid=(${c.centroid_xy.join(",")})<br>` +
      `锚点中位距: ${meds} · 梯度均值 ${c.gradient_mean}</div>`;
    list.appendChild(div);
  }
}

function renderNoiseReport() {
  const m = state.bundle.meta;
  const noise = m.noise || {};
  const den = m.denoise || {};
  const raster = m.raster || {};
  const el = document.getElementById("noiseReport");
  const top = (den.top_diff_pixels || []).slice(0, 6).map((item) =>
    `<tr><td>${item.rank}</td><td>${item.pixel[0]},${item.pixel[1]}</td>` +
    `<td>${item.ao_raw.toFixed(3)}</td><td>${item.ao_denoised.toFixed(3)}</td>` +
    `<td>${item.abs_diff.toFixed(3)}</td><td>${item.sampling_noise_std.toFixed(3)}</td></tr>`).join("");
  el.innerHTML =
    `每像素采样数 <code>${noise.samples_per_pixel}</code>；噪声标准差均值 <code>${noise.noise_std_mean}</code>，最大 <code>${noise.noise_std_max}</code><br>` +
    `滤波前后最大差异 <code>${den.max_abs_diff}</code>；差异最大像素见 ASCII/报告。<br>` +
    `缓冲有效像素 <code>${raster.valid_pixels}</code> / ${raster.total_pixels}；` +
    `无覆盖 <code>${raster.uncovered_pixels}</code>，零导数法线 <code>${raster.zero_derivative_normal_pixels}</code>，` +
    `针状三角形像素 <code>${raster.needle_triangle_pixels}</code>，退化三角形 <code>${(raster.degenerate_triangles || []).length}</code>。` +
    (top ? `<table class="data-table" style="margin-top:8px"><thead><tr><th>#</th><th>像素</th><th>原始</th><th>去噪</th><th>|Δ|</th><th>σ噪声</th></tr></thead><tbody>${top}</tbody></table>` : "");
}

async function selectPixel(x, y) {
  state.selected = { x, y };
  render();
  const inspector = document.getElementById("inspector");
  inspector.innerHTML = '<div class="inspector-empty">采样追踪中…</div>';
  polar.hidden = true;
  try {
    const t = await fetchJson(`/api/pixel?sid=${encodeURIComponent(state.sid)}&x=${x}&y=${y}`);
    state.trace = t;
    renderInspector(t);
    drawPolar(t);
    polar.hidden = false;
  } catch (err) {
    inspector.innerHTML = `<div class="truth-card bad">追踪失败: ${err.message}</div>`;
  }
}

function renderInspector(t) {
  const el = document.getElementById("inspector");
  const degen = (t.degen_reasons || []).length ? t.degen_reasons.join("；") : "无退化";
  let truthHtml = "";
  if (t.truth) {
    const tr = t.truth;
    const cls = tr.within_tolerance ? "ok" : "bad";
    truthHtml = `<div class="truth-card ${cls}">
      <b>解析真值对照 · ${tr.id}</b><br>
      解析 AO = ${tr.expected_ao.toFixed(3)}　本像素原始估计 = ${tr.estimated_ao_raw === null ? "—" : tr.estimated_ao_raw.toFixed(3)}<br>
      偏差 = ${tr.deviation_raw.toFixed(3)} / 容差 ${tr.tolerance.toFixed(2)}　${tr.within_tolerance ? "✅ 在容差内" : "❌ 超差（图中红圈）"}<br>
      接触阴影估计 ${tr.contact_estimated} / 期望 ${tr.contact_expected}
    </div>`;
  }
  el.innerHTML = `
    <dl class="inspector-grid">
      <dt>像素</dt><dd>(${t.pixel[0]}, ${t.pixel[1]})</dd>
      <dt>表面标签</dt><dd>${t.tag_name} (tag=${t.tag})</dd>
      <dt>深度</dt><dd>${t.depth === null ? "无覆盖" : t.depth.toFixed(3) + " m"}</dd>
      <dt>单位法线</dt><dd>[${(t.normal || []).map((v) => v.toFixed(2)).join(", ")}]</dd>
      <dt>退化标记</dt><dd>${degen}</dd>
      <dt>采样遮蔽比例</dt><dd>${(t.blocked_fraction * 100).toFixed(1)}% (${t.sample_count} 方向)</dd>
    </dl>${truthHtml}`;
}

function drawPolar(t) {
  const size = 240, cx = size / 2, cy = size / 2, R = 96;
  pctx.clearRect(0, 0, size, size);
  pctx.fillStyle = "#0a0f1a";
  pctx.fillRect(0, 0, size, size);
  pctx.strokeStyle = "#2a3a52";
  pctx.lineWidth = 1;
  for (const rr of [R / 3, (2 * R) / 3, R]) {
    pctx.beginPath(); pctx.arc(cx, cy, rr, 0, Math.PI * 2); pctx.stroke();
  }
  pctx.beginPath(); pctx.moveTo(cx - R, cy); pctx.lineTo(cx + R, cy);
  pctx.moveTo(cx, cy - R); pctx.lineTo(cx, cy + R); pctx.stroke();
  for (const s of t.samples || []) {
    const [lx, ly, lz] = s.dir_local;
    const px = cx + lx * R;
    const py = cy - ly * R;
    pctx.fillStyle = s.blocked ? "#ff4d4d" : "#2ecc71";
    pctx.beginPath();
    pctx.arc(px, py, s.blocked ? 3.2 : 2.2, 0, Math.PI * 2);
    pctx.fill();
  }
  pctx.fillStyle = "#93a4bd";
  pctx.font = "11px monospace";
  pctx.fillText("半球采样方向（切平面投影；红=遮挡 绿=开放）", 12, size - 8);
}

canvas.addEventListener("click", (e) => {
  const rect = canvas.getBoundingClientRect();
  const x = Math.floor(((e.clientX - rect.left) / rect.width) * canvas.width);
  const y = Math.floor(((e.clientY - rect.top) / rect.height) * canvas.height);
  if (x >= 0 && y >= 0 && x < canvas.width && y < canvas.height) selectPixel(x, y);
});

document.getElementById("sessionSelect").addEventListener("change", loadState);
document.getElementById("layerDen").addEventListener("change", (e) => {
  if (e.target.checked) document.getElementById("layerRaw").checked = false;
  else document.getElementById("layerDen").checked = true; // base map always present
  render();
});
document.getElementById("layerRaw").addEventListener("change", (e) => {
  if (e.target.checked) document.getElementById("layerDen").checked = false;
  else document.getElementById("layerRaw").checked = true;
  render();
});
for (const id of ["layerContact", "layerBoundary", "layerAnchor", "layerTruth"]) {
  document.getElementById(id).addEventListener("change", render);
}
document.getElementById("asciiBtn").addEventListener("click", async () => {
  const panel = document.getElementById("asciiPanel");
  if (!panel.hidden) { panel.hidden = true; return; }
  panel.hidden = false;
  panel.textContent = "加载 ASCII …";
  const resp = await fetch(`/api/ascii?sid=${encodeURIComponent(state.sid)}&width=110`);
  panel.textContent = await resp.text();
});

loadSessions().catch((err) => setStatus("加载失败: " + err.message));

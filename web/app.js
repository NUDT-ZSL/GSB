"use strict";

const state = {
  index: null,
  current: null,
  detail: null,
  versions: new Map(),
  zoom: 2,
  panX: 0,
  panY: 0,
};

const tabs = document.getElementById("component-tabs");
const image = document.getElementById("main-image");
const viewport = document.getElementById("viewport");
const layerSelect = document.getElementById("layer-select");
const zoomRange = document.getElementById("zoom-range");
const zoomLabel = document.getElementById("zoom-label");

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) throw new Error(`${url} -> ${response.status}`);
  return response.json();
}

async function loadIndex() {
  state.index = await fetchJson("/api/components");
  tabs.innerHTML = "";
  state.index.components.forEach((component) => {
    state.versions.set(component.component_id, component.version);
    const button = document.createElement("button");
    button.textContent = component.component_id;
    button.dataset.id = component.component_id;
    button.addEventListener("click", () => switchComponent(component.component_id));
    tabs.appendChild(button);
  });
  const first = state.index.components[0];
  if (first) await switchComponent(first.component_id);
}

async function switchComponent(componentId) {
  document.querySelectorAll(".tabs button").forEach((button) => {
    button.classList.toggle("active", button.dataset.id === componentId);
  });
  const expected = state.versions.get(componentId);
  const query = new URLSearchParams({ id: componentId });
  if (expected) query.set("version", expected);
  const detail = await fetchJson(`/api/component?${query.toString()}`);
  if (expected && detail.version !== expected) {
    setVersionBadge(false, `版本不一致：本地 ${expected} / 接口 ${detail.version}`);
  } else if (!detail.version_valid) {
    setVersionBadge(false, "结果版本校验失败");
  } else {
    setVersionBadge(true, `版本 ${detail.version}`);
  }
  state.current = componentId;
  state.detail = detail;
  state.versions.set(componentId, detail.version);
  renderDetail();
}

function setVersionBadge(ok, text) {
  const badge = document.getElementById("version-badge");
  badge.textContent = text;
  badge.className = `badge ${ok ? "ok" : "bad"}`;
}

function renderDetail() {
  const detail = state.detail;
  const accuracy = detail.accuracy;
  const accuracyBadge = document.getElementById("accuracy-badge");
  accuracyBadge.textContent = accuracy.all_passed ? "精度验收通过" : "精度验收未通过";
  accuracyBadge.className = `badge ${accuracy.all_passed ? "ok" : "bad"}`;

  const score = detail.continuity.score;
  document.getElementById("score-value").textContent = score.toFixed(1);
  document.querySelector(".score-ring").style.setProperty("--pct", score);

  const metrics = [
      ["LBP 卡方距离", detail.continuity.lbp_chi, detail.continuity.thresholds.lbp_chi_limit, true],
      ["HOG 卡方距离", detail.continuity.hog_chi, detail.continuity.thresholds.hog_chi_limit, true],
      ["边界平均梯度跳变", detail.blending.mean_gradient_jump, detail.blending.seam_threshold, true],
      ["梯度连续性指数", detail.blending.gradient_continuity_index, 0.7, false],
      ["边缘偏移 P95 (px)", accuracy.edges.edge_offset_p95_px ?? 0, accuracy.tolerances.edge_offset_px, true],
      ["方向偏差 P95 (°)", accuracy.orientation.angle_bias_deg_p95 ?? 0, accuracy.tolerances.orientation_deg, true],
      ["像素 RMSE", accuracy.pixels.rmse, 30, true],
      ["PSNR (dB)", accuracy.pixels.psnr_db, 24, false],
  ];
  document.getElementById("metric-list").innerHTML = metrics.map(([name, value, limit, lower]) => {
    const good = lower ? value <= limit : value >= limit;
    return `<li><span class="name">${name}</span><span class="${good ? "good" : "bad"}">${format(value)}</span></li>`;
  }).join("");

  const seams = detail.seams || [];
  const seamItems = [
    ["接缝像素数", detail.blending.seam_pixel_count],
    ["最大梯度跳变", detail.blending.max_gradient_jump.toFixed(2)],
    ["P95 梯度跳变", detail.blending.p95_gradient_jump.toFixed(2)],
    ["接缝连通域", seams.length],
  ];
  document.getElementById("seam-list").innerHTML = seamItems
    .map(([name, value]) => `<li><span class="name">${name}</span><span>${value}</span></li>`)
    .join("");

  const excess = detail.continuity.excess_regions || [];
  const excessBox = document.getElementById("excess-list");
  excessBox.innerHTML = excess.length
    ? excess.map((region) => `
      <div class="excess-item" data-center="${region.center.join(",")}">
        <code>#${region.region_id}</code> bbox [${region.bbox.join(", ")}]
        <br>LBP χ²=${region.lbp_chi} · HOG χ²=${region.hog_chi}
        <br>超限项：${region.exceeds.join(" / ")}
      </div>`).join("")
    : '<p class="hint">无超限区域。</p>';
  excessBox.querySelectorAll(".excess-item").forEach((node) => {
    node.addEventListener("click", () => {
      const [cy, cx] = node.dataset.center.split(",").map(Number);
      centerOn(cx, cy);
    });
  });

  const rows = detail.synthesis.fill_order.slice(0, 8).map((record) => `
    <tr>
      <td>${record.order}</td>
      <td>(${record.target_y}, ${record.target_x})</td>
      <td>(${record.source_y}, ${record.source_x})</td>
      <td>${record.matching_cost}</td>
      <td>${record.angle_gap_deg}</td>
    </tr>`).join("");
  document.querySelector("#fill-table tbody").innerHTML = rows;
  setLayer();
}

function format(value) {
  return typeof value === "number" ? value.toFixed(3) : value;
}

function setLayer() {
  const layer = layerSelect.value;
  image.src = state.detail.images[layer];
  applyTransform();
}

function applyTransform() {
  image.style.transform =
    `translate(calc(-50% + ${state.panX}px), calc(-50% + ${state.panY}px)) scale(${state.zoom})`;
}

function centerOn(x, y) {
  const rect = viewport.getBoundingClientRect();
  state.panX = rect.width / 2 - (x + 0.5) * state.zoom;
  state.panY = rect.height / 2 - (y + 0.5) * state.zoom;
  applyTransform();
}

layerSelect.addEventListener("change", setLayer);
zoomRange.addEventListener("input", () => {
  state.zoom = Number(zoomRange.value);
  zoomLabel.textContent = `${state.zoom.toFixed(2)}×`;
  applyTransform();
});
document.getElementById("reset-view").addEventListener("click", () => {
  state.panX = state.panY = 0;
  state.zoom = 2;
  zoomRange.value = "2";
  zoomLabel.textContent = "2.00×";
  applyTransform();
});
image.addEventListener("dblclick", () => {
  state.panX = state.panY = 0;
  applyTransform();
});

let dragging = false;
let lastX = 0;
let lastY = 0;
viewport.addEventListener("pointerdown", (event) => {
  dragging = true;
  lastX = event.clientX;
  lastY = event.clientY;
  viewport.classList.add("dragging");
  viewport.setPointerCapture(event.pointerId);
});
viewport.addEventListener("pointermove", (event) => {
  if (!dragging) return;
  state.panX += event.clientX - lastX;
  state.panY += event.clientY - lastY;
  lastX = event.clientX;
  lastY = event.clientY;
  applyTransform();
});
viewport.addEventListener("pointerup", () => {
  dragging = false;
  viewport.classList.remove("dragging");
});

loadIndex().catch((error) => {
  document.getElementById("version-badge").textContent = `加载失败：${error.message}`;
  document.getElementById("version-badge").className = "badge bad";
});

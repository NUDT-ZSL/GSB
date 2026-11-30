const state = {
  data: null,
  selectedShotId: null,
  selectedTrackId: null,
  frameIndex: 0,
  activeTab: "links",
  linkFilter: "all",
  playTimer: null,
  tracksById: new Map(),
  tracksByShot: new Map(),
  candidateTrack: new Map(),
  subjects: new Map(),
};

const els = {
  datasetMeta: document.getElementById("datasetMeta"),
  metrics: document.getElementById("metrics"),
  shotList: document.getElementById("shotList"),
  shotCount: document.getElementById("shotCount"),
  trackList: document.getElementById("trackList"),
  trackCount: document.getElementById("trackCount"),
  sceneKicker: document.getElementById("sceneKicker"),
  sceneTitle: document.getElementById("sceneTitle"),
  framePill: document.getElementById("framePill"),
  canvas: document.getElementById("sceneCanvas"),
  canvasHint: document.getElementById("canvasHint"),
  frameSlider: document.getElementById("frameSlider"),
  playButton: document.getElementById("playButton"),
  timeReadout: document.getElementById("timeReadout"),
  candidateReadout: document.getElementById("candidateReadout"),
  trackEvidencePanel: document.getElementById("trackEvidencePanel"),
  linkList: document.getElementById("linkList"),
  linkFilter: document.getElementById("linkFilter"),
  decisionSummary: document.getElementById("decisionSummary"),
  decisionList: document.getElementById("decisionList"),
  errorCount: document.getElementById("errorCount"),
  errorList: document.getElementById("errorList"),
  candidateTableBody: document.getElementById("candidateTableBody"),
  candidateTableCount: document.getElementById("candidateTableCount"),
  incrementalReport: document.getElementById("incrementalReport"),
  reloadButton: document.getElementById("reloadButton"),
  recomputeButton: document.getElementById("recomputeButton"),
  tabBar: document.getElementById("tabBar"),
  toast: document.getElementById("toast"),
};

const palette = [
  "#4ed6d0", "#75a9ff", "#ffbd66", "#ff8fa3", "#b690ff",
  "#73d99b", "#f08c5b", "#6ed4ff", "#d1d76f", "#de9bff",
];

const reasonLabels = {
  LOW_CONFIDENCE: "低置信度",
  APPEARANCE_BOUNDARY_INTERVAL: "外观处于边界区间",
  AMBIGUOUS_CANDIDATE_ASSOCIATION: "候选竞争接近",
  LONG_OCCLUSION: "长时间遮挡终止",
  RECONNECTED_AFTER_OCCLUSION: "遮挡后重连",
  OCCLUDED_OR_MISSED_DETECTIONS: "遮挡/漏检比例偏高",
};

const actionLabels = {
  confirm: "确认关联",
  reject: "拒绝关联",
  rebind: "人工改绑",
};

const statusLabels = {
  auto: "自动关联",
  pending_review: "待复核",
  confirmed: "已确认",
  rejected: "已拒绝",
  superseded: "已被改绑替代",
};

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function pct(value) {
  return `${Math.round(Number(value || 0) * 100)}%`;
}

function fixed(value, digits = 3) {
  return Number(value || 0).toFixed(digits);
}

function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value));
}

function subjectName(subjectId) {
  const subject = state.subjects.get(subjectId);
  return subject ? subject.display_name : (subjectId || "未识别主体");
}

function trackColor(trackId) {
  let hash = 0;
  for (const char of String(trackId)) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return palette[hash % palette.length];
}

function selectedShot() {
  if (!state.data) return null;
  return state.data.shots.find((shot) => shot.shot_id === state.selectedShotId) || null;
}

function selectedTrack() {
  return state.tracksById.get(state.selectedTrackId) || null;
}

function selectedFrame() {
  const shot = selectedShot();
  if (!shot || !shot.frames.length) return null;
  return shot.frames[clamp(state.frameIndex, 0, shot.frames.length - 1)];
}

function buildLookups() {
  state.tracksById = new Map();
  state.tracksByShot = new Map();
  state.candidateTrack = new Map();
  state.subjects = new Map();
  for (const subject of state.data.dataset.subjects || []) {
    state.subjects.set(subject.subject_id, subject);
  }
  for (const track of state.data.tracks) {
    state.tracksById.set(track.track_id, track);
    if (!state.tracksByShot.has(track.shot_id)) state.tracksByShot.set(track.shot_id, []);
    state.tracksByShot.get(track.shot_id).push(track);
    for (const evidence of track.evidence || []) {
      state.candidateTrack.set(evidence.candidate_id, { track, evidence });
    }
  }
  for (const tracks of state.tracksByShot.values()) {
    tracks.sort((a, b) => a.start_frame - b.start_frame || a.track_id.localeCompare(b.track_id));
  }
}

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) {
    const message = payload?.error?.message || `请求失败 (${response.status})`;
    throw new Error(message);
  }
  return payload;
}

async function loadData(showMessage = false) {
  stopPlayback();
  try {
    const payload = await api("/api/bootstrap");
    state.data = payload.analysis;
    buildLookups();
    const shots = state.data.shots;
    if (!shots.length) {
      state.selectedShotId = null;
      state.selectedTrackId = null;
    } else {
      if (!shots.some((shot) => shot.shot_id === state.selectedShotId)) {
        state.selectedShotId = shots[0].shot_id;
      }
      const tracks = state.tracksByShot.get(state.selectedShotId) || [];
      if (!tracks.some((track) => track.track_id === state.selectedTrackId)) {
        state.selectedTrackId = tracks[0]?.track_id || null;
      }
      const shot = selectedShot();
      state.frameIndex = clamp(state.frameIndex, 0, Math.max(0, shot.frames.length - 1));
    }
    renderAll();
    if (showMessage) toast("数据已刷新");
  } catch (error) {
    toast(error.message, true);
    throw error;
  }
}

function renderAll() {
  if (!state.data) return;
  renderDatasetMeta();
  renderMetrics();
  renderShots();
  renderTracks();
  renderScene();
  renderTrackEvidence();
  renderLinks();
  renderDecisions();
  renderQuality();
  renderIncremental();
}

function renderDatasetMeta() {
  const dataset = state.data.dataset;
  els.datasetMeta.innerHTML = `
    <span class="status-chip live">LOCAL · READY</span>
    <span class="meta-chip">${esc(dataset.name)}</span>
    <span class="meta-chip">seed <strong>${esc(dataset.seed)}</strong></span>
    <span class="meta-chip">特征 <strong>${esc(dataset.feature_dim)}d</strong></span>
    <span class="meta-chip">${esc(dataset.library_version)}</span>
  `;
}

function renderMetrics() {
  const stats = state.data.stats;
  const summary = state.data.run_summary;
  const cards = [
    ["有效镜头", stats.shot_count, `跳过 ${stats.skipped_shot_count}`, ""],
    ["检测候选", stats.candidate_count, "含初始相似度标注", ""],
    ["镜头内轨迹", stats.track_count, `重算 ${summary.recomputed_shot_count} 镜`, "green"],
    ["跨镜关联", stats.cross_link_count, `沿用 ${summary.preserved_cross_links} 条`, "green"],
    ["待复核", stats.pending_review_link_count + stats.track_review_count,
      `${stats.pending_review_link_count} 关联 / ${stats.track_review_count} 轨迹`, "amber"],
    ["跳过镜头", stats.skipped_shot_count, "按业务错误码隔离", stats.skipped_shot_count ? "red" : ""],
  ];
  els.metrics.innerHTML = cards.map(([label, value, note, tone]) => `
    <div class="metric ${tone}">
      <div class="metric-label">${esc(label)}</div>
      <div class="metric-value">${esc(value)}</div>
      <div class="metric-note">${esc(note)}</div>
    </div>
  `).join("");
}

function renderShots() {
  const shots = state.data.shots;
  els.shotCount.textContent = shots.length;
  const errorShots = new Set(state.data.errors.map((error) => error.shot_id));
  els.shotList.innerHTML = shots.map((shot) => {
    const tracks = state.tracksByShot.get(shot.shot_id) || [];
    const reviewCount = tracks.filter((track) => track.needs_review).length;
    const active = shot.shot_id === state.selectedShotId ? "active" : "";
    const flags = [
      reviewCount ? `<span class="mini-flag review" title="${reviewCount} 条待复核轨迹"></span>` : "",
      errorShots.has(shot.shot_id) ? `<span class="mini-flag error" title="镜头校验失败"></span>` : "",
    ].join("");
    return `
      <button class="shot-item ${active}" data-shot-id="${esc(shot.shot_id)}" type="button">
        <span class="shot-index">${esc(String(shot.boundary.order).padStart(2, "0"))}</span>
        <span class="shot-copy">
          <strong>${esc(shot.boundary.label || shot.shot_id)}</strong>
          <span>${shot.frames.length} 帧 · ${tracks.length} 条轨迹 · ${fixed(shot.boundary.start_time)}s</span>
        </span>
        <span class="shot-flags">${flags}</span>
      </button>
    `;
  }).join("") || `<div class="empty-state compact"><p>没有有效镜头。</p></div>`;
}

function renderTracks() {
  const tracks = state.tracksByShot.get(state.selectedShotId) || [];
  els.trackCount.textContent = tracks.length;
  if (!tracks.length) {
    els.trackList.innerHTML = `<div class="empty-state compact"><p>当前镜头没有有效轨迹。</p></div>`;
    return;
  }
  if (!state.selectedTrackId) state.selectedTrackId = tracks[0].track_id;
  els.trackList.innerHTML = tracks.map((track) => {
    const color = trackColor(track.track_id);
    const active = track.track_id === state.selectedTrackId ? "active" : "";
    const review = track.needs_review ? `<i class="review-dot" title="待复核"></i>` : "";
    return `
      <button class="track-item ${active}" data-track-id="${esc(track.track_id)}" type="button">
        <span class="track-color" style="background:${color}"></span>
        <span class="track-copy">
          <strong>${review}${esc(track.track_id)}</strong>
          <span>${esc(subjectName(track.subject_id))} · 帧 ${track.start_frame}–${track.end_frame}${track.reconnect_count ? " · 已重连" : ""}</span>
        </span>
        <span class="track-score">${pct(track.confidence)}<small>置信度</small></span>
      </button>
    `;
  }).join("");
}

function renderScene() {
  const shot = selectedShot();
  const frame = selectedFrame();
  if (!shot || !frame) {
    els.canvasHint.style.display = "grid";
    els.sceneTitle.textContent = "等待载入";
    return;
  }
  els.canvasHint.style.display = "none";
  els.sceneKicker.textContent = `SHOT ${String(shot.boundary.order).padStart(2, "0")} · ${shot.shot_id}`;
  els.sceneTitle.textContent = shot.boundary.label || shot.shot_id;
  els.framePill.textContent = `帧 ${state.frameIndex + 1}/${shot.frames.length}`;
  els.frameSlider.max = Math.max(0, shot.frames.length - 1);
  els.frameSlider.value = state.frameIndex;
  els.timeReadout.textContent = `${fixed(frame.timestamp, 3)}s`;
  els.candidateReadout.textContent = `${frame.candidates.length} 个候选`;

  const canvas = els.canvas;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(rect.width * dpr);
  canvas.height = Math.round(rect.height * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = rect.width;
  const height = rect.height;
  const sceneW = Number(shot.width || 1280);
  const sceneH = Number(shot.height || 720);
  const scale = Math.min(width / sceneW, height / sceneH);
  const offsetX = (width - sceneW * scale) / 2;
  const offsetY = (height - sceneH * scale) / 2;
  const sx = (value) => offsetX + value * scale;
  const sy = (value) => offsetY + value * scale;

  const gradient = ctx.createLinearGradient(0, 0, width, height);
  gradient.addColorStop(0, "#091018");
  gradient.addColorStop(0.55, "#0b131b");
  gradient.addColorStop(1, "#080d12");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, width, height);

  ctx.save();
  ctx.strokeStyle = "rgba(120, 155, 180, 0.08)";
  ctx.lineWidth = 1;
  const grid = 80 * scale;
  for (let x = offsetX; x <= offsetX + sceneW * scale; x += grid) {
    ctx.beginPath(); ctx.moveTo(x, offsetY); ctx.lineTo(x, offsetY + sceneH * scale); ctx.stroke();
  }
  for (let y = offsetY; y <= offsetY + sceneH * scale; y += grid) {
    ctx.beginPath(); ctx.moveTo(offsetX, y); ctx.lineTo(offsetX + sceneW * scale, y); ctx.stroke();
  }
  ctx.strokeStyle = "rgba(78, 214, 208, 0.12)";
  ctx.strokeRect(offsetX, offsetY, sceneW * scale, sceneH * scale);
  ctx.restore();

  const tracks = state.tracksByShot.get(shot.shot_id) || [];
  for (const track of tracks) {
    const selected = track.track_id === state.selectedTrackId;
    const color = trackColor(track.track_id);
    drawTrackPath(ctx, track, sx, sy, color, selected);
  }

  for (const candidate of frame.candidates) {
    const mapped = state.candidateTrack.get(candidate.candidate_id);
    const track = mapped?.track || null;
    const selected = track && track.track_id === state.selectedTrackId;
    const color = track ? trackColor(track.track_id) : "#738291";
    const [x, y, w, h] = candidate.bbox;
    const px = sx(x);
    const py = sy(y);
    const pw = w * scale;
    const ph = h * scale;

    ctx.save();
    ctx.fillStyle = selected ? "rgba(255, 189, 102, 0.13)" : `${color}1f`;
    ctx.strokeStyle = selected ? "#ffbd66" : color;
    ctx.lineWidth = selected ? 2.1 : 1.35;
    if (!track) ctx.setLineDash([5, 4]);
    ctx.fillRect(px, py, pw, ph);
    ctx.strokeRect(px, py, pw, ph);
    ctx.setLineDash([]);

    const label = track
      ? `${track.track_id.replace("T-", "")} · ${subjectName(track.subject_id)}`
      : candidate.candidate_id;
    ctx.font = `600 ${Math.max(9, Math.min(12, 10 * scale + 7))}px "SFMono-Regular", monospace`;
    const textWidth = ctx.measureText(label).width;
    const labelY = Math.max(offsetY + 3, py - 18);
    ctx.fillStyle = selected ? "rgba(255,189,102,0.92)" : "rgba(7,14,19,0.84)";
    ctx.fillRect(px, labelY, textWidth + 10, 17);
    ctx.fillStyle = selected ? "#111820" : color;
    ctx.fillText(label, px + 5, labelY + 12);

    const simLabel = `${fixed(candidate.initial_similarity, 2)} · ${subjectName(candidate.initial_subject)}`;
    ctx.font = `500 ${Math.max(8, Math.min(10, 8 * scale + 6))}px "SFMono-Regular", monospace`;
    const simWidth = ctx.measureText(simLabel).width;
    ctx.fillStyle = "rgba(5,10,14,0.72)";
    ctx.fillRect(px, py + ph + 2, simWidth + 8, 15);
    ctx.fillStyle = "rgba(192,208,220,0.86)";
    ctx.fillText(simLabel, px + 4, py + ph + 13);
    ctx.restore();
  }

  ctx.save();
  ctx.font = '500 10px "SFMono-Regular", monospace';
  ctx.fillStyle = "rgba(158, 180, 197, 0.6)";
  ctx.fillText(`${sceneW}×${sceneH} · ${fixed(frame.timestamp, 3)}s`, offsetX + 8, offsetY + sceneH * scale - 9);
  ctx.restore();
}

function drawTrackPath(ctx, track, sx, sy, color, selected) {
  const points = [];
  for (const evidence of track.evidence || []) {
    if (evidence.kind === "birth" && evidence.bbox) {
      points.push({ frame: evidence.frame_index, bbox: evidence.bbox });
    } else if (evidence.bbox) {
      points.push({ frame: evidence.frame_index, bbox: evidence.bbox });
    }
  }
  if (points.length < 2) return;
  ctx.save();
  ctx.strokeStyle = selected ? "#ffbd66" : color;
  ctx.globalAlpha = selected ? 0.85 : 0.22;
  ctx.lineWidth = selected ? 2 : 1;
  let previous = null;
  for (const point of points) {
    const [x, y, w, h] = point.bbox;
    const cx = sx(x + w / 2);
    const cy = sy(y + h / 2);
    if (previous && point.frame - previous.frame <= 2) {
      ctx.beginPath();
      ctx.moveTo(previous.cx, previous.cy);
      ctx.lineTo(cx, cy);
      ctx.stroke();
    }
    previous = { cx, cy, frame: point.frame };
  }
  if (selected) {
    for (const point of points) {
      const [x, y, w, h] = point.bbox;
      ctx.beginPath();
      ctx.arc(sx(x + w / 2), sy(y + h / 2), 1.5, 0, Math.PI * 2);
      ctx.fillStyle = "#ffbd66";
      ctx.fill();
    }
  }
  ctx.restore();
}

function renderTrackEvidence() {
  const track = selectedTrack();
  if (!track) {
    els.trackEvidencePanel.innerHTML = `
      <div class="empty-state compact">
        <div class="empty-symbol">◎</div>
        <p>选择一条轨迹，查看外观距离、运动残差与匹配竞争证据。</p>
      </div>`;
    return;
  }
  const metrics = track.metrics;
  const reasons = (track.review_reasons || []).map((reason) => `
    <span class="reason-tag">${esc(reasonLabels[reason] || reason)}</span>
  `).join("");
  const metricCards = [
    ["外观一致性", metrics.appearance_consistency],
    ["运动连续性", metrics.motion_continuity],
    ["遮挡评分", metrics.occlusion_score],
    ["竞争余量", metrics.competition_score],
  ].map(([label, value]) => `
    <div class="submetric">
      <span>${esc(label)}</span>
      <strong>${fixed(value, 2)}</strong>
      <div class="submetric-bar"><i style="width:${pct(value)}"></i></div>
    </div>
  `).join("");
  const rows = (track.evidence || []).map((event) => `
    <tr class="${event.appearance_motion_conflict ? "conflict" : ""}">
      <td>${event.frame_index}</td>
      <td>${esc(event.kind)}</td>
      <td>${esc(event.candidate_id)}</td>
      <td>${fixed(event.appearance_distance, 4)}</td>
      <td>${fixed(event.motion_residual, 4)}</td>
      <td>${fixed(event.cost, 4)}</td>
      <td>${event.appearance_motion_conflict ? "冲突" : "—"}</td>
    </tr>
  `).join("");
  const termination = (track.termination_events || []).length
    ? `<div class="termination-note">
        ${track.termination_events.map((event) =>
          `第 ${event.frame_index} 帧判定超过最大空帧（实际空 ${event.empty_frames} 帧），已保留重连证据并标记待复核。`
        ).join("<br>")}
      </div>`
    : "";
  els.trackEvidencePanel.innerHTML = `
    <div class="track-detail">
      <div class="track-detail-head">
        <div>
          <div class="track-detail-title">
            <span class="detail-track-id" style="color:${trackColor(track.track_id)}">${esc(track.track_id)}</span>
            <span class="subject-tag">${esc(subjectName(track.subject_id))}</span>
            ${track.reconnected ? '<span class="reason-tag">遮挡后重连</span>' : ""}
          </div>
          <div class="detail-sub">${esc(track.shot_id)} · 有效帧 ${track.frame_count} / 跨度 ${track.span_frames} · 候选 ${track.evidence.length} 次</div>
          <div class="reason-row">${reasons}</div>
        </div>
        <div class="confidence-big">
          <strong style="color:${track.confidence < state.data.config.track_review_threshold ? "#ffbd66" : "#73d99b"}">${pct(track.confidence)}</strong>
          <span>综合置信度</span>
        </div>
      </div>
      <div class="metric-grid">${metricCards}</div>
      <div class="evidence-summary">${esc(track.evidence_summary)}</div>
      <div class="evidence-table-wrap">
        <table class="evidence-table">
          <thead><tr><th>帧</th><th>类型</th><th>候选</th><th>外观距离</th><th>运动残差</th><th>代价</th><th>冲突</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="7">暂无证据</td></tr>'}</tbody>
        </table>
      </div>
      ${termination}
    </div>
  `;
}

function renderLinks() {
  const links = state.data.cross_links || [];
  const filtered = links.filter((link) => {
    if (state.linkFilter === "review") {
      return link.needs_review && link.status === "pending_review";
    }
    if (state.linkFilter === "shot") {
      return link.source_shot_id === state.selectedShotId || link.target_shot_id === state.selectedShotId;
    }
    return true;
  });
  if (!filtered.length) {
    els.linkList.innerHTML = `<div class="empty-state compact"><p>当前筛选条件下没有跨镜关联。</p></div>`;
    return;
  }
  els.linkList.innerHTML = filtered.map((link) => renderLinkCard(link)).join("");
}

function renderLinkCard(link) {
  const low = Number(link.confidence) < Number(state.data.config.cross_review_threshold);
  const classes = [
    "link-card",
    link.needs_review ? "review" : "",
    link.manual ? "manual" : "",
    link.status === "rejected" || link.status === "superseded" ? link.status : "",
  ].filter(Boolean).join(" ");
  const reasons = (link.review_reasons || []).map((reason) =>
    `<span class="reason-tag">${esc(reasonLabels[reason] || reason)}</span>`
  ).join("");
  const alternatives = (link.candidate_associations || []).slice(0, 3).map((alternative) => `
    <span class="alt-chip">${esc(alternative.target_track_id)} · 相似 ${fixed(alternative.similarity, 3)} · Δt ${fixed(alternative.time_gap_seconds, 2)}s</span>
  `).join("");
  const targetTracks = (state.tracksByShot.get(link.target_shot_id) || [])
    .filter((track) => track.track_id !== link.target_track_id);
  const alternativeMap = new Map((link.candidate_associations || []).map((item) => [item.target_track_id, item]));
  const options = targetTracks.map((track) => {
    const alt = alternativeMap.get(track.track_id);
    const score = alt ? ` · 相似 ${fixed(alt.similarity, 3)}` : "";
    return `<option value="${esc(track.track_id)}">${esc(track.track_id)} · ${esc(subjectName(track.subject_id))}${score}</option>`;
  }).join("");
  const statusClass = link.status === "confirmed" ? "confirmed"
    : (link.status === "pending_review" ? "pending"
    : (link.status === "auto" ? "" : link.status));
  const disabled = link.status === "superseded" ? "disabled" : "";
  return `
    <article class="${classes}" data-link-id="${esc(link.link_id)}">
      <div class="link-top">
        <div>
          <div class="link-pair">${esc(link.source_track_id)}<span class="link-arrow">→</span>${esc(link.target_track_id)}</div>
          <div class="detail-sub">${esc(link.source_shot_id)} → ${esc(link.target_shot_id)} · ${esc(subjectName(link.source_subject_id))} / ${esc(subjectName(link.target_subject_id))}</div>
        </div>
        <div class="link-confidence ${low ? "low" : ""}">${pct(link.confidence)}</div>
      </div>
      <div class="link-meta">
        <span class="status-tag ${statusClass}">${esc(statusLabels[link.status] || link.status)}${link.manual ? " · 人工" : ""}</span>
        <span class="meta-chip">外观 ${fixed(link.similarity, 3)}</span>
        <span class="meta-chip">Δt ${fixed(link.time_gap_seconds, 3)}s</span>
        <span class="meta-chip">候选余量 ${fixed(link.appearance_competition_margin, 3)}</span>
      </div>
      <div class="reason-row">${reasons}</div>
      <div class="link-summary">${esc(link.evidence_summary)}</div>
      <div class="link-alternatives">${alternatives}</div>
      <div class="link-actions">
        <button class="button small" type="button" data-action="confirm" ${disabled}>确认</button>
        <button class="button small danger" type="button" data-action="reject" ${disabled}>拒绝</button>
        <select data-rebind-select ${targetTracks.length ? "" : "disabled"}>
          ${options || '<option value="">无可选目标轨迹</option>'}
        </select>
        <button class="button small" type="button" data-action="rebind" ${disabled || !targetTracks.length ? "disabled" : ""}>改绑</button>
      </div>
    </article>
  `;
}

function renderDecisions() {
  const decisions = state.data.decisions || [];
  const warnings = state.data.decision_warnings || [];
  els.decisionSummary.innerHTML = `
    <strong>${decisions.length}</strong> 次人工决策已持久化。
    重新计算时按时间顺序重放，人工结果优先于自动关联。
    ${warnings.length ? `<br><span style="color:#ffbd66">${warnings.map(esc).join("；")}</span>` : ""}
  `;
  if (!decisions.length) {
    els.decisionList.innerHTML = `<div class="empty-state compact"><p>尚无人工决策。可在“跨镜关联”中确认、拒绝或改绑待复核关联。</p></div>`;
    return;
  }
  els.decisionList.innerHTML = decisions.slice().reverse().map((decision) => {
    const actionClass = decision.action === "reject" ? "reject" : "";
    const target = decision.action === "rebind" && decision.new_target_track_id
      ? `${esc(decision.target_track_id || "-")} → ${esc(decision.new_target_track_id)}`
      : esc(decision.target_track_id || "-");
    return `
      <div class="decision-item">
        <div class="decision-item-top">
          <span>${esc(decision.decision_id)} · <span class="decision-action ${actionClass}">${esc(actionLabels[decision.action] || decision.action)}</span></span>
          <span>${esc((decision.timestamp || "").replace("T", " ").slice(0, 19))}</span>
        </div>
        <div class="decision-pair">${esc(decision.source_track_id)} → ${target}</div>
        <div class="decision-note">${esc(decision.note || "无备注")} · ${esc(decision.actor || "analyst")}</div>
      </div>
    `;
  }).join("");
}

function renderQuality() {
  const errors = state.data.errors || [];
  els.errorCount.textContent = errors.length;
  if (!errors.length) {
    els.errorList.innerHTML = `<div class="no-error">全部镜头通过结构、维度和边界一致性校验。</div>`;
  } else {
    els.errorList.innerHTML = errors.map((error) => `
      <div class="error-card">
        <div class="error-head"><span>${esc(error.code)}</span><span>${esc(error.shot_id || "GLOBAL")}</span></div>
        <div class="error-reason">${esc(error.reason || error.message || "")}</div>
      </div>
    `).join("");
  }
  const candidates = (state.data.candidates || []).filter(
    (candidate) => candidate.shot_id === state.selectedShotId
  );
  els.candidateTableCount.textContent = candidates.length;
  els.candidateTableBody.innerHTML = candidates.map((candidate) => {
    const mapped = state.candidateTrack.get(candidate.candidate_id);
    const sim = Number(candidate.initial_similarity || 0);
    const simClass = sim >= 0.75 ? "sim-good" : (sim >= 0.5 ? "sim-border" : "sim-low");
    return `
      <tr>
        <td>${candidate.frame_index}</td>
        <td>${esc(candidate.candidate_id)}</td>
        <td>${esc(candidate.initial_subject)}</td>
        <td class="${simClass}">${fixed(sim, 3)}</td>
        <td>${esc(mapped?.track?.track_id || "—")}</td>
      </tr>
    `;
  }).join("") || '<tr><td colspan="5">当前镜头无候选</td></tr>';
}

function renderIncremental() {
  const summary = state.data.run_summary;
  const affected = summary.affected_shots || [];
  const preserved = summary.preserved_shots || [];
  const pairs = summary.recomputed_cross_pairs || [];
  const changedSubjects = summary.changed_library_subjects || [];
  const changedBoundaries = summary.changed_boundary_shots || [];
  els.incrementalReport.innerHTML = `
    <div class="incremental-hero">
      <div class="incremental-mode">${summary.mode === "full" ? "FULL RUN" : "INCREMENTAL"}</div>
      <div class="incremental-copy">${esc(summary.change_summary)}</div>
      <div class="summary-grid">
        <div class="summary-cell"><span>重算镜头</span><strong>${summary.recomputed_shot_count}</strong></div>
        <div class="summary-cell"><span>沿用镜头</span><strong>${summary.preserved_shot_count}</strong></div>
        <div class="summary-cell"><span>沿用关联</span><strong>${summary.preserved_cross_links}</strong></div>
        <div class="summary-cell"><span>人工决策</span><strong>${summary.human_decision_count}</strong></div>
      </div>
    </div>
    <div class="scope-section">
      <h3>重算镜头</h3>
      <div class="chip-row">${affected.length
        ? affected.map((shot) => `<span class="scope-chip affected">${esc(shot)}</span>`).join("")
        : '<span class="scope-chip">无</span>'}</div>
    </div>
    <div class="scope-section">
      <h3>保持原结果</h3>
      <div class="chip-row">${preserved.length
        ? preserved.map((shot) => `<span class="scope-chip">${esc(shot)}</span>`).join("")
        : '<span class="scope-chip">无</span>'}</div>
    </div>
    <div class="scope-section">
      <h3>输入变化</h3>
      <div class="chip-row">
        ${changedBoundaries.map((shot) => `<span class="scope-chip affected">边界 ${esc(shot)}</span>`).join("")}
        ${changedSubjects.map((subject) => `<span class="scope-chip affected">特征 ${esc(subject)}</span>`).join("")}
        ${!changedBoundaries.length && !changedSubjects.length ? '<span class="scope-chip">无</span>' : ""}
      </div>
    </div>
    <div class="scope-section">
      <h3>重算跨镜范围</h3>
      <div class="pair-list">${pairs.length
        ? pairs.map((pair) => `<div class="pair-line"><span>${esc(pair.source_shot_id)} → ${esc(pair.target_shot_id)}</span><span>RECOMPUTED</span></div>`).join("")
        : '<div class="pair-line"><span>无</span><span>PRESERVED</span></div>'}</div>
    </div>
    <div class="run-deltas">
      <span class="meta-chip">轨迹 ${summary.old_track_count} → ${summary.new_track_count} (${summary.track_count_delta >= 0 ? "+" : ""}${summary.track_count_delta})</span>
      <span class="meta-chip">关联 ${summary.old_effective_link_count} → ${summary.new_effective_link_count} (${summary.link_count_delta >= 0 ? "+" : ""}${summary.link_count_delta})</span>
    </div>
  `;
}

function selectShot(shotId) {
  state.selectedShotId = shotId;
  state.frameIndex = 0;
  const tracks = state.tracksByShot.get(shotId) || [];
  state.selectedTrackId = tracks[0]?.track_id || null;
  stopPlayback();
  renderShots();
  renderTracks();
  renderScene();
  renderTrackEvidence();
  renderQuality();
  renderLinks();
}

function selectTrack(trackId) {
  const track = state.tracksById.get(trackId);
  if (!track) return;
  state.selectedTrackId = trackId;
  state.frameIndex = track.start_frame;
  stopPlayback();
  renderTracks();
  renderScene();
  renderTrackEvidence();
  renderLinks();
}

async function submitReview(link, action, rebindTarget) {
  let note = "";
  if (action === "confirm" || action === "reject" || action === "rebind") {
    const answer = window.prompt(
      `${actionLabels[action]}：填写复核备注（可留空）`,
      action === "rebind" ? `改绑至 ${rebindTarget}` : ""
    );
    if (answer === null) return;
    note = answer.trim();
  }
  if (action === "rebind" && !rebindTarget) {
    toast("请选择新的目标轨迹", true);
    return;
  }
  try {
    toast("正在写入复核决策…");
    await api("/api/review", {
      method: "POST",
      body: JSON.stringify({
        action,
        source_track_id: link.source_track_id,
        target_track_id: link.target_track_id,
        new_target_track_id: action === "rebind" ? rebindTarget : null,
        note,
        actor: "analyst",
      }),
    });
    await loadData();
    toast(`${actionLabels[action]}已记录，重新计算已应用人工优先规则`);
  } catch (error) {
    toast(error.message, true);
  }
}

function startPlayback() {
  const shot = selectedShot();
  if (!shot) return;
  stopPlayback();
  els.playButton.textContent = "❚❚";
  state.playTimer = setInterval(() => {
    const current = selectedShot();
    if (!current) return;
    state.frameIndex = (state.frameIndex + 1) % current.frames.length;
    renderScene();
  }, 150);
}

function stopPlayback() {
  if (state.playTimer) {
    clearInterval(state.playTimer);
    state.playTimer = null;
  }
  els.playButton.textContent = "▶";
}

function toast(message, isError = false) {
  els.toast.textContent = message;
  els.toast.className = `toast show${isError ? " error" : ""}`;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    els.toast.className = "toast";
  }, 3600);
}

els.shotList.addEventListener("click", (event) => {
  const item = event.target.closest("[data-shot-id]");
  if (item) selectShot(item.dataset.shotId);
});

els.trackList.addEventListener("click", (event) => {
  const item = event.target.closest("[data-track-id]");
  if (item) selectTrack(item.dataset.trackId);
});

els.linkList.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const card = button.closest("[data-link-id]");
  const link = state.data.cross_links.find((item) => item.link_id === card?.dataset.linkId);
  if (!link) return;
  const weapon = button.dataset.action;
  let rebindTarget = null;
  if (weapon === "rebind") {
    rebindTarget = card.querySelector("[data-rebind-select]")?.value || null;
  }
  submitReview(link, weapon, rebindTarget);
});

els.linkFilter.addEventListener("change", () => {
  state.linkFilter = els.linkFilter.value;
  renderLinks();
});

els.frameSlider.addEventListener("input", () => {
  stopPlayback();
  state.frameIndex = Number(els.frameSlider.value);
  renderScene();
});

els.playButton.addEventListener("click", () => {
  if (state.playTimer) stopPlayback();
  else startPlayback();
});

els.reloadButton.addEventListener("click", () => loadData(true));

els.recomputeButton.addEventListener("click", async () => {
  try {
    els.recomputeButton.disabled = true;
    const payload = await api("/api/recompute", {
      method: "POST",
      body: JSON.stringify({ full: false, clear_cache: false }),
    });
    await loadData();
    toast(`增量重算完成：重算 ${payload.run_summary.recomputed_shot_count} 个镜头`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    els.recomputeButton.disabled = false;
  }
});

els.tabBar.addEventListener("click", (event) => {
  const button = event.target.closest("[data-tab]");
  if (!button) return;
  state.activeTab = button.dataset.tab;
  document.querySelectorAll(".tab").forEach((tab) => tab.classList.toggle("active", tab === button));
  document.querySelectorAll(".tab-content").forEach((content) => {
    content.classList.toggle("active", content.id === `tab-${state.activeTab}`);
  });
  if (state.activeTab === "quality") renderQuality();
});

document.addEventListener("keydown", (event) => {
  if (event.target.matches("input, select, textarea")) return;
  const shot = selectedShot();
  if (!shot) return;
  if (event.key === "ArrowLeft") {
    stopPlayback();
    state.frameIndex = clamp(state.frameIndex - 1, 0, shot.frames.length - 1);
    renderScene();
  } else if (event.key === "ArrowRight") {
    stopPlayback();
    state.frameIndex = clamp(state.frameIndex + 1, 0, shot.frames.length - 1);
    renderScene();
  } else if (event.key === " ") {
    event.preventDefault();
    if (state.playTimer) stopPlayback();
    else startPlayback();
  }
});

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(renderScene, 100);
});

loadData().catch((error) => toast(error.message, true));


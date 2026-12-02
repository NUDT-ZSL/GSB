(() => {
  "use strict";

  const app = document.getElementById("app");
  const batchId = document.body.dataset.batchId;
  const colors = { roll: "#49c5e8", pitch: "#4ed59a", yaw: "#b49df5" };
  const labels = { roll: "横摇 Roll", pitch: "纵摇 Pitch", yaw: "艏向 Yaw" };
  const trendNames = { stable: "平稳", oscillating: "振荡", tilting: "倾斜加剧", insufficient: "数据不足" };
  let data = null;
  let currentFrame = 0;
  let currentTab = "overlay";
  let chartState = null;

  const esc = (value) => String(value ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  const fmt = (value, digits = 2) => {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return Number(value).toFixed(digits);
  };
  const pct = (value) => {
    if (value === null || value === undefined) return "—";
    return `${(Number(value) * 100).toFixed(1)}%`;
  };

  async function fetchJson(url) {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return response.json();
  }

  async function boot() {
    if (!batchId) return;
    try {
      data = await fetchJson(`/api/batches/${encodeURIComponent(batchId)}`);
      renderShell();
      bindControls();
      drawChart();
      await loadFrame(0);
    } catch (error) {
      app.innerHTML = `<section class="empty-state"><h2>批次加载失败</h2><p>${esc(error.message)}</p></section>`;
    }
  }

  function renderShell() {
    const overall = data.trend_analysis.overall || {};
    const peakPose = data.pose_statistics.max_abs_error_deg;
    const geom = data.geometry.control_point_validation || {};
    const alerts = data.alerts.alerts || [];
    const trendTone = overall.label || "insufficient";

    app.innerHTML = `
      <section class="hero">
        <div class="hero-main">
          <div class="kicker">${esc(data.buoy_id)} · ${esc(data.scenario)} · seed ${esc(data.seed)}</div>
          <h2 class="trend-pill ${esc(trendTone)}">${esc(overall.label_zh || trendName(overall.label))}</h2>
          <div class="subtitle">${esc(data.batch_id)} · 最近 ${esc((overall.evaluation_window || {}).frame_count || 0)} 帧滑动窗口综合判定</div>
        </div>
        <div class="metric">
          <div class="label">跟踪覆盖</div>
          <div class="value">${data.tracking.tracked_count}<span class="unit">/${data.tracking.frame_count}</span></div>
          <div class="hint">丢失 ${data.tracking.lost_count} 帧 · 保留不插姿态</div>
        </div>
        <div class="metric">
          <div class="label">阈值告警</div>
          <div class="value" id="alert-count">${alerts.length}</div>
          <div class="hint">真实倾斜 ${data.alerts.alert_count_by_attribution.true_tilt} · 反光 ${data.alerts.alert_count_by_attribution.glare_interference} · 特征 ${data.alerts.alert_count_by_attribution.feature_loss}</div>
        </div>
        <div class="metric">
          <div class="label">姿态最大偏差</div>
          <div class="value">${fmt(peakPose, 3)}<span class="unit">°</span></div>
          <div class="hint">判定容差 ${fmt(data.pose_statistics.tolerance_deg, 2)}°</div>
        </div>
        <div class="metric">
          <div class="label">控制点误差</div>
          <div class="value">${fmt(geom.control_point_max_error_px, 5)}<span class="unit">px</span></div>
          <div class="hint">容差 ${fmt(geom.tolerance_px, 2)} px · ${geom.pass ? "通过" : "未通过"}</div>
        </div>
      </section>

      <section class="grid-main">
        <div class="panel">
          <div class="panel-head">
            <div><h3>姿态时间轴</h3><span class="small">点击曲线或告警定位帧；虚线为生成器真值</span></div>
            <span class="small" id="trend-strip">趋势：${esc(overall.label_zh)}</span>
          </div>
          <div class="chart-wrap">
            <canvas id="pose-chart"></canvas>
            <div class="chart-tooltip" id="chart-tooltip"></div>
          </div>
          <div class="chart-legend">
            <span><i class="legend-swatch" style="background:${colors.roll}"></i>横摇估计</span>
            <span><i class="legend-swatch" style="background:${colors.pitch}"></i>纵摇估计</span>
            <span><i class="legend-swatch" style="background:${colors.yaw}"></i>艏向估计</span>
            <span><i class="legend-swatch" style="background:#708592"></i>真值（虚线）</span>
            <span><i class="legend-swatch" style="background:#f06b5e"></i>告警帧</span>
            <span><i class="legend-swatch" style="background:rgba(240,107,94,.18)"></i>跟踪丢失</span>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><h3>超差告警</h3><span class="small">${alerts.length} 条</span></div>
          <div class="alert-list" id="alert-list">${renderAlertList(alerts)}</div>
        </div>
      </section>

      <section class="panel viewer">
        <div class="panel-head">
          <div><h3>逐帧校正与反光叠加</h3><span class="small">红色区域为反光掩码，绿色圈为独立跟踪特征</span></div>
          <div class="frame-controls">
            <button id="prev-frame" title="上一帧">‹</button>
            <input type="range" id="frame-range" min="0" max="${Math.max(0, data.frame_count - 1)}" value="0">
            <button id="next-frame" title="下一帧">›</button>
            <span id="frame-index-label">00 / ${data.frame_count - 1}</span>
          </div>
        </div>
        <div class="tabs" id="frame-tabs">
          <button class="tab-button" data-tab="raw">原始帧</button>
          <button class="tab-button" data-tab="corrected">畸变校正</button>
          <button class="tab-button active" data-tab="overlay">校正 + 反光掩码</button>
          <button class="tab-button" data-tab="residual">畸变残差</button>
        </div>
        <div class="image-stage"><img id="frame-image" alt="当前帧校正图"></div>
        <div class="viewer-meta" id="frame-meta"></div>
      </section>

      <section class="details-grid">
        <div class="panel"><div class="panel-head"><h3>几何与跟踪</h3></div><div class="panel-body" id="geometry-details"></div></div>
        <div class="panel"><div class="panel-head"><h3>姿态误差与缠绕</h3></div><div class="panel-body" id="pose-details"></div></div>
        <div class="panel"><div class="panel-head"><h3>本轮与上轮趋势对照</h3></div><div class="panel-body" id="compare-details"></div></div>
      </section>
    `;
    renderDetails();
  }

  function renderAlertList(alerts) {
    if (!alerts.length) return `<div class="no-alert">本批次未出现已跟踪帧的阈值超差。跟踪丢失帧仍保留在时间轴上，但不计入告警。</div>`;
    return alerts.map((alert) => {
      const attribution = alert.attribution || {};
      const evidence = attribution.evidence || {};
      const neighbor = evidence.neighbor_pose_trend || {};
      return `
        <article class="alert-card" data-frame="${alert.frame}" tabindex="0">
          <div class="alert-top">
            <span class="badge ${esc(attribution.label)}">${esc(attribution.label_zh)}</span>
            <span class="frame-tag">帧 ${alert.frame} · ${fmt(alert.time_s, 2)} s</span>
          </div>
          <h4>${channelName(alert.channel)} ${fmt(Math.abs(alert.value_deg), 2)}°</h4>
          <div class="alert-meta">超限 ${fmt(alert.exceedance_deg, 2)}° · 置信度 ${pct(evidence.tracking_confidence)} · 反光覆盖 ${pct(evidence.body_roi_glare_fraction)}</div>
          <div class="alert-rule">${esc(attribution.rule_id)}：${esc(attribution.rule_description)}<br>邻域超差 ${neighbor.exceeding_neighbor_count ?? 0} 帧 / 走势斜率 ${fmt(neighbor.neighbor_slope_deg_per_frame, 3)}°/帧</div>
        </article>
      `;
    }).join("");
  }

  function channelName(channel) {
    return { roll: "横摇", pitch: "纵摇", yaw: "艏向" }[channel] || channel;
  }
  function trendName(label) { return trendNames[label] || label || "—"; }

  function renderDetails() {
    const geom = data.geometry;
    const ctrl = geom.control_point_validation || {};
    const tracking = data.tracking;
    const poseStats = data.pose_statistics.statistics || {};
    const wrap = data.wrap_handling || {};
    const persistence = data.persistence || {};

    document.getElementById("geometry-details").innerHTML = `
      <div class="kv">
        <span>控制点最大误差</span><span>${fmt(ctrl.control_point_max_error_px, 6)} px</span>
        <span>校正容差</span><span>${fmt(ctrl.tolerance_px, 2)} px</span>
        <span>逐像素可复现</span><span class="${geom.pixel_reproducible ? "tracked" : "lost"}">${geom.pixel_reproducible ? "是" : "否"}</span>
        <span>特征跟踪最大误差</span><span>${fmt(tracking.max_feature_error_px, 3)} px</span>
        <span>跟踪丢失原因</span><span class="code">${esc(JSON.stringify(tracking.lost_reason_counts || {}))}</span>
        <span>历史帧顶替</span><span class="tracked">未使用</span>
      </div>
      <p class="notice">校正图为固定反向映射 + 双线性重采样；残差图逐像素记录正/逆映射往返误差。</p>
    `;

    const statRows = ["roll", "pitch", "yaw"].map((channel) => {
      const item = poseStats[channel] || {};
      return `<span>${labels[channel]} MAE / Max</span><span>${fmt(item.mae_deg, 3)}° / ${fmt(item.max_abs_deg, 3)}°</span>`;
    }).join("");
    document.getElementById("pose-details").innerHTML = `
      <div class="kv">
        ${statRows}
        <span>艏向缠绕事件</span><span>${wrap.event_count ?? 0} 次</span>
        <span>误差规则</span><span class="code">wrap(est-truth)</span>
        <span>求解成功帧</span><span>${data.pose_statistics.solved_count}</span>
      </div>
      <p class="notice">艏向误差全部按最短角计算；趋势序列先连续展开再插值，避免 ±180° 接缝产生 360° 假跳变。</p>
    `;

    const changed = persistence.trend_changed_frames || [];
    document.getElementById("compare-details").innerHTML = `
      <div class="kv">
        <span>上轮批次</span><span>${esc(persistence.previous_batch_id || "无")}</span>
        <span>整段趋势</span><span>${esc(trendName(persistence.overall_previous))} → ${esc(trendName(persistence.overall_current))}</span>
        <span>趋势变化帧</span><span>${changed.length}</span>
      </div>
      ${changed.length ? `<div class="compare-list">${changed.map((item) => `
        <div class="compare-item">
          <button data-frame="${item.frame}">定位帧 ${item.frame}：${esc(trendName(item.previous_label))} → ${esc(trendName(item.current_label))}</button>
          <p>${esc(item.explanation)}</p>
        </div>`).join("")}</div>` : `<p class="notice">${esc(persistence.summary || "无趋势判定变化。")}</p>`}
    `;
  }

  function bindControls() {
    document.querySelectorAll(".alert-card").forEach((card) => {
      const go = () => loadFrame(Number(card.dataset.frame), true);
      card.addEventListener("click", go);
      card.addEventListener("keydown", (event) => { if (event.key === "Enter") go(); });
    });
    document.querySelectorAll(".compare-item button").forEach((button) => {
      button.addEventListener("click", () => loadFrame(Number(button.dataset.frame), true));
    });
    document.getElementById("prev-frame").addEventListener("click", () => loadFrame(currentFrame - 1, true));
    document.getElementById("next-frame").addEventListener("click", () => loadFrame(currentFrame + 1, true));
    document.getElementById("frame-range").addEventListener("input", (event) => loadFrame(Number(event.target.value)));
    document.querySelectorAll(".tab-button").forEach((button) => {
      button.addEventListener("click", () => {
        currentTab = button.dataset.tab;
        document.querySelectorAll(".tab-button").forEach((item) => item.classList.toggle("active", item === button));
        applyFrameImage();
      });
    });
    document.getElementById("batch-select").addEventListener("change", (event) => {
      window.location.href = `/batch/${encodeURIComponent(event.target.value)}`;
    });
    window.addEventListener("resize", drawChart);
    document.addEventListener("keydown", (event) => {
      if (event.target.matches("input,select,button,textarea")) return;
      if (event.key === "ArrowLeft") loadFrame(currentFrame - 1, true);
      if (event.key === "ArrowRight") loadFrame(currentFrame + 1, true);
    });
    const canvas = document.getElementById("pose-chart");
    canvas.addEventListener("click", (event) => {
      const frame = frameFromChartEvent(event);
      if (frame !== null) loadFrame(frame, true);
    });
    canvas.addEventListener("mousemove", showChartTooltip);
    canvas.addEventListener("mouseleave", () => {
      document.getElementById("chart-tooltip").style.display = "none";
    });
  }

  function chartDimensions() {
    const canvas = document.getElementById("pose-chart");
    const width = Math.max(320, canvas.parentElement.clientWidth - 24);
    const height = width < 600 ? 390 : 480;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    canvas.style.height = `${height}px`;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    return { canvas, ctx, width, height };
  }

  function drawChart() {
    if (!data) return;
    const { ctx, width, height } = chartDimensions();
    ctx.clearRect(0, 0, width, height);
    const left = 58, right = 18, top = 12, gap = 22;
    const plotW = width - left - right;
    const panels = ["roll", "pitch", "yaw"];
    const panelH = (height - top - gap * (panels.length - 1)) / panels.length;
    const n = data.pose_series.length;
    const xFor = (frame) => left + (n <= 1 ? 0 : (frame / (n - 1)) * plotW);
    chartState = { left, right, top, gap, panelH, plotW, n, xFor, panels };
    const alertFrames = new Set((data.alerts.alerts || []).map((a) => a.frame));

    panels.forEach((channel, panelIndex) => {
      const y0 = top + panelIndex * (panelH + gap);
      const values = data.pose_series.flatMap((item) => [
        item[`${channel}_deg`],
        item.truth_pose ? item.truth_pose[`${channel}_deg`] : null,
      ]).filter((v) => v !== null && v !== undefined);
      let minVal = Math.min(...values, 0);
      let maxVal = Math.max(...values, 0);
      if (maxVal - minVal < 1) { minVal -= .5; maxVal += .5; }
      minVal -= 2; maxVal += 2;
      const yFor = (value) => y0 + panelH - ((value - minVal) / (maxVal - minVal)) * panelH;

      ctx.fillStyle = "rgba(8,20,29,.58)";
      ctx.fillRect(left, y0, plotW, panelH);

      data.pose_series.forEach((item) => {
        if (item.tracking_status !== "tracked") {
          const x = xFor(item.frame);
          ctx.fillStyle = "rgba(240,107,94,.18)";
          ctx.fillRect(x - 2.5, y0, 5, panelH);
        }
      });
      alertFrames.forEach((frame) => {
        const x = xFor(frame);
        ctx.strokeStyle = "rgba(240,107,94,.8)";
        ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(x, y0 + panelH); ctx.stroke();
        ctx.fillStyle = "#f06b5e";
        ctx.beginPath(); ctx.arc(x, y0 + 1, 2.7, 0, Math.PI * 2); ctx.fill();
      });

      ctx.strokeStyle = "rgba(139,167,184,.18)";
      ctx.lineWidth = 1;
      for (let g = 0; g <= 4; g += 1) {
        const y = y0 + (g / 4) * panelH;
        ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + plotW, y); ctx.stroke();
      }
      const zeroY = yFor(0);
      ctx.strokeStyle = "rgba(139,167,184,.35)";
      ctx.beginPath(); ctx.moveTo(left, zeroY); ctx.lineTo(left + plotW, zeroY); ctx.stroke();

      ctx.strokeStyle = "rgba(139,167,184,.45)";
      ctx.lineWidth = 1.2;
      ctx.setLineDash([4, 4]);
      drawSeries(ctx, data.pose_series, channel, "truth", xFor, yFor, y0, panelH);
      ctx.setLineDash([]);

      ctx.strokeStyle = colors[channel];
      ctx.lineWidth = 2.1;
      drawSeries(ctx, data.pose_series, channel, "estimate", xFor, yFor, y0, panelH);

      const selectedX = xFor(currentFrame);
      ctx.strokeStyle = "rgba(228,242,248,.65)";
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(selectedX, y0); ctx.lineTo(selectedX, y0 + panelH); ctx.stroke();

      ctx.fillStyle = "#dceaf1";
      ctx.font = "600 11px Segoe UI, sans-serif";
      ctx.fillText(labels[channel], 8, y0 + 14);
      ctx.fillStyle = "#8ba7b8";
      ctx.font = "10px Segoe UI, sans-serif";
      ctx.fillText(`${fmt(maxVal, 1)}°`, 8, y0 + 31);
      ctx.fillText(`${fmt(minVal, 1)}°`, 8, y0 + panelH - 4);
    });

    ctx.fillStyle = "#8ba7b8";
    ctx.font = "10px Segoe UI, sans-serif";
    const tickCount = Math.min(6, Math.max(2, Math.floor(plotW / 110)));
    for (let i = 0; i <= tickCount; i += 1) {
      const frame = Math.round((i / tickCount) * (n - 1));
      const x = xFor(frame);
      ctx.fillText(String(frame), x - 4, height - 2);
    }
  }

  function drawSeries(ctx, series, channel, kind, xFor, yFor, y0, h) {
    let drawing = false;
    series.forEach((item) => {
      const value = kind === "truth"
        ? (item.truth_pose ? item.truth_pose[`${channel}_deg`] : null)
        : item[`${channel}_deg`];
      if (value === null || value === undefined) { drawing = false; return; }
      const x = xFor(item.frame);
      const y = Math.max(y0 + 1, Math.min(y0 + h - 1, yFor(value)));
      if (!drawing) { ctx.beginPath(); ctx.moveTo(x, y); drawing = true; }
      else ctx.lineTo(x, y);
    });
    if (drawing) ctx.stroke();
  }

  function frameFromChartEvent(event) {
    if (!chartState) return null;
    const canvas = document.getElementById("pose-chart");
    const rect = canvas.getBoundingClientRect();
    const x = event.clientX - rect.left;
    if (x < chartState.left || x > chartState.left + chartState.plotW) return null;
    const ratio = (x - chartState.left) / chartState.plotW;
    return Math.max(0, Math.min(chartState.n - 1, Math.round(ratio * (chartState.n - 1))));
  }

  function showChartTooltip(event) {
    if (!chartState || !data) return;
    const frame = frameFromChartEvent(event);
    const tooltip = document.getElementById("chart-tooltip");
    if (frame === null) { tooltip.style.display = "none"; return; }
    const item = data.pose_series[frame];
    const pose = item.tracking_status === "tracked"
      ? `R ${fmt(item.roll_deg, 2)}° · P ${fmt(item.pitch_deg, 2)}° · Y ${fmt(item.yaw_deg, 2)}°`
      : `跟踪丢失 ${item.tracking_reason_code || ""}`;
    tooltip.innerHTML = `<strong>帧 ${frame}</strong> · ${esc(trendName(item.trend_label))}<br>${esc(pose)}`;
    tooltip.style.display = "block";
    const wrap = tooltip.parentElement.getBoundingClientRect();
    tooltip.style.left = `${Math.min(event.clientX - wrap.left + 12, wrap.width - 190)}px`;
    tooltip.style.top = `${event.clientY - wrap.top + 12}px`;
  }

  async function loadFrame(index, scroll) {
    if (!data) return;
    const clamped = Math.max(0, Math.min(data.frame_count - 1, Number(index)));
    currentFrame = clamped;
    document.getElementById("frame-range").value = String(clamped);
    document.getElementById("frame-index-label").textContent = `${String(clamped).padStart(2, "0")} / ${data.frame_count - 1}`;
    try {
      const frame = await fetchJson(`/api/batches/${encodeURIComponent(batchId)}/frames/${clamped}`);
      applyFrame(frame);
      drawChart();
      if (scroll) document.querySelector(".viewer").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      document.getElementById("frame-meta").innerHTML = `<div class="meta-cell"><div class="label">加载失败</div><div class="value lost">${esc(error.message)}</div></div>`;
    }
  }

  function applyFrame(frame) {
    const pose = frame.pose || {};
    const truth = frame.truth_pose || {};
    const tracking = frame.tracking || {};
    const trend = frame.trend || {};
    const meta = document.getElementById("frame-meta");
    meta.innerHTML = `
      <div class="meta-cell"><div class="label">帧 / 时间</div><div class="value">${frame.frame} · ${fmt(frame.time_s, 2)}s</div></div>
      <div class="meta-cell"><div class="label">跟踪状态</div><div class="value ${frame.tracking_status}">${frame.tracking_status === "tracked" ? "已跟踪" : "丢失"}</div></div>
      <div class="meta-cell"><div class="label">置信度 / 匹配点</div><div class="value">${pct(tracking.confidence)} · ${tracking.matched_count ?? "—"}/5</div></div>
      <div class="meta-cell"><div class="label">浮标区反光覆盖</div><div class="value">${pct(((tracking.mask_evidence || {}).body_roi_glare_fraction))}</div></div>
      <div class="meta-cell"><div class="label">姿态估计</div><div class="value">${pose.roll_deg != null ? `R ${fmt(pose.roll_deg)}° P ${fmt(pose.pitch_deg)}° Y ${fmt(pose.yaw_deg)}°` : tracking.reason_code || "无姿态"}</div></div>
      <div class="meta-cell"><div class="label">趋势标签</div><div class="value">${esc(trend.label_zh || trendName(trend.label))}${trend.interpolated ? " · 插值" : ""}</div></div>
    `;
    currentFrameData = frame;
    applyFrameImage();
  }

  let currentFrameData = null;
  function applyFrameImage() {
    if (!currentFrameData) return;
    const geometry = currentFrameData.geometry || {};
    const urls = {
      raw: geometry.raw_url,
      corrected: geometry.corrected_url,
      overlay: geometry.overlay_url,
      residual: geometry.residual_url,
    };
    const image = document.getElementById("frame-image");
    image.src = urls[currentTab] || geometry.overlay_url;
    image.alt = `${currentTab} frame ${currentFrameData.frame}`;
  }

  boot();
})();

/* 光谱反事实工作台前端（原生 JS，无外部依赖）。 */
(function () {
  "use strict";

  const REVIEW_KEY = "spectral_workbench_reviewed_v1";
  const state = {
    meta: null,
    list: [],
    selectedId: null,
    detail: null,
    reviewed: new Set(JSON.parse(localStorage.getItem(REVIEW_KEY) || "[]")),
    chartData: null,
    anomalyCode: "all",
  };

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function fmt(value, digits) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    return Number(value).toFixed(digits == null ? 3 : digits);
  }
  function pct(value, digits) {
    if (value == null) return "—";
    return (Number(value) * 100).toFixed(digits == null ? 1 : digits) + "%";
  }
  function classZh(code) {
    const cls = state.meta && state.meta.classes.find((c) => c.code === code);
    return cls ? cls.name_zh : code;
  }
  function classBadge(code, extraClass) {
    return `<span class="badge cls-${escapeHtml(code)} ${extraClass || ""}">${escapeHtml(classZh(code))} <span class="mono" style="opacity:.7;font-weight:600">${escapeHtml(code)}</span></span>`;
  }
  function changeSummary(changes) {
    return changes
      .map((c) => `${escapeHtml(c.feature_label_zh || c.feature)} ${fmt(c.old_value, c.unit && c.unit.includes("cm") ? 1 : 3)}→${fmt(c.new_value, c.unit && c.unit.includes("cm") ? 1 : 3)}`)
      .join("；");
  }

  async function fetchJson(url) {
    const resp = await fetch(url, { headers: { Accept: "application/json" } });
    if (!resp.ok) throw new Error(`${url} -> ${resp.status}`);
    return resp.json();
  }

  /* ---------------- tabs ---------------- */
  $$(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      $$(".tab").forEach((t) => t.classList.remove("active"));
      $$(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      $(`#panel-${tab.dataset.tab}`).classList.add("active");
      if (tab.dataset.tab === "model") loadModel();
      if (tab.dataset.tab === "anomalies") loadAnomalies();
      if (tab.dataset.tab === "diff") loadDiff();
      if (tab.dataset.tab === "review" && state.chartData) drawChart();
    });
  });

  /* ---------------- init / meta ---------------- */
  async function init() {
    try {
      state.meta = await fetchJson("/api/meta");
    } catch (err) {
      $("#detailPane").innerHTML = `<div class="empty-detail"><p>无法加载工作台数据，请先运行 <code>python -m spectra_lab.pipeline</code>。<br>${escapeHtml(err.message)}</p></div>`;
      return;
    }
    $("#seedBadge").textContent = `固定种子 seed=${state.meta.master_seed}`;
    $("#footerPath").textContent = "数据目录 data/ · 产物目录 outputs/";

    const counts = (state.meta.run_summary && state.meta.run_summary.counts) || {};
    $("#statValid").textContent = counts.valid_samples ?? "—";
    $("#statAnomaly").textContent = counts.anomaly_records ?? "—";
    $("#statTest").textContent = counts.test_samples ?? "—";
    $("#statAttr").textContent = counts.attribution_records ?? "—";
    $("#statFeasible").textContent = counts.feasible_attributions ?? "—";
    $("#statInfeasible").textContent = counts.infeasible_attributions ?? "—";
    $("#statAcc").textContent = counts.test_accuracy != null ? pct(counts.test_accuracy, 1) : "—";
    $("#anomalyTabCount").textContent = counts.anomaly_records ?? 0;

    populateClassFilters();
    renderStoryBanner();
    bindFilters();
    await loadList();
    loadAnomalies();
  }

  function populateClassFilters() {
    const targetSel = $("#filterTarget");
    const origSel = $("#filterOriginal");
    const anomalySel = $("#anomalyCodeFilter");
    state.meta.classes.forEach((c) => {
      targetSel.insertAdjacentHTML("beforeend", `<option value="${c.code}">${c.name_zh}（${c.code}）</option>`);
      origSel.insertAdjacentHTML("beforeend", `<option value="${c.code}">${c.name_zh}（${c.code}）</option>`);
    });
    const codeCounts = (state.meta.run_summary && state.meta.run_summary.rejection_code_counts) || {};
    anomalySel.insertAdjacentHTML("afterbegin", `<option value="all">全部业务码（${Object.values(codeCounts).reduce((a, b) => a + b, 0)}）</option>`);
    Object.entries(codeCounts).forEach(([code, n]) => {
      anomalySel.insertAdjacentHTML("beforeend", `<option value="${code}">${code}（${n}）</option>`);
    });
    anomalySel.value = "all";
    anomalySel.addEventListener("change", () => { state.anomalyCode = anomalySel.value; renderAnomalies(); });
  }

  function renderStoryBanner() {
    const cases = (state.meta.run_summary && state.meta.run_summary.phosphate_as_silicate_cases) || [];
    if (!cases.length) return;
    const banner = $("#storyBanner");
    banner.hidden = false;
    const items = cases
      .map((c) => {
        const changeText = (c.changes || []).map((ch) => `${ch.feature_label_zh || ch.feature} ${fmt(ch.old_value, 1)}→${fmt(ch.new_value, 1)}`).join("；");
        const btn = c.attribution_id
          ? `<button class="btn ghost" style="padding:3px 10px;font-size:12px" data-goto="${c.attribution_id}">查看建议 ${c.attribution_id}</button>`
          : "";
        return `<div class="story-case">
          <strong>主线案例 ${escapeHtml(c.sample_id)}</strong>（${escapeHtml(c.sample_group)}）：真实标注 <strong>${escapeHtml(c.true_label_zh)}</strong>，
          模型判为 <strong>${escapeHtml(c.predicted_class_zh)}</strong>（硅酸盐概率 ${pct(c.predicted_probability_silicate, 1)}）；
          最小反事实翻转至 <strong>${escapeHtml(c.target_class_zh || c.target_class || "—")}</strong>，
          改动：<span class="mono">${escapeHtml(changeText)}</span>，
          置信度增量 ${pct(c.confidence_gain, 1)}，可行性：${c.feasible ? '<span class="check-pass">可行</span>' : '<span class="check-fail">不可行</span>'} ${btn}
        </div>`;
      })
      .join("");
    banner.innerHTML = `<div>🔬 <strong>导师追问的样本已定位</strong>：固定种子留出集中存在磷酸盐被误判为硅酸盐的样本，工作台给出最小改动与可执行性判定。</div>${items}`;
    banner.querySelectorAll("[data-goto]").forEach((btn) =>
      btn.addEventListener("click", () => selectAttribution(btn.dataset.goto, true)));
  }

  /* ---------------- filters + list ---------------- */
  function bindFilters() {
    ["#filterTarget", "#filterOriginal", "#filterFeasible"].forEach((sel) =>
      $(sel).addEventListener("change", loadList));
    $("#filterUnreviewed").addEventListener("change", renderList);
    let timer = null;
    $("#filterQuery").addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(loadList, 220);
    });
  }

  async function loadList() {
    const params = new URLSearchParams();
    const target = $("#filterTarget").value;
    const original = $("#filterOriginal").value;
    const feasible = $("#filterFeasible").value;
    const q = $("#filterQuery").value.trim();
    if (target !== "all") params.set("target", target);
    if (original !== "all") params.set("original", original);
    if (feasible !== "all") params.set("feasible", feasible);
    if (q) params.set("q", q);
    const data = await fetchJson("/api/attributions?" + params.toString());
    state.list = data.attributions;
    renderList();
  }

  function filteredList() {
    const onlyUnreviewed = $("#filterUnreviewed").checked;
    if (!onlyUnreviewed) return state.list;
    return state.list.filter((a) => !state.reviewed.has(a.attribution_id));
  }

  function renderList() {
    const rows = filteredList();
    $("#filterCount").textContent = `显示 ${rows.length} / ${state.list.length} 条建议`;
    const pane = $("#attrList");
    if (!rows.length) {
      pane.innerHTML = `<div class="empty-detail" style="height:200px"><p>没有符合筛选条件的建议。</p></div>`;
      return;
    }
    pane.innerHTML = rows
      .map((a) => {
        const score = a.feasibility_score == null ? "—" : Number(a.feasibility_score).toFixed(3);
        const bar = a.feasibility_score == null ? 0 : Math.round(Number(a.feasibility_score) * 100);
        const reviewedCls = state.reviewed.has(a.attribution_id) ? " reviewed" : "";
        const selectedCls = state.selectedId === a.attribution_id ? " selected" : "";
        const truthMis = a.true_label !== a.original_class;
        return `
        <button class="attr-row${selectedCls}${reviewedCls}" data-id="${a.attribution_id}">
          <div class="attr-top">
            <span class="attr-id">${a.attribution_id}</span>
            <span class="attr-sample">${escapeHtml(a.sample_id)}</span>
            <span class="attr-score" style="color:${a.feasible ? "var(--brand-dark)" : "var(--bad)"}">${score}</span>
          </div>
          <div class="attr-flow">
            ${classBadge(a.original_class)}
            <span class="badge arrow">→</span>
            ${classBadge(a.target_class)}
            <span class="badge ${a.feasible ? "feasible" : "infeasible"}">${a.feasible ? "✓ 可行" : "✗ 不可行"}</span>
            ${truthMis ? `<span class="badge truth">真实：${escapeHtml(classZh(a.true_label))}</span>` : ""}
          </div>
          <div class="attr-changes">${escapeHtml(changeSummary(a.changes))}</div>
          <div class="mini-bar"><i style="width:${bar}%"></i></div>
          <div class="attr-meta">
            <span>改动特征 ${a.changed_feature_count} 个</span>
            <span>加权距离 D=${fmt(a.weighted_distance, 2)}</span>
            <span>置信增量 +${pct(a.confidence_gain, 1)}</span>
            ${a.violation_count ? `<span style="color:var(--bad);font-weight:700">${a.violation_count} 项越界</span>` : ""}
            ${a.duplicate_count > 1 ? `<span>同配方样本 ×${a.duplicate_count}</span>` : ""}
          </div>
        </button>`;
      })
      .join("");
    pane.querySelectorAll(".attr-row").forEach((row) =>
      row.addEventListener("click", () => selectAttribution(row.dataset.id)));
  }

  async function selectAttribution(id, resetFilters) {
    if (resetFilters) {
      $("#filterTarget").value = "all";
      $("#filterOriginal").value = "all";
      $("#filterFeasible").value = "all";
      $("#filterQuery").value = "";
      await loadList();
    }
    state.selectedId = id;
    $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === "review"));
    $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "panel-review"));
    renderList();
    $("#detailPane").innerHTML = `<div class="empty-detail"><p>正在加载 ${escapeHtml(id)} 详情…</p></div>`;
    try {
      state.detail = await fetchJson(`/api/attributions/${encodeURIComponent(id)}`);
      renderDetail(state.detail);
      loadChart(state.detail.sample_id, id);
    } catch (err) {
      $("#detailPane").innerHTML = `<div class="empty-detail"><p>详情加载失败：${escapeHtml(err.message)}</p></div>`;
    }
  }

  /* ---------------- detail ---------------- */
  function renderDetail(a) {
    const score = a.feasibility_score;
    const comps = a.score_components;
    const reviewed = state.reviewed.has(a.attribution_id);
    const truthMis = a.true_label !== a.original_class;

    const changeRows = (a.feature_checks || []).map((fc) => {
      const fails = (fc.checks || []).filter((c) => !c.passed);
      const verdict = fc.passed
        ? `<span class="check-pass">✓ 通过</span>`
        : `<span class="check-fail">✗ ${fails.map((f) => escapeHtml(f.check_code)).join("<br>")}</span>`;
      const dirCls = fc.direction === "increase" ? "dir-up" : fc.direction === "decrease" ? "dir-down" : "";
      const dirText = fc.direction === "increase" ? "↑ 增大" : fc.direction === "decrease" ? "↓ 减小" : "不变";
      return `<tr>
        <td><strong>${escapeHtml(fc.feature_label_zh)}</strong><br><span class="mono muted" style="font-size:11px">${escapeHtml(fc.feature)}</span></td>
        <td class="num mono">${fmt(fc.old_value, 3)}<br><span class="muted">${escapeHtml(fc.unit || "")}</span></td>
        <td class="num mono"><strong>${fmt(fc.new_value, 3)}</strong><br><span class="muted">${escapeHtml(fc.unit || "")}</span></td>
        <td class="${dirCls}">${dirText}</td>
        <td class="num mono ${dirCls}">${fc.delta > 0 ? "+" : ""}${fmt(fc.delta, 3)}</td>
        <td>${verdict}</td>
      </tr>`;
    }).join("");

    const physicalRows = (a.physical_checks || []).map((c) => `
      <tr>
        <td><strong>${escapeHtml(c.constraint_name_zh)}</strong><br><span class="mono muted" style="font-size:11px">${escapeHtml(c.check_code)} · ${escapeHtml(c.feature)}</span></td>
        <td>${escapeHtml(c.rule || "")}</td>
        <td class="mono">${escapeHtml(JSON.stringify(c.observed))}</td>
        <td class="mono">${escapeHtml(JSON.stringify(c.threshold))}</td>
        <td>${c.passed ? '<span class="check-pass">✓ 通过</span>' : '<span class="check-fail">✗ 违反</span>'}</td>
      </tr>`).join("");

    const reasonsHtml = a.feasible
      ? `<div class="pass-note">✅ 全部改动均通过仪器量程与样品物性约束检查，该反事实可在仪器/实验条件下执行。</div>`
      : `<div class="reason-box"><h4>⛔ 不可行反事实 · ${a.rejection_reasons.length} 项拒绝原因（含约束名称与阈值）</h4>
          ${a.rejection_reasons.map((r) => `
            <div class="reason-item">
              <div><span class="rcode">${escapeHtml(r.code)}</span> · ${escapeHtml(r.constraint_name_zh)} · 字段 <span class="mono">${escapeHtml(r.feature)}</span></div>
              <div>${escapeHtml(r.message_zh)}</div>
              <div class="rthr">观测值：<span class="mono">${escapeHtml(JSON.stringify(r.observed))}</span> ｜ 阈值：<span class="mono">${escapeHtml(JSON.stringify(r.threshold))}</span></div>
            </div>`).join("")}
        </div>`;

    const dupButtons = (a.duplicate_samples && a.duplicate_samples.length > 1)
      ? `<div class="dup-line">相同改动集合还出现在 ${a.duplicate_samples.length} 个样本（去重保留本评分最高代表）：
          ${a.duplicate_samples.filter((id) => id !== a.sample_id).map((id) =>
            `<button data-curve-sample="${escapeHtml(id)}">曲线：${escapeHtml(id)}</button>`).join("")}
        </div>`
      : "";

    $("#detailPane").innerHTML = `
      <div class="detail-head">
        <h2>${a.attribution_id} · <span class="mono" style="font-size:15px">${escapeHtml(a.sample_id)}</span></h2>
        ${classBadge(a.original_class)} <span class="badge arrow">模型原判 →</span> ${classBadge(a.target_class)}
        <span class="badge ${a.feasible ? "feasible" : "infeasible"}">${a.feasible ? "✓ 可执行" : "✗ 不可执行"}</span>
        ${truthMis ? `<span class="badge truth">该样本真实标注为 ${escapeHtml(a.true_label_zh)}（误判案例）</span>` : ""}
        <button class="btn ghost review-btn" id="reviewToggle">${reviewed ? "↩ 取消已审阅" : "✓ 标记已审阅"}</button>
      </div>

      <div class="detail-grid">
        <div class="metric-box">
          <div class="k">可行性评分（0–1，越高越可落地）</div>
          <div class="score-ring-row">
            <span class="score-num" style="color:${a.feasible ? "var(--brand-dark)" : "var(--bad)"}">${score == null ? "N/A" : Number(score).toFixed(3)}</span>
            <div style="flex:1">
              ${comps ? `
              <div class="comp-bar"><div class="comp-label"><span>改动幅度分量（随距离递减）</span><span>${Number(comps.distance_component).toFixed(3)}</span></div>
                <div class="comp-track"><i class="dist" style="width:${(comps.distance_component * 100).toFixed(1)}%"></i></div></div>
              <div class="comp-bar"><div class="comp-label"><span>置信度增量分量（随增益递增）</span><span>${Number(comps.confidence_component).toFixed(3)}</span></div>
                <div class="comp-track"><i class="conf" style="width:${(comps.confidence_component * 100).toFixed(1)}%"></i></div></div>`
              : `<span class="muted">未通过约束检查，不计算评分</span>`}
            </div>
          </div>
        </div>
        <div class="metric-box"><div class="k">加权欧氏距离 D（改动幅度）</div><div class="v">${fmt(a.weighted_distance, 3)}</div>
          <div class="muted" style="font-size:12px">尺度化后按特征权重加权；搜索目标同口径最小化</div></div>
        <div class="metric-box"><div class="k">目标类别置信度（前 → 后）</div><div class="v" style="font-size:17px">${pct(a.confidence_before, 1)} → ${pct(a.confidence_after, 1)}</div>
          <div class="muted" style="font-size:12px">置信度增量 <strong style="color:var(--ok)">+${pct(a.confidence_gain, 1)}</strong> ｜ 翻转校验：${escapeHtml(a.target_class_zh)}</div></div>
      </div>

      <div class="section-title">改动前后特征值对照与逐项仪器判定</div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>特征</th><th class="num">原始值</th><th class="num">反事实新值</th><th>方向</th><th class="num">变化量</th><th>逐项判定</th></tr></thead>
        <tbody>${changeRows}</tbody>
      </table></div>

      <div class="section-title">样品物性约束（峰位顺序 / 斜率符号，作用于完整反事实状态）</div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>约束</th><th>规则</th><th>观测状态</th><th>阈值</th><th>结果</th></tr></thead>
        <tbody>${physicalRows || '<tr><td colspan="5" class="muted">无</td></tr>'}</tbody>
      </table></div>
      ${reasonsHtml}
      ${dupButtons}

      <div class="section-title">原始光谱曲线 vs 反事实曲线</div>
      <div class="chart-wrap">
        <canvas id="curveChart"></canvas>
        <div class="chart-legend">
          <span><i class="legend-dot" style="background:#8a94a6"></i>原始光谱（${escapeHtml(a.sample_id)}）</span>
          <span><i class="legend-dot" style="background:#d64545"></i>反事实光谱（${escapeHtml(a.attribution_id)}）</span>
        </div>
      </div>
      <p class="muted" style="font-size:12px;margin-top:8px">搜索：${escapeHtml(a.search_stats.strategy || "")}；尝试层 ${(a.search_stats.layers_tried || []).join(",")}；评估候选 ${a.search_stats.candidates_evaluated} 个。</p>
    `;

    $("#reviewToggle").addEventListener("click", () => {
      if (state.reviewed.has(a.attribution_id)) state.reviewed.delete(a.attribution_id);
      else state.reviewed.add(a.attribution_id);
      localStorage.setItem(REVIEW_KEY, JSON.stringify(Array.from(state.reviewed)));
      renderDetail(state.detail);
      renderList();
    });
    $$("[data-curve-sample]").forEach((btn) =>
      btn.addEventListener("click", () => loadChart(btn.dataset.curveSample, a.attribution_id)));
    requestAnimationFrame(() => drawChart());
  }

  /* ---------------- chart ---------------- */
  async function loadChart(sampleId, attrId) {
    try {
      const data = await fetchJson(`/api/curve/${encodeURIComponent(sampleId)}?attr=${encodeURIComponent(attrId)}`);
      state.chartData = data;
      requestAnimationFrame(() => drawChart());
    } catch (err) {
      const canvas = $("#curveChart");
      if (canvas) {
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, canvas.width, canvas.height);
      }
    }
  }

  function drawChart() {
    const canvas = $("#curveChart");
    const data = state.chartData;
    if (!canvas || !data) return;
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth || 900;
    const H = canvas.clientHeight || 320;
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    const x = data.x;
    const yOrig = data.y_original;
    const yCf = data.y_counterfactual;
    const allY = yOrig.concat(yCf || []);
    let ymin = Math.min(...allY);
    let ymax = Math.max(...allY);
    const padY = (ymax - ymin) * 0.08 || 0.1;
    ymin -= padY; ymax += padY;
    const pad = { l: 56, r: 18, t: 16, b: 38 };
    const xmin = x[0], xmax = x[x.length - 1];
    const X = (v) => pad.l + ((v - xmin) / (xmax - xmin)) * (W - pad.l - pad.r);
    const Y = (v) => pad.t + (1 - (v - ymin) / (ymax - ymin)) * (H - pad.t - pad.b);

    ctx.font = "11px ui-monospace, Menlo, monospace";
    ctx.strokeStyle = "#e9edf4"; ctx.fillStyle = "#8a94a6"; ctx.lineWidth = 1;
    const yTicks = 5;
    for (let i = 0; i <= yTicks; i++) {
      const value = ymin + ((ymax - ymin) * i) / yTicks;
      const yy = Y(value);
      ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(W - pad.r, yy); ctx.stroke();
      ctx.textAlign = "right"; ctx.fillText(value.toFixed(2), pad.l - 8, yy + 4);
    }
    for (let xv = Math.ceil(xmin / 100) * 100; xv <= xmax; xv += 100) {
      const xx = X(xv);
      ctx.strokeStyle = "#f0f3f8";
      ctx.beginPath(); ctx.moveTo(xx, pad.t); ctx.lineTo(xx, H - pad.b); ctx.stroke();
      ctx.fillStyle = "#8a94a6"; ctx.textAlign = "center";
      ctx.fillText(String(xv), xx, H - pad.b + 18);
    }
    ctx.fillStyle = "#6b7686"; ctx.textAlign = "center";
    ctx.fillText("波数 (cm⁻¹)", (pad.l + W - pad.r) / 2, H - 6);
    ctx.save();
    ctx.translate(14, (pad.t + H - pad.b) / 2); ctx.rotate(-Math.PI / 2);
    ctx.fillText("吸光度 (a.u.)", 0, 0);
    ctx.restore();

    function plot(yArr, color, width, dash) {
      if (!yArr) return;
      ctx.beginPath();
      yArr.forEach((yv, i) => {
        const px = X(x[i]), py = Y(yv);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash || []);
      ctx.lineJoin = "round"; ctx.stroke(); ctx.setLineDash([]);
    }
    plot(yOrig, "#8a94a6", 1.8, []);
    plot(yCf, "#d64545", 2.2, [6, 3]);

    // 标记反事实改动的峰位（若曲线参数可用）
    if (data.cf_params) {
      ["peak_pos_hi", "peak_pos_lo"].forEach((key) => {
        const v = data.cf_params[key];
        if (v == null) return;
        const xx = X(v);
        ctx.strokeStyle = "rgba(214,69,69,.35)"; ctx.setLineDash([3, 4]);
        ctx.beginPath(); ctx.moveTo(xx, pad.t); ctx.lineTo(xx, H - pad.b); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = "#d64545"; ctx.textAlign = "left";
        ctx.fillText(key === "peak_pos_hi" ? "高波数峰" : "低波数峰", xx + 4, pad.t + 12);
      });
    }
  }
  window.addEventListener("resize", () => { if ($("#panel-review").classList.contains("active")) drawChart(); });

  /* ---------------- anomalies tab ---------------- */
  async function loadAnomalies() {
    try {
      const data = await fetchJson("/api/anomalies?code=" + encodeURIComponent(state.anomalyCode));
      renderAnomalies(data);
    } catch (err) { /* 忽略 */ }
  }
  function renderAnomalies(data) {
    if (!data) return;
    const tbody = $("#anomalyTable tbody");
    tbody.innerHTML = data.anomalies
      .map((a) => `<tr>
        <td class="mono">${escapeHtml(a.anomaly_id)}</td>
        <td class="mono">${escapeHtml(a.sample_id)}<br><span class="muted" style="font-size:11px">${escapeHtml(a.sample_group)}</span></td>
        <td><strong>${escapeHtml(a.field_label_zh)}</strong><br><span class="mono muted" style="font-size:11px">${escapeHtml(a.field)}</span></td>
        <td><span class="badge infeasible mono" style="font-size:11px">${escapeHtml(a.business_code)}</span></td>
        <td class="mono">${escapeHtml(a.raw_value) || "（空）"}</td>
        <td class="mono" style="font-size:11.5px">${escapeHtml(JSON.stringify(a.threshold || {}))}</td>
        <td>${escapeHtml(a.message_zh)}</td>
      </tr>`).join("");
  }

  /* ---------------- model tab ---------------- */
  async function loadModel() {
    try {
      const [metrics, preds] = await Promise.all([fetchJson("/api/model"), fetchJson("/api/predictions")]);
      renderConfusion(metrics);
      renderMetrics(metrics);
      renderPredictions(preds);
    } catch (err) { /* 忽略 */ }
  }
  function renderConfusion(m) {
    $("#modelAcc").innerHTML = `准确率 <strong>${pct(m.accuracy, 2)}</strong>（${m.correct}/${m.total}）`;
    const cm = m.confusion_matrix;
    const labels = cm.labels_zh;
    const matrix = cm.matrix;
    const maxN = Math.max(...matrix.map((r) => Math.max(...r)), 1);
    let html = `<div class="confusion-grid" style="grid-template-columns: 90px repeat(${labels.length}, 1fr)">`;
    html += `<div class="conf-cell head"></div>` + labels.map((l) => `<div class="conf-cell head">预测<br>${escapeHtml(l)}</div>`).join("");
    matrix.forEach((row, i) => {
      html += `<div class="conf-cell rowhead">真实<br>${escapeHtml(labels[i])}</div>`;
      row.forEach((n) => {
        const alpha = 0.08 + 0.72 * (n / maxN);
        html += `<div class="conf-cell" style="background:rgba(31,111,235,${alpha.toFixed(3)});color:${n / maxN > 0.55 ? "#fff" : "#1f2733"}">
          <div class="n">${n}</div></div>`;
      });
    });
    html += `</div>`;
    $("#confusionWrap").innerHTML = html;
  }
  function renderMetrics(m) {
    $("#metricTable tbody").innerHTML = m.class_order
      .map((c) => {
        const e = m.per_class[c.code] || {};
        return `<tr><td><span class="badge cls-${c.code}">${escapeHtml(c.name_zh)}</span> <span class="mono muted">${c.code}</span></td>
          <td class="num">${fmt(e.precision, 3)}</td><td class="num">${fmt(e.recall, 3)}</td>
          <td class="num">${fmt(e.f1, 3)}</td><td class="num">${e.support ?? "—"}</td></tr>`;
      }).join("");
  }
  function renderPredictions(p) {
    const codes = p.class_order.map((c) => c.code);
    $("#probHead").textContent = "各类别预测概率";
    $("#predTable tbody").innerHTML = p.samples
      .map((s) => {
        const bars = codes
          .map((code) => {
            const v = s.probabilities[code] || 0;
            return `<div style="display:flex;align-items:center;gap:6px;margin:2px 0">
              <span style="width:64px;font-size:11px;color:var(--muted)">${escapeHtml(classZh(code))}</span>
              <span style="flex:1;height:7px;background:#eef1f6;border-radius:99px;overflow:hidden"><i style="display:block;height:100%;width:${(v * 100).toFixed(1)}%;background:${code === s.predicted_class ? "#1f6feb" : "#9fb4d8"}"></i></span>
              <span class="mono" style="width:52px;text-align:right;font-size:11px">${v.toFixed(3)}</span></div>`;
          }).join("");
        return `<tr>
          <td class="mono">${escapeHtml(s.sample_id)}</td>
          <td><span class="muted">${escapeHtml(s.sample_group)}</span></td>
          <td>${classBadge(s.true_label)}</td>
          <td>${classBadge(s.predicted_class)} ${s.is_correct ? '<span class="check-pass">✓</span>' : '<span class="check-fail">✗</span>'}</td>
          <td style="min-width:300px">${bars}</td></tr>`;
      }).join("");
  }

  /* ---------------- diff tab ---------------- */
  async function loadDiff() {
    const body = $("#diffBody");
    try {
      const data = await fetchJson("/api/diff-report");
      if (!data.available) { body.innerHTML = `<p class="muted">尚未生成差异报告，请运行 <code>python -m spectra_lab.rerun_check</code>。</p>`; return; }
      const r = data.report;
      let html = `<p>两次独立运行对比 <code>outputs/rerun_a</code> 与 <code>outputs/rerun_b</code>，差异位置总数：
        <strong style="color:${r.identical ? "var(--ok)" : "var(--bad)"}">${r.total_differences}</strong>
        ${r.identical ? '<span class="pill ok">逐字段一致 ✅</span>' : '<span class="pill bad">存在差异 ❌</span>'}</p>`;
      r.files.forEach((f) => {
        html += `<div class="diff-file"><h3><code>${escapeHtml(f.file)}</code>
          <span class="pill ${f.status === "identical" ? "ok" : "bad"}">${f.status === "identical" ? "一致" : f.status === "missing" ? "缺失" : f.difference_count + " 处差异"}</span></h3>`;
        if (f.differences && f.differences.length) {
          html += `<table class="diff-table"><thead><tr><th>差异位置</th><th>类型</th><th>运行 A</th><th>运行 B</th></tr></thead><tbody>` +
            f.differences.map((d) => `<tr><td class="mono">${escapeHtml(d.path)}</td><td>${escapeHtml(d.kind)}</td>
              <td class="mono">${escapeHtml(JSON.stringify(d.run_a))}</td><td class="mono">${escapeHtml(JSON.stringify(d.run_b))}</td></tr>`).join("") +
            `</tbody></table>${f.differences_truncated ? '<p class="muted">明细已截断，完整内容见 outputs/diff_report.json</p>' : ""}`;
        }
        html += `</div>`;
      });
      body.innerHTML = html;
    } catch (err) {
      body.innerHTML = `<p class="muted">差异报告加载失败：${escapeHtml(err.message)}</p>`;
    }
  }
  $("#refreshDiffBtn").addEventListener("click", loadDiff);

  document.addEventListener("DOMContentLoaded", init);
})();

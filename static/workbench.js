const elements = {
  storyboard: document.getElementById("storyboard"),
  seed: document.getElementById("seed"),
  submit: document.getElementById("submit"),
  loadSample: document.getElementById("load-sample"),
  message: document.getElementById("submit-message"),
  health: document.getElementById("health"),
  taskPanel: document.getElementById("task-panel"),
  taskId: document.getElementById("task-id"),
  statusBadge: document.getElementById("status-badge"),
  progressBar: document.getElementById("progress-bar"),
  progressText: document.getElementById("progress-text"),
  summaryGrid: document.getElementById("summary-grid"),
  errorList: document.getElementById("error-list"),
  framesPanel: document.getElementById("frames-panel"),
  frames: document.getElementById("frames"),
  consistency: document.getElementById("consistency"),
  contactLink: document.getElementById("contact-link"),
  artifactsPanel: document.getElementById("artifacts-panel"),
  reportLink: document.getElementById("report-link"),
  logLink: document.getElementById("log-link"),
  conclusion: document.getElementById("conclusion"),
  recompute: document.getElementById("recompute"),
};

let activeTask = null;
let pollTimer = null;

async function getJson(url, options = {}) {
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) {
    const message = body?.error?.message || `HTTP ${response.status}`;
    throw new Error(message);
  }
  return body;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  }[character]));
}

async function loadHealth() {
  try {
    const body = await getJson("/api/health");
    elements.health.textContent =
      `DB ready · ${body.config_version} · ${body.task_workers} workers`;
  } catch (error) {
    elements.health.textContent = `服务不可用：${error.message}`;
  }
}

async function loadSample() {
  try {
    const body = await getJson("/api/sample");
    elements.storyboard.value = body.storyboard;
    elements.seed.value = body.seed;
    elements.message.textContent = `已载入 ${body.storyboard_source}`;
  } catch (error) {
    elements.message.textContent = error.message;
  }
}

function setStatusBadge(status) {
  elements.statusBadge.textContent = status;
  elements.statusBadge.className = `badge ${status}`;
}

function renderSummary(status) {
  const progress = status.progress || {};
  const total = progress.total || 0;
  const processed = progress.processed || 0;
  const percent = total ? Math.min(100, (processed / total) * 100) : 0;
  elements.progressBar.style.width = `${percent}%`;
  elements.progressText.textContent =
    `${progress.completed || 0} 成功 / ${progress.failed || 0} 失败 / ${total} 镜头`;
  const consistency = status.consistency_summary;
  const conclusion = status.conclusion;
  const cards = [
    ["种子", status.seed],
    ["降级参考", status.degradation_count ?? 0],
    ["角色一致性", consistency ? consistency.character_score : "—"],
    ["色调一致性", consistency ? consistency.tone_score : "—"],
    ["整段结论", conclusion ? conclusion.overall : "生成中"],
    ["成功镜头", progress.completed || 0],
    ["失败镜头", progress.failed || 0],
    ["待处理", progress.pending || 0],
  ];
  elements.summaryGrid.innerHTML = cards
    .map(([label, value]) => (
      `<div class="summary-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`
    ))
    .join("");
  const failed = status.failed_shots || [];
  elements.errorList.textContent = failed.length
    ? failed.map((item) => `镜头 ${item.shot_number ?? item.ordinal}: ${item.error?.message || "失败"}`).join("\n")
    : "";
}

function renderFrames(report) {
  const style = new Map(
    report.style.per_shot.map((entry) => [entry.shot_id, entry])
  );
  const references = new Map(
    report.references.per_shot.map((entry) => [entry.shot_id, entry])
  );
  const frames = report.generation.frames.filter((frame) => frame.status === "completed");
  elements.frames.innerHTML = frames.map((frame, index) => {
    const styleEntry = style.get(frame.shot_id) || {};
    const reference = references.get(frame.shot_id) || {};
    const finalUrl = `/api/tasks/${report.task.task_id}/frames/${frame.final_artifact.split("/").pop()}`;
    const rawUrl = `/api/tasks/${report.task.task_id}/raw/${frame.raw_artifact.split("/").pop()}`;
    const tone = styleEntry.projected?.main_tone;
    return `
      <article class="frame-card">
        <img src="${finalUrl}" alt="${escapeHtml(frame.shot_id)}">
        <footer>
          <span>${String(index + 1).padStart(2, "0")} · ${escapeHtml(frame.shot_id)} · ${escapeHtml(reference.selected_reference?.relative_path || "")}</span>
          <span>
            ${tone ? `H ${escapeHtml(tone.hue_deg)}° · ` : ""}
            <a href="${rawUrl}" target="_blank" rel="noreferrer">原始副本</a>
          </span>
        </footer>
      </article>
    `;
  }).join("");
  elements.contactLink.href = `/api/tasks/${report.task.task_id}/contact-sheet`;
  const character = report.consistency.character;
  const tone = report.consistency.tone;
  elements.consistency.innerHTML = `
    <div class="metric-box">
      <h3>角色一致性 ${character.pass ? "PASS" : "REVIEW"}</h3>
      <p>综合得分 ${escapeHtml(character.overall_score)} / 100</p>
      <p>同角色镜头对 ${character.violating_pairs.length} 个越界</p>
      <p>阈值 ${escapeHtml(character.threshold)} · 8×8×8 颜色直方图 L1</p>
    </div>
    <div class="metric-box">
      <h3>色调一致性 ${tone.pass ? "PASS" : "REVIEW"}</h3>
      <p>综合得分 ${escapeHtml(tone.overall_score)} / 100</p>
      <p>相邻镜头越界 ${tone.violating_pairs.length} 对</p>
      <p>全段色相方差 ${escapeHtml(tone.segment.hue_variance_deg2)} deg²</p>
    </div>
  `;
}

function renderReport(report) {
  if (!report) return;
  elements.framesPanel.classList.remove("hidden");
  elements.artifactsPanel.classList.remove("hidden");
  elements.reportLink.href = `/api/tasks/${report.task.task_id}/report`;
  elements.logLink.href = `/api/tasks/${report.task.task_id}/log`;
  elements.conclusion.textContent = JSON.stringify(
    {
      conclusion: report.conclusion,
      parse_error_counts: report.parse.error_counts,
      degradations: report.references.degradations.map((item) => ({
        shot: item.shot_id,
        reason: item.reason_code,
        selected: item.selected_reference,
      })),
      consistency: report.consistency.summary,
    },
    null,
    2
  );
  renderFrames(report);
}

async function refreshStatus(taskId) {
  const status = await getJson(`/api/tasks/${taskId}`);
  setStatusBadge(status.status);
  renderSummary(status);
  if (["completed", "completed_with_errors"].includes(status.status)) {
    clearInterval(pollTimer);
    pollTimer = null;
    const report = await getJson(`/api/tasks/${taskId}/report`);
    renderReport(report);
    elements.submit.disabled = false;
  } else if (status.status === "failed") {
    clearInterval(pollTimer);
    pollTimer = null;
    elements.submit.disabled = false;
  }
}

async function submitTask() {
  elements.submit.disabled = true;
  elements.message.textContent = "正在排队…";
  elements.frames.innerHTML = "";
  elements.consistency.innerHTML = "";
  elements.conclusion.textContent = "";
  elements.framesPanel.classList.add("hidden");
  elements.artifactsPanel.classList.add("hidden");
  try {
    const body = await getJson("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        storyboard: elements.storyboard.value,
        seed: Number(elements.seed.value),
        storyboard_source: "ui-submission",
      }),
    });
    activeTask = body.task_id;
    elements.taskPanel.classList.remove("hidden");
    elements.taskId.textContent = `${body.task_id} · ${body.fingerprint.slice(0, 18)}…`;
    elements.message.textContent = body.idempotent
      ? "相同输入与种子，已返回现有任务。"
      : "任务已提交，正在按固定并发度执行。";
    if (pollTimer) clearInterval(pollTimer);
    await refreshStatus(activeTask);
    pollTimer = setInterval(() => {
      refreshStatus(activeTask).catch((error) => {
        elements.message.textContent = error.message;
      });
    }, 900);
  } catch (error) {
    elements.message.textContent = error.message;
    elements.submit.disabled = false;
  }
}

async function recompute() {
  if (!activeTask) return;
  elements.recompute.disabled = true;
  try {
    const report = await getJson(`/api/tasks/${activeTask}/recompute`, {
      method: "POST",
    });
    renderReport(report);
    elements.message.textContent = "一致性报告已从落盘帧重新计算。";
  } catch (error) {
    elements.message.textContent = error.message;
  } finally {
    elements.recompute.disabled = false;
  }
}

elements.loadSample.addEventListener("click", loadSample);
elements.submit.addEventListener("click", submitTask);
elements.recompute.addEventListener("click", recompute);

loadHealth();
loadSample().then(() => {
  if (!elements.seed.value) elements.seed.value = 20261130;
});

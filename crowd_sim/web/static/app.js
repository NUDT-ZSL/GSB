"use strict";

const canvas = document.getElementById("sceneCanvas");
const ctx = canvas.getContext("2d");
const statusLine = document.getElementById("statusLine");
const resultBox = document.getElementById("resultBox");
const replayBox = document.getElementById("replayBox");
const runSelect = document.getElementById("runSelect");
const frameInput = document.getElementById("frameInput");
const agentSelect = document.getElementById("agentSelect");
const agentFrame = document.getElementById("agentFrame");
const eventIdInput = document.getElementById("eventIdInput");
const adjustText = document.getElementById("adjustText");

let scene = null;
let currentRun = null;
let frameCount = 0;
let currentFrame = 0;
let framePayload = null;
let playTimer = null;

async function fetchJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(JSON.stringify(data, null, 2));
  return data;
}

function transform() {
  const [xmin, ymin, xmax, ymax] = scene.bounds;
  const margin = 24;
  const scale = Math.min(
    (canvas.width - margin * 2) / (xmax - xmin),
    (canvas.height - margin * 2) / (ymax - ymin)
  );
  return {
    scale,
    x: (x) => margin + (x - xmin) * scale,
    y: (y) => canvas.height - margin - (y - ymin) * scale,
  };
}

function draw() {
  if (!scene || !framePayload) return;
  const tr = transform();
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#f3efe4";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  const [xmin, ymin, xmax, ymax] = scene.bounds;
  ctx.strokeStyle = "#243447";
  ctx.lineWidth = 2;
  ctx.strokeRect(tr.x(xmin), tr.y(ymax), (xmax - xmin) * tr.scale, (ymax - ymin) * tr.scale);

  for (const polygon of scene.polygons) {
    ctx.beginPath();
    polygon.vertices.forEach(([x, y], index) => {
      if (index === 0) ctx.moveTo(tr.x(x), tr.y(y));
      else ctx.lineTo(tr.x(x), tr.y(y));
    });
    ctx.closePath();
    ctx.fillStyle = "rgba(125, 91, 49, 0.30)";
    ctx.fill();
    ctx.strokeStyle = "#7d5b31";
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  for (const obstacle of scene.obstacles) {
    ctx.beginPath();
    ctx.arc(
      tr.x(obstacle.center[0]),
      tr.y(obstacle.center[1]),
      obstacle.radius * tr.scale,
      0,
      Math.PI * 2
    );
    ctx.fillStyle = "rgba(95, 111, 128, 0.45)";
    ctx.fill();
    ctx.strokeStyle = "#51606f";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = "#33414f";
    ctx.font = "12px sans-serif";
    ctx.fillText(obstacle.id, tr.x(obstacle.center[0]) - 8, tr.y(obstacle.center[1]));
  }

  drawFormation(framePayload.frame.center);
  drawTargets();
  drawAgents();
  drawEvents();

  const eventCount = framePayload.events.length;
  statusLine.textContent =
    `Run ${currentRun} · 帧 ${currentFrame}/${frameCount - 1} · ` +
    `t=${framePayload.frame.time.toFixed(2)}s · 本帧事件 ${eventCount} 个`;
}

function drawFormation(center) {
  const tr = transform();
  const spec = scene.formation;
  const ids = scene.recorders.map((r) => r.id).sort();
  ctx.save();
  ctx.setLineDash([6, 5]);
  ctx.strokeStyle = "rgba(38, 113, 158, 0.65)";
  ctx.lineWidth = 1.5;
  if (spec.kind === "circle") {
    const radius = (spec.spacing * ids.length) / (2 * Math.PI);
    ctx.beginPath();
    ctx.arc(tr.x(center[0]), tr.y(center[1]), radius * tr.scale, 0, Math.PI * 2);
    ctx.stroke();
  } else {
    const span = ((ids.length - 1) * spec.spacing) / 2;
    ctx.beginPath();
    ctx.moveTo(tr.x(center[0]), tr.y(center[1] + span));
    ctx.lineTo(tr.x(center[0]), tr.y(center[1] - span));
    ctx.stroke();
  }
  ctx.setLineDash([]);
  ctx.beginPath();
  ctx.arc(tr.x(center[0]), tr.y(center[1]), 3.2, 0, Math.PI * 2);
  ctx.fillStyle = "#26719e";
  ctx.fill();
  ctx.restore();
}

function drawTargets() {
  const tr = transform();
  for (const recorder of scene.recorders) {
    const [x, y] = recorder.target;
    ctx.save();
    ctx.strokeStyle = "#3e8e5a";
    ctx.lineWidth = 2;
    ctx.strokeRect(tr.x(x) - 6, tr.y(y) - 6, 12, 12);
    ctx.font = "11px sans-serif";
    ctx.fillStyle = "#3e8e5a";
    ctx.fillText(`${recorder.id}目标`, tr.x(x) + 8, tr.y(y) - 6);
    ctx.restore();
  }
}

function drawAgents() {
  const tr = transform();
  const eventAgents = new Set(framePayload.events.flatMap((e) => e.agent_ids));
  const collisionAgents = new Set(
    framePayload.events.filter((e) => e.kind === "collision").flatMap((e) => e.agent_ids)
  );
  for (const state of framePayload.agents) {
    const recorder = scene.recorders.find((r) => r.id === state.agent_id);
    const [x, y] = [state.pos_x, state.pos_y];
    const radius = recorder.avoid_radius * tr.scale;

    ctx.beginPath();
    ctx.arc(tr.x(x), tr.y(y), radius, 0, Math.PI * 2);
    ctx.fillStyle = collisionAgents.has(state.agent_id)
      ? "rgba(239,111,108,0.25)"
      : "rgba(88,196,220,0.18)";
    ctx.fill();
    ctx.strokeStyle = "rgba(38,113,158,0.55)";
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(tr.x(x), tr.y(y), 5, 0, Math.PI * 2);
    ctx.fillStyle = collisionAgents.has(state.agent_id)
      ? "#ef6f6c"
      : eventAgents.has(state.agent_id)
        ? "#f0b35a"
        : "#1f6f96";
    ctx.fill();

    ctx.strokeStyle = "#c64a47";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(tr.x(x), tr.y(y));
    ctx.lineTo(tr.x(x + state.vel_x * 2.2), tr.y(y + state.vel_y * 2.2));
    ctx.stroke();

    ctx.fillStyle = "#17212c";
    ctx.font = "bold 12px sans-serif";
    ctx.fillText(state.agent_id, tr.x(x) + 7, tr.y(y) - 7);
  }
}

function drawEvents() {
  for (const event of framePayload.events) {
    const position = event.positions[0];
    const tr = transform();
    ctx.beginPath();
    ctx.arc(tr.x(position[0]), tr.y(position[1]), 13, 0, Math.PI * 2);
    ctx.strokeStyle = event.kind === "collision" ? "#ef6f6c" : "#f0b35a";
    ctx.lineWidth = 2.5;
    ctx.stroke();
    ctx.fillStyle = ctx.strokeStyle;
    ctx.font = "bold 12px sans-serif";
    ctx.fillText(String(event.event_id), tr.x(position[0]) + 15, tr.y(position[1]) - 12);
  }
}

async function loadFrame(frame) {
  currentFrame = Math.max(0, Math.min(frame, frameCount - 1));
  frameInput.value = currentFrame;
  framePayload = await fetchJson(`/api/frame/${currentFrame}?run_id=${currentRun}`);
  draw();
}

async function refreshRuns(selectId) {
  const runs = await fetchJson("/api/runs");
  runSelect.innerHTML = "";
  for (const run of runs) {
    const option = document.createElement("option");
    option.value = run.run_id;
    option.textContent = `#${run.run_id} ${run.label} (${run.frame_count}帧)`;
    runSelect.appendChild(option);
  }
  if (runs.length) {
    currentRun = selectId || runs[runs.length - 1].run_id;
    runSelect.value = String(currentRun);
    const selected = runs.find((run) => run.run_id === currentRun) || runs[runs.length - 1];
    frameCount = selected.frame_count;
    await loadFrame(0);
  }
}

async function initialize() {
  scene = await fetchJson("/api/scene");
  agentSelect.innerHTML = "";
  for (const recorder of scene.recorders) {
    const option = document.createElement("option");
    option.value = recorder.id;
    option.textContent = recorder.id;
    agentSelect.appendChild(option);
  }
  try {
    await refreshRuns();
  } catch (error) {
    statusLine.textContent = "尚无推演记录，请点击“运行推演并入库”。";
  }
}

document.getElementById("runBtn").addEventListener("click", async () => {
  const result = await fetchJson("/api/run", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({label: "web-run"}),
  });
  await refreshRuns(result.run_id);
  replayBox.innerHTML = `<span class="ok">已入库 run #${result.run_id}，${result.frame_count} 帧。</span>`;
});

document.getElementById("replayBtn").addEventListener("click", async () => {
  const result = await fetchJson("/api/replay");
  replayBox.innerHTML = result.identical
    ? `<span class="ok">两次重放逐帧一致：${result.frame_count} 帧</span>\n` +
      `hash A: ${result.hash_a.slice(0, 20)}...\nhash B: ${result.hash_b.slice(0, 20)}...`
    : `<span class="bad">重放不一致</span>\n${JSON.stringify(result.mismatches, null, 2)}`;
});

runSelect.addEventListener("change", async () => {
  currentRun = Number(runSelect.value);
  const runs = await fetchJson("/api/runs");
  frameCount = runs.find((run) => run.run_id === currentRun).frame_count;
  await loadFrame(0);
});

frameInput.addEventListener("change", () => loadFrame(Number(frameInput.value)));
document.getElementById("prevBtn").addEventListener("click", () => loadFrame(currentFrame - 1));
document.getElementById("nextBtn").addEventListener("click", () => loadFrame(currentFrame + 1));
document.getElementById("playBtn").addEventListener("click", (event) => {
  if (playTimer) {
    clearInterval(playTimer);
    playTimer = null;
    event.target.textContent = "播放";
    return;
  }
  event.target.textContent = "暂停";
  playTimer = setInterval(async () => {
    if (currentFrame >= frameCount - 1) {
      clearInterval(playTimer);
      playTimer = null;
      event.target.textContent = "播放";
      return;
    }
    await loadFrame(currentFrame + 1);
  }, 120);
});

document.getElementById("queryAgentBtn").addEventListener("click", async () => {
  try {
    const data = await fetchJson(
      `/api/agent/${agentSelect.value}?run_id=${currentRun}&frame=${Number(agentFrame.value)}`
    );
    resultBox.textContent = JSON.stringify(data, null, 2);
  } catch (error) {
    resultBox.textContent = error.message;
  }
});

document.getElementById("queryEventBtn").addEventListener("click", async () => {
  try {
    const data = await fetchJson(
      `/api/event/${Number(eventIdInput.value)}?run_id=${currentRun}`
    );
    resultBox.textContent = JSON.stringify(data, null, 2);
  } catch (error) {
    resultBox.textContent = error.message;
  }
});

document.getElementById("recomputeBtn").addEventListener("click", async () => {
  try {
    const payload = JSON.parse(adjustText.value);
    const result = await fetchJson("/api/recompute", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    replayBox.innerHTML =
      `<span class="ok">重算完成 run #${result.run_id}，${result.frame_count} 帧。</span>`;
    await refreshRuns(result.run_id);
  } catch (error) {
    replayBox.innerHTML = `<span class="bad">${error.message}</span>`;
  }
});

initialize().catch((error) => {
  statusLine.textContent = error.message;
});

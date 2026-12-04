"""检修工程师使用的诊断视图页面（纯原生 HTML/JS，离线可用）。"""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>水轮机监测配置 · 资源版本裁决诊断台</title>
<style>
  :root { --bg:#0f172a; --panel:#1e293b; --line:#334155; --text:#e2e8f0;
          --muted:#94a3b8; --ok:#22c55e; --bad:#ef4444; --warn:#f59e0b; --info:#38bdf8; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: "PingFang SC","Microsoft YaHei",system-ui,sans-serif;
         background:var(--bg); color:var(--text); }
  header { padding:18px 24px; border-bottom:1px solid var(--line);
            display:flex; align-items:center; gap:16px; flex-wrap:wrap; }
  header h1 { font-size:18px; margin:0; }
  header .sub { color:var(--muted); font-size:13px; }
  .spacer { flex:1; }
  button { background:#2563eb; color:#fff; border:0; border-radius:6px; padding:8px 14px;
           font-size:13px; cursor:pointer; }
  button.secondary { background:#334155; }
  main { padding:20px 24px; max-width:1280px; margin:0 auto; }
  .banner { border-radius:8px; padding:12px 16px; margin-bottom:18px; font-size:14px;
            border:1px solid var(--line); background:var(--panel); }
  .banner.ok { border-color:rgba(34,197,94,.5); }
  .banner.bad { border-color:rgba(239,68,68,.6); background:rgba(239,68,68,.12); }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:10px;
          padding:16px 18px; margin-bottom:22px; }
  .card h2 { font-size:15px; margin:0 0 4px; display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  .card .meta { color:var(--muted); font-size:12px; margin-bottom:12px; }
  .ver { font-size:12px; background:#0b1220; border:1px solid var(--line); border-radius:999px;
         padding:2px 10px; }
  table { width:100%; border-collapse:collapse; font-size:12.5px; }
  th, td { text-align:left; padding:7px 8px; border-bottom:1px solid var(--line);
           vertical-align:top; }
  th { color:var(--muted); font-weight:600; white-space:nowrap; }
  td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
  .badge { display:inline-block; border-radius:999px; padding:2px 10px; font-size:12px;
           font-weight:600; white-space:nowrap; }
  .badge.accepted { background:rgba(34,197,94,.18); color:var(--ok); }
  .badge.conflict { background:rgba(239,68,68,.18); color:var(--bad); }
  .badge.invalid_param { background:rgba(245,158,11,.18); color:var(--warn); }
  .badge.refetch { background:rgba(56,189,248,.18); color:var(--info); }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size:12px; }
  .muted { color:var(--muted); }
  .ok-text { color:var(--ok); font-weight:600; }
  .bad-text { color:var(--bad); font-weight:600; }
  .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:18px; }
  @media (max-width: 980px) { .grid2 { grid-template-columns:1fr; } }
  .section-title { font-size:14px; margin:26px 0 10px; color:var(--text); }
  footer { color:var(--muted); font-size:12px; padding:18px 24px; text-align:center; }
  .pill-row { display:flex; gap:8px; flex-wrap:wrap; margin-top:6px; }
  .pill { font-size:12px; border:1px solid var(--line); border-radius:6px; padding:3px 8px;
          background:#0b1220; }
</style>
</head>
<body>
<header>
  <div>
    <h1>水电站检修平台 · 监测配置资源版本裁决诊断台</h1>
    <div class="sub">乐观并发控制（resourceVersion CAS）· 逐请求裁决与冲突审计 · 本地服务</div>
  </div>
  <div class="spacer"></div>
  <span class="sub" id="updatedAt">加载中…</span>
  <button onclick="loadAll()">刷新</button>
  <button class="secondary" onclick="toggleAuto()" id="autoBtn">自动刷新：关</button>
</header>
<main>
  <div id="globalBanner" class="banner">正在加载诊断数据…</div>
  <div id="objects"></div>
  <h2 class="section-title">冲突审计（与 409 裁决响应一一对应）</h2>
  <div class="card"><div id="audits">加载中…</div></div>
</main>
<footer>服务接口：<span class="mono">GET /api/diagnostics</span> · <span class="mono">GET /api/audits</span> · <span class="mono">GET /api/health</span></footer>
<script>
let autoTimer = null;
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function badge(verdict) {
  const map = {accepted:["accepted","受理成功"], conflict:["conflict","冲突拒绝 409"],
               invalid_param:["invalid_param","参数错误 400"]};
  const [cls, text] = map[verdict] || ["refetch", verdict];
  return `<span class="badge ${cls}">${esc(text)}</span>`;
}
function fmtTime(ts) { return ts ? esc(ts.replace("T", " ").slice(0, 23)) : ""; }

function renderBanner(data) {
  const objs = data.objects || [];
  const bad = objs.filter(o => !o.contentMatchesLastSuccess);
  const conflicts = objs.reduce((n, o) => n + o.conflictAudits.length, 0);
  if (bad.length === 0) {
    document.getElementById("globalBanner").className = "banner ok";
    document.getElementById("globalBanner").innerHTML =
      `✅ 全部 ${objs.length} 个对象的当前配置均与最后一次成功写入一致；` +
      `累计保留 <b>${conflicts}</b> 条冲突审计，未发现旧配置覆盖新配置。`;
  } else {
    document.getElementById("globalBanner").className = "banner bad";
    document.getElementById("globalBanner").innerHTML =
      `⚠️ 发现 ${bad.length} 个对象的当前配置与最后一次成功写入不符：` +
      bad.map(o => esc(o.object.objectId)).join("、") +
      `。请在下方裁决链中定位被拒冲突或未拦截覆盖。`;
  }
  document.getElementById("updatedAt").textContent = "诊断生成于 " + fmtTime(data.generatedAt);
}

function renderObject(o) {
  const rec = o.object;
  const rows = (o.decisions || []).map(d => {
    const effective = d.verdict === "accepted"
      ? `<span class="ok-text">v${d.effectiveVersion}</span>`
      : `v${d.effectiveVersion}`;
    const audit = d.auditId ? `<span class="mono">${esc(d.auditId)}</span>` : "—";
    return `<tr>
      <td class="mono">${esc(d.decisionId)}</td>
      <td>${fmtTime(d.timestamp)}</td>
      <td>${esc(d.terminalId)}</td>
      <td class="num">${d.submittedVersion == null ? "—" : "v" + d.submittedVersion}</td>
      <td class="num">v${d.currentVersionAtDecision}</td>
      <td>${badge(d.verdict)}</td>
      <td class="num">${effective}</td>
      <td>${audit}</td>
      <td class="muted">${esc(d.reason || "")}</td>
    </tr>`;
  }).join("");
  const params = Object.entries(rec.monitoringParameters || {}).map(([k, p]) => {
    const val = (p && typeof p === "object") ? p.value : p;
    const unit = (p && typeof p === "object" && p.unit) ? " " + esc(p.unit) : "";
    return `<span class="pill">${esc(k)} = ${esc(val)}${unit}</span>`;
  }).join("");
  return `<div class="card">
    <h2>${esc(rec.name)} <span class="mono muted">${esc(rec.objectId)}</span>
      <span class="ver">当前 resourceVersion = v${rec.resourceVersion}</span>
      <span class="ver">最后成功写入 ${esc(o.lastAcceptedDecisionId || "—")}</span>
      ${o.contentMatchesLastSuccess
        ? '<span class="badge accepted">内容=最后成功写入</span>'
        : '<span class="badge conflict">内容与最后成功写入不符</span>'}
    </h2>
    <div class="meta">更新时间 ${fmtTime(rec.updatedAt)} · 配置指纹 <span class="mono">${esc(o.currentSummary.fingerprint)}</span>
      · 最后成功指纹 <span class="mono">${esc(o.lastAcceptedFingerprint || o.currentSummary.fingerprint)}</span></div>
    <div class="pill-row">${params}</div>
    <div style="height:14px"></div>
    <table>
      <thead><tr><th>裁决编号</th><th>时间戳</th><th>来源终端</th><th class="num">提交版本</th>
        <th class="num">当时存储版本</th><th>裁决结论</th><th class="num">生效版本</th>
        <th>审计号</th><th>决策依据</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="9" class="muted">暂无更新记录</td></tr>'}</tbody>
    </table>
  </div>`;
}

function renderAudits(audits) {
  if (!audits.length) {
    document.getElementById("audits").innerHTML = '<span class="muted">暂无冲突审计条目。</span>';
    return;
  }
  const rows = audits.map(a => `<tr>
    <td class="mono">${esc(a.auditId || a.decisionId)}</td>
    <td class="mono">${esc(a.objectId)}</td>
    <td>${esc(a.terminalId)}</td>
    <td class="num">v${a.submittedVersion}</td>
    <td class="num">v${a.currentVersionAtDecision}</td>
    <td>${fmtTime(a.timestamp)}</td>
    <td class="muted">${esc(a.reason || "")}</td>
  </tr>`).join("");
  document.getElementById("audits").innerHTML = `<table>
    <thead><tr><th>审计号</th><th>对象标识</th><th>来源终端</th><th class="num">提交版本</th>
      <th class="num">冲突时当前版本</th><th>时间戳</th><th>说明</th></tr></thead>
    <tbody>${rows}</tbody></table>`;
}

async function loadAll() {
  try {
    const [diagRes, auditRes] = await Promise.all([
      fetch("/api/diagnostics", {cache:"no-store"}),
      fetch("/api/audits", {cache:"no-store"})]);
    const diag = await diagRes.json();
    const auditBody = await auditRes.json();
    renderBanner(diag);
    document.getElementById("objects").innerHTML = (diag.objects || []).map(renderObject).join("");
    renderAudits(auditBody.audits || []);
  } catch (e) {
    document.getElementById("globalBanner").className = "banner bad";
    document.getElementById("globalBanner").textContent = "诊断数据加载失败：" + e;
  }
}
function toggleAuto() {
  const btn = document.getElementById("autoBtn");
  if (autoTimer) { clearInterval(autoTimer); autoTimer = null; btn.textContent = "自动刷新：关"; }
  else { autoTimer = setInterval(loadAll, 3000); btn.textContent = "自动刷新：开（3s）"; }
}
loadAll();
</script>
</body>
</html>
"""

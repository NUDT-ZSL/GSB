from __future__ import annotations

import json
import os
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory

from .config import clone_config
from .service import RestorationService
from .verification import verify_latest


INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>陶壶修复记录台</title>
  <style>
    :root { color-scheme: dark; --bg:#10161a; --panel:#182126; --line:#314047; --ink:#e9ece5; --muted:#9badaf; --accent:#dc8743; --ok:#79b58d; --bad:#d47768; }
    * { box-sizing:border-box; }
    body { margin:0; font:14px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; background:radial-gradient(circle at 20% 0%,#1b2a2f,#0d1215 55%); color:var(--ink); }
    header { padding:24px 28px 10px; display:flex; justify-content:space-between; gap:20px; align-items:flex-end; border-bottom:1px solid var(--line); }
    h1 { margin:0; font-size:22px; letter-spacing:.04em; font-weight:600; }
    h2 { margin:0 0 12px; font-size:14px; color:var(--muted); font-weight:600; letter-spacing:.08em; text-transform:uppercase; }
    main { padding:22px 28px 40px; display:grid; gap:18px; grid-template-columns:repeat(12,1fr); }
    section { background:linear-gradient(180deg,rgba(32,45,51,.9),rgba(20,28,32,.92)); border:1px solid var(--line); border-radius:10px; padding:18px; box-shadow:0 12px 34px rgba(0,0,0,.2); }
    .wide { grid-column:span 12; }
    .half { grid-column:span 6; }
    .third { grid-column:span 4; }
    .status { display:inline-flex; align-items:center; gap:8px; color:var(--muted); }
    .dot { width:8px; height:8px; border-radius:99px; background:var(--accent); box-shadow:0 0 12px var(--accent); }
    .ok { color:var(--ok); } .bad { color:var(--bad); }
    table { width:100%; border-collapse:collapse; }
    th,td { text-align:left; padding:8px 7px; border-bottom:1px solid rgba(75,96,104,.35); vertical-align:top; }
    th { color:var(--muted); font-weight:500; font-size:12px; }
    td.num { text-align:right; font-variant-numeric:tabular-nums; }
    .renders { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }
    figure { margin:0; background:#0c1114; border:1px solid var(--line); border-radius:8px; overflow:hidden; }
    figure img { width:100%; display:block; aspect-ratio:1/1; object-fit:cover; }
    figcaption { padding:7px 9px; color:var(--muted); font-size:11px; display:flex; justify-content:space-between; gap:8px; }
    button,select,input { background:#10181c; color:var(--ink); border:1px solid var(--line); border-radius:6px; padding:8px 11px; font:inherit; }
    button { cursor:pointer; transition:.16s border-color,.16s background; }
    button:hover { border-color:var(--accent); background:#172329; }
    button.primary { background:#9a572a; border-color:#cf8046; }
    .controls { display:flex; flex-wrap:wrap; gap:9px; align-items:center; }
    pre { margin:0; max-height:260px; overflow:auto; color:#b9c6c2; white-space:pre-wrap; word-break:break-word; }
    .muted { color:var(--muted); }
    .pill { display:inline-block; border:1px solid var(--line); border-radius:99px; padding:2px 8px; color:var(--muted); margin:0 4px 4px 0; }
    @media (max-width:900px) { main{grid-template-columns:1fr;padding:16px} .half,.third{grid-column:span 1} header{padding:18px 16px} .renders{grid-template-columns:repeat(2,1fr)} }
  </style>
</head>
<body>
<header>
  <div><h1>陶壶修复记录台</h1><div class="muted">确定性扫描 · 对称补片 · 法线约束 · 分层位移 · SQLite 快照</div></div>
  <div class="status"><span class="dot"></span><span id="statusText">正在读取状态…</span></div>
</header>
<main>
  <section class="wide">
    <h2>修复摘要</h2>
    <div id="summary"></div>
  </section>
  <section class="wide">
    <h2>存档渲染与过渡带标记</h2>
    <div class="renders" id="renders"></div>
  </section>
  <section class="half">
    <h2>操作</h2>
    <div class="controls">
      <button class="primary" onclick="runVerify()">运行验收核对</button>
      <button onclick="recoverState()">恢复到已发布状态</button>
      <button onclick="stageEdit()">暂存分辨率调整</button>
      <button onclick="publishStaged()">发布暂存编辑</button>
    </div>
    <p class="muted">暂存编辑只写入工作区；恢复操作只读取最后一次已发布快照。</p>
    <pre id="operationResult">就绪。</pre>
  </section>
  <section class="half">
    <h2>最近重算记录</h2>
    <pre id="history">无。</pre>
  </section>
</main>
<script>
const fmt = (v, n=6) => (typeof v === 'number' ? v.toFixed(n) : String(v ?? '—'));
async function api(path, options={}) {
  const response = await fetch(path, {headers:{'Content-Type':'application/json'}, ...options});
  const text = await response.text();
  let value; try { value = JSON.parse(text); } catch { value = text; }
  if (!response.ok) throw new Error(value.error || text);
  return value;
}
async function load() {
  try {
    const state = await api('/api/state');
    document.getElementById('statusText').textContent = state.snapshot_id ? `已发布 ${state.snapshot_id}` : '尚未发布';
    const summary = state.summary;
    if (!summary) { document.getElementById('summary').innerHTML = '<p class="muted">尚无快照。</p>'; return; }
    const rows = summary.regions.map(r => `<tr>
      <td>${r.region_id}<br><span class="muted">${r.region_kind}</span></td>
      <td><span class="pill">${r.patch_source_label}</span><br><span class="muted">${r.displacement_operation_sequence.join(' → ')}</span></td>
      <td class="num">${fmt(r.stitch_max_normal_angle_deg,4)}°</td>
      <td class="num">${fmt(r.displacement_final_range[0])} … ${fmt(r.displacement_final_range[1])}</td>
      <td class="num">${r.continuity_over_threshold_count}</td>
      <td>${r.render_views.map(v => `<span class="pill">${v.split('/').pop()}</span>`).join('')}</td>
    </tr>`).join('');
    document.getElementById('summary').innerHTML = `<table><thead><tr><th>区域</th><th>来源 / 操作序列</th><th>最大法线夹角</th><th>位移范围</th><th>连续性问题</th><th>渲染视图</th></tr></thead><tbody>${rows}</tbody></table>
      <p class="muted">水密: <span class="ok">${summary.mesh.watertight_after_stitch}</span> · 边界边: ${summary.global_stitch.boundary_edge_count} · 过渡带顶点: ${summary.global_stitch.inserted_transition_vertex_count} · 诊断超限: ${summary.global_diagnostics.over_threshold_count} · 报告冲突: ${summary.global_diagnostics.report_conflict_count}</p>`;
    const renders = summary.renders.map(r => `<figure><img src="/api/artifact/${r.image_file}" alt="${r.view_id}"><figcaption><span>${r.view_id}</span><span>${r.visible_regions.join(', ') || '原始区域'}</span></figcaption></figure>`).join('');
    document.getElementById('renders').innerHTML = renders;
    const history = state.recompute_history || [];
    document.getElementById('history').textContent = history.length ? history.map(h => `${h.event_id} ${h.kind}\n  区域 ${JSON.stringify(h.affected_regions)} 复用 ${JSON.stringify(h.reused_regions)}\n  视角 ${JSON.stringify(h.affected_views)} 复用 ${JSON.stringify(h.reused_views)}\n  位移误差 ${h.max_displacement_delta} / 法线误差 ${h.max_normal_delta} · ${h.verification_passed ? '通过' : '未通过'}`).join('\n\n') : '无增量重算记录。';
  } catch (error) { document.getElementById('statusText').textContent = String(error); }
}
async function runVerify() {
  try { const out = await api('/api/verify'); document.getElementById('operationResult').textContent = JSON.stringify(out, null, 2); load(); }
  catch (error) { document.getElementById('operationResult').textContent = String(error); }
}
async function recoverState() {
  try { const out = await api('/api/recover', {method:'POST', body:'{}'}); document.getElementById('operationResult').textContent = JSON.stringify({snapshot_id:out.snapshot.snapshot_id, status:out.recovery_status}, null, 2); load(); }
  catch (error) { document.getElementById('operationResult').textContent = String(error); }
}
async function stageEdit() {
  try { const out = await api('/api/stage', {method:'POST', body:JSON.stringify({kind:'displacement_resolution', region_id:'belly_spall', operation_id:'belly-op-02', resolution:256})}); document.getElementById('operationResult').textContent = JSON.stringify(out, null, 2); load(); }
  catch (error) { document.getElementById('operationResult').textContent = String(error); }
}
async function publishStaged() {
  try { const out = await api('/api/publish', {method:'POST', body:'{}'}); document.getElementById('operationResult').textContent = JSON.stringify(out.local_full_verification || out, null, 2); load(); }
  catch (error) { document.getElementById('operationResult').textContent = String(error); }
}
load();
</script>
</body>
</html>
"""


def _json_error(message: str, status: int = 400) -> tuple[Response, int]:
    return jsonify({"error": message, "status": status}), status


def create_app(
    *,
    sample_dir: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    service: RestorationService | None = None,
    auto_bootstrap: bool = False,
) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
    artifacts = Path(artifacts_dir or os.environ.get("CERAMIC_ARTIFACTS", "artifacts"))
    sample = Path(sample_dir or os.environ.get("CERAMIC_SAMPLE", artifacts / "sample"))
    database = Path(db_path or os.environ.get("CERAMIC_DB", artifacts / "restoration.db"))
    app.config["CERAMIC_SERVICE"] = service or RestorationService(
        sample_dir=sample,
        artifacts_dir=artifacts,
        db_path=database,
    )
    app.config["AUTO_BOOTSTRAP"] = auto_bootstrap

    def get_service() -> RestorationService:
        runtime: RestorationService = app.config["CERAMIC_SERVICE"]
        if not runtime.started:
            runtime.bootstrap()
        return runtime

    if auto_bootstrap:
        get_service()

    @app.get("/")
    def index():
        return Response(INDEX_HTML, mimetype="text/html")

    @app.get("/api/health")
    def health():
        return jsonify(
            {
                "status": "ok",
                "format": "ceramic-restoration-demo-v1",
                "sample_dir": str(sample),
                "artifacts_dir": str(artifacts),
                "db_path": str(database),
            }
        )

    @app.get("/api/state")
    def state():
        return jsonify(get_service().state())

    @app.get("/api/summary")
    def summary():
        service = get_service()
        payload = service.repository.published_payload()
        if payload is None:
            return _json_error("no published snapshot", 404)
        return jsonify(payload["snapshot"]["summary"])

    @app.get("/api/holes")
    def holes():
        service = get_service()
        if service.last_core is None:
            return _json_error("service has no core state", 409)
        return jsonify({"holes": [hole.to_dict() for hole in service.last_core.holes]})

    @app.get("/api/patch-candidates")
    def patch_candidates():
        service = get_service()
        if service.last_core is None:
            return _json_error("service has no core state", 409)
        return jsonify(
            {
                "candidate_count": len(service.last_core.candidate_records),
                "candidates": service.last_core.candidate_records,
            }
        )

    @app.get("/api/stitch-report")
    def stitch_report():
        service = get_service()
        if service.last_core is None:
            return _json_error("service has no core state", 409)
        return jsonify(service.last_core.stitched.edge_report_document())

    @app.get("/api/displacement")
    def displacement():
        service = get_service()
        if service.last_core is None:
            return _json_error("service has no core state", 409)
        return jsonify(
            {
                "regions": service.last_core.displacement.region_records(),
                "metadata": service.last_core.displacement.metadata,
            }
        )

    @app.get("/api/diagnostics")
    def diagnostics():
        service = get_service()
        if service.last_core is None:
            return _json_error("service has no core state", 409)
        return jsonify(service.last_core.diagnostics.document())

    @app.get("/api/renders")
    def renders():
        service = get_service()
        return jsonify({"renders": service.last_render_records})

    @app.get("/api/history")
    def history():
        return jsonify({"recompute_history": get_service().recompute_history})

    @app.get("/api/artifact/<path:relative_path>")
    def artifact(relative_path: str):
        service = get_service()
        if service.last_run_dir is None:
            return _json_error("no active run", 404)
        base = Path(service.last_run_dir).resolve()
        target = (base / relative_path).resolve()
        if base not in target.parents and target != base:
            return _json_error("invalid artifact path", 403)
        if not target.exists() or not target.is_file():
            return _json_error("artifact not found", 404)
        return send_from_directory(base, relative_path)

    def _payload() -> dict:
        if request.is_json:
            value = request.get_json(silent=True)
            return value if isinstance(value, dict) else {}
        if request.data:
            try:
                value = json.loads(request.data.decode("utf-8"))
                return value if isinstance(value, dict) else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return {}
        return {}

    @app.post("/api/stage")
    def stage():
        try:
            body = _payload()
            change = body.get("change") or body.get("changes") or body
            return jsonify(get_service().stage_edit(change))
        except Exception as exc:  # noqa: BLE001 - API boundary
            return _json_error(str(exc), 422)

    @app.post("/api/publish")
    def publish():
        try:
            body = _payload()
            service = get_service()
            if service.staged_edits:
                return jsonify(
                    service.publish_working(label=body.get("label", "publish staged edits"))
                )
            if body.get("changes"):
                return jsonify(
                    service.incremental_recompute(
                        body["changes"],
                        label=body.get("label", "publish requested changes"),
                    )
                )
            return _json_error("no staged edits or changes to publish", 409)
        except Exception as exc:  # noqa: BLE001
            return _json_error(str(exc), 422)

    @app.post("/api/recompute")
    def recompute():
        try:
            body = _payload()
            changes = body.get("changes", body.get("change"))
            if changes is None:
                return _json_error("request requires changes", 422)
            return jsonify(
                get_service().incremental_recompute(
                    changes,
                    label=body.get("label", "incremental restoration recompute"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            return _json_error(str(exc), 422)

    @app.post("/api/recover")
    def recover():
        try:
            return jsonify(get_service().recover())
        except Exception as exc:  # noqa: BLE001
            return _json_error(str(exc), 409)

    @app.post("/api/full-recompute")
    def full_recompute():
        try:
            body = _payload()
            service = get_service()
            config = body.get("config") or clone_config(service.last_config)
            return jsonify(
                service.full_recompute_and_publish(
                    config,
                    label=body.get("label", "full restoration recompute"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            return _json_error(str(exc), 422)

    @app.get("/api/verify")
    def verify():
        try:
            return jsonify(verify_latest(get_service()))
        except Exception as exc:  # noqa: BLE001
            return _json_error(str(exc), 500)

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return _json_error("endpoint not found", 404)
        return Response(INDEX_HTML, mimetype="text/html")

    return app

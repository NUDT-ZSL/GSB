"""业务要求 8：占用诊断视图（Flask），支持按节点与时段筛选并导出结构化 JSON。"""
from __future__ import annotations

import json

from flask import Flask, jsonify, render_template_string, request

from .catalog import load_catalog
from .engine import load_and_run, run_incremental

PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>GSB 占用诊断</title>
<style>
body{font-family:system-ui,sans-serif;margin:24px;color:#222}
table{border-collapse:collapse;margin:12px 0;font-size:13px}
td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}
th{background:#f0f0f0}.flag{color:#b00;font-weight:600}
form{margin:12px 0}input{padding:4px}
h2{margin-top:28px}
</style></head><body>
<h1>媒体节点占用诊断视图</h1>
<form method="get" action="/">
节点: <input name="node_id" value="{{ node_id or '' }}" placeholder="全部">
窗口: <input name="window_id" value="{{ window_id or '' }}" placeholder="全部">
<button type="submit">筛选</button>
<a href="/api/result">导出 JSON</a></form>
{% if errors %}<h2>装载错误</h2><ul>{% for e in errors %}
<li>{{ e.path }} [{{ e.kind }}] {{ e.message }}</li>{% endfor %}</ul>{% endif %}
{% for w in windows %}
<h2>窗口 {{ w.window.window_id }} [{{ w.window.start }}, {{ w.window.end }})
链路带宽 {{ w.window.available_bandwidth_kbps }} kbps，剩余 {{ w.link_remaining_kbps }} kbps</h2>
<h3>占用账目</h3>
<table><tr><th>节点</th><th>已匹配会话</th><th>并发</th><th>占用带宽</th>
<th>剩余并发</th><th>剩余带宽</th><th>标记</th></tr>
{% for row in w.ledger %}<tr>
<td>{{ row.node_id }}</td><td>{{ row.matched_sessions|join(', ') }}</td>
<td>{{ row.session_count }}/{{ row.max_sessions }}</td>
<td>{{ row.used_bandwidth_kbps }}/{{ row.uplink_bandwidth_kbps }}</td>
<td>{{ row.remaining_sessions }}</td><td>{{ row.remaining_bandwidth_kbps }}</td>
<td class="flag">{{ row.flags|join(', ') }}</td></tr>{% endfor %}</table>
<h3>回退记录</h3>
{% if w.fallbacks %}<table><tr><th>会话</th><th>原节点</th><th>新节点</th>
<th>触发约束</th><th>额外跳数</th></tr>
{% for f in w.fallbacks %}<tr><td>{{ f.session_id }}</td><td>{{ f.from_node }}</td>
<td>{{ f.to_node }}</td><td>{{ f.trigger_constraints|join(', ') }}</td>
<td>{{ f.extra_hops }}</td></tr>{% endfor %}</table>{% else %}<p>无</p>{% endif %}
<h3>不可匹配</h3>
{% if w.unmatched %}<table><tr><th>会话</th><th>原因</th><th>缺失条件</th>
<th>最接近节点差量</th></tr>
{% for u in w.unmatched %}<tr><td>{{ u.session_id }}</td><td>{{ u.reason }}</td>
<td><code>{{ u.missing_condition|tojson }}</code></td>
<td><code>{{ u.closest_node|tojson }}</code></td></tr>{% endfor %}</table>
{% else %}<p>无</p>{% endif %}
{% endfor %}
</body></html>"""


def _filter(result, node_id, window_id):
    windows = []
    for w in result["windows"]:
        if window_id and w["window"]["window_id"] != window_id:
            continue
        if node_id:
            w = dict(w)
            w["ledger"] = [r for r in w["ledger"] if r["node_id"] == node_id]
            w["matches"] = [m for m in w["matches"] if m["node_id"] == node_id]
            w["fallbacks"] = [f for f in w["fallbacks"]
                              if f["from_node"] == node_id or f["to_node"] == node_id]
        windows.append(w)
    return windows


def create_app(data_dir):
    app = Flask(__name__)

    @app.get("/")
    def index():
        result = load_and_run(data_dir)
        node_id = request.args.get("node_id") or None
        window_id = request.args.get("window_id") or None
        return render_template_string(
            PAGE, windows=_filter(result, node_id, window_id),
            errors=result["load_errors"], node_id=node_id, window_id=window_id)

    @app.get("/api/result")
    def api_result():
        result = load_and_run(data_dir)
        node_id = request.args.get("node_id")
        window_id = request.args.get("window_id")
        if node_id or window_id:
            result = dict(result)
            result["windows"] = _filter(result, node_id, window_id)
        return jsonify(result)

    @app.get("/api/occupancy")
    def api_occupancy():
        result = load_and_run(data_dir)
        rows = []
        for w in _filter(result, request.args.get("node_id"),
                         request.args.get("window_id")):
            rows.extend(w["ledger"])
        return jsonify({"occupancy": rows})

    @app.get("/api/fallbacks")
    def api_fallbacks():
        result = load_and_run(data_dir)
        return jsonify({"fallbacks": [f for w in result["windows"]
                                      for f in w["fallbacks"]]})

    @app.get("/api/unmatched")
    def api_unmatched():
        result = load_and_run(data_dir)
        return jsonify({"unmatched": [u for w in result["windows"]
                                      for u in w["unmatched"]]})

    @app.post("/api/recompute")
    def api_recompute():
        changes = request.get_json(force=True) or {}
        catalog, errors, _ = load_catalog(data_dir)
        out = run_incremental(catalog,
                              changes.get("sessions", []),
                              changes.get("nodes", []))
        out["load_errors"] = errors
        out.pop("full_result", None)
        return app.response_class(
            json.dumps(out, ensure_ascii=False, default=str),
            mimetype="application/json")

    return app

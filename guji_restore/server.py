"""需求 8：基于 http.server 的复核接口与页面。

按页或按缺损匹配对切换查看顺序依据与匹配证据；
切换对象时校验批次版本标识一致；缺页或版本不符返回带业务错误码的结构化响应。
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import storage

ERR_VERSION = "BATCH_VERSION_MISMATCH"
ERR_PAGE = "PAGE_NOT_FOUND"
ERR_DEFECT = "DEFECT_NOT_FOUND"
ERR_BATCH_EMPTY = "BATCH_NOT_FOUND"

INDEX_HTML = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><title>古籍修复复核</title>
<style>body{font-family:monospace;margin:2em}pre{background:#f4f4f4;padding:1em}
select,button{font-size:1em;margin:.3em}</style></head>
<body><h2>古籍散页修复复核</h2>
<div>批次版本: <select id="batch"></select>
对象: <select id="kind"><option value="page">按页</option>
<option value="defect">按缺损匹配对</option></select>
<select id="target"></select>
<button onclick="load_()">查看</button></div>
<pre id="out">请选择对象</pre>
<script>
async function init(){
  const r = await fetch('/api/batches'); const d = await r.json();
  const b = document.getElementById('batch');
  d.batches.forEach(v=>{const o=document.createElement('option');o.value=v;o.text=v;b.add(o);});
  await refreshTargets();
}
async function refreshTargets(){
  const v = document.getElementById('batch').value;
  const kind = document.getElementById('kind').value;
  const r = await fetch('/api/'+(kind==='page'?'chain':'defects')+'?batch='+v);
  const d = await r.json();
  const t = document.getElementById('target'); t.innerHTML='';
  const ids = kind==='page' ? d.pages.map(p=>p.page_id)
                            : d.pairs.map(p=>p.pair_id);
  ids.forEach(i=>{const o=document.createElement('option');o.value=i;o.text=i;t.add(o);});
}
async function load_(){
  const v = document.getElementById('batch').value;
  const kind = document.getElementById('kind').value;
  const id = document.getElementById('target').value;
  const r = await fetch('/api/'+kind+'/'+id+'?batch='+v);
  document.getElementById('out').textContent =
    JSON.stringify(await r.json(), null, 2);
}
document.getElementById('kind').onchange = refreshTargets;
document.getElementById('batch').onchange = refreshTargets;
init();
</script></body></html>"""


def _err(code, message, http=404):
    return http, {"ok": False, "error": {"code": code, "message": message}}


def make_handler(db_path):
    class Handler(BaseHTTPRequestHandler):
        def _json(self, http, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(http)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _html(self, text):
            body = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_version(self, conn, query):
            want = parse_qs(query).get("batch", [None])[0]
            version, _ = storage.current_version(conn)
            if version is None:
                return None, _err(ERR_BATCH_EMPTY, "数据库中无任何批次结论", 409)
            if want != version:
                return None, _err(ERR_VERSION,
                                  "请求批次 %s 与当前批次 %s 不一致" % (want, version), 409)
            return version, None

        def do_GET(self):
            parsed = urlparse(self.path)
            path, query = parsed.path, parsed.query
            conn = storage.connect(db_path)
            try:
                if path == "/":
                    return self._html(INDEX_HTML)
                if path == "/api/batches":
                    rows = conn.execute(
                        "SELECT version FROM batches ORDER BY seq DESC").fetchall()
                    return self._json(200, {"ok": True, "batches": [r["version"] for r in rows]})

                version, err = self._check_version(conn, query)
                if err:
                    return self._json(*err)

                if path == "/api/chain":
                    rows = conn.execute(
                        "SELECT page_id,status,position,edge_cost_in,edge_fit_mm,"
                        "orientation,orientation_evidence FROM pages"
                        " WHERE version=? ORDER BY position", (version,)).fetchall()
                    return self._json(200, {"ok": True, "batch": version,
                                            "pages": [dict(r) for r in rows]})

                if path == "/api/defects":
                    rows = conn.execute(
                        "SELECT * FROM defect_pairs WHERE version=? ORDER BY rank",
                        (version,)).fetchall()
                    return self._json(200, {"ok": True, "batch": version,
                                            "pairs": [dict(r) for r in rows]})

                if path.startswith("/api/page/"):
                    page_id = path.rsplit("/", 1)[-1]
                    row = conn.execute(
                        "SELECT * FROM pages WHERE version=? AND page_id=?",
                        (version, page_id)).fetchone()
                    if row is None:
                        return self._json(*_err(ERR_PAGE, "页 %s 不存在或缺页" % page_id))
                    page = dict(row)
                    pos = page["position"]
                    frag = conn.execute(
                        "SELECT page_id,position,edge_cost_in,edge_fit_mm,status"
                        " FROM pages WHERE version=? AND position BETWEEN ? AND ?"
                        " ORDER BY position",
                        (version, (pos or 0) - 1, (pos or 0) + 1)).fetchall()
                    conf = conn.execute(
                        "SELECT neighbor_id,source_type,detail FROM conflicts"
                        " WHERE version=? AND page_id=?", (version, page_id)).fetchall()
                    ev = conn.execute(
                        "SELECT seq,evidence_json FROM evidence WHERE version=?"
                        " AND subject_type='page' AND subject_id=? ORDER BY seq",
                        (version, page_id)).fetchall()
                    return self._json(200, {
                        "ok": True, "batch": version, "page": page,
                        "chain_fragment": [dict(r) for r in frag],
                        "conflicts": [dict(r) for r in conf],
                        "evidence": [json.loads(r["evidence_json"]) for r in ev]})

                if path.startswith("/api/defect/"):
                    pair_id = path.rsplit("/", 1)[-1]
                    row = conn.execute(
                        "SELECT * FROM defect_pairs WHERE version=? AND pair_id=?",
                        (version, pair_id)).fetchone()
                    if row is None:
                        return self._json(*_err(ERR_DEFECT,
                                                "缺损匹配对 %s 不存在" % pair_id))
                    pair = dict(row)
                    ev = conn.execute(
                        "SELECT evidence_json FROM evidence WHERE version=?"
                        " AND subject_type='defect_pair' AND subject_id=?",
                        (version, pair_id)).fetchall()
                    alts = {}
                    for cid in (pair["contour_a"], pair["contour_b"]):
                        r = conn.execute(
                            "SELECT evidence_json FROM evidence WHERE version=?"
                            " AND subject_type='contour' AND subject_id=?",
                            (version, cid)).fetchone()
                        if r:
                            alts[cid] = json.loads(r["evidence_json"])
                    return self._json(200, {
                        "ok": True, "batch": version, "pair": pair,
                        "tier": pair["tier"],
                        "evidence": [json.loads(r["evidence_json"]) for r in ev],
                        "contour_alternates": alts})

                return self._json(*_err("NOT_FOUND", "未知路径: " + path))
            finally:
                conn.close()

        def log_message(self, *args):
            pass

    return Handler


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8000):
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print("复核接口: http://%s:%d/ (数据库 %s)" % (host, port, db_path))
    server.serve_forever()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="restore.db")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    serve(args.db, args.host, args.port)

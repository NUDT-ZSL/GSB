"""Local interactive diagnostics view served with the Python standard library."""

from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .batch import load_manifest, run_batch
from .imageio import read_json


def _diagnostic_html() -> str:
    return """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ParkPhoto 诊断工作台</title>
<style>
:root{color-scheme:dark;--bg:#0e1117;--panel:#161b24;--line:#283142;--text:#e7edf7;--muted:#8e9bb0;--accent:#42d6c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 system-ui,sans-serif}
header{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:18px;align-items:flex-end}
h1{font-size:20px;margin:0}small{color:var(--muted)}
.wrap{display:grid;grid-template-columns:330px 1fr;min-height:calc(100vh - 76px)}
aside{padding:18px;border-right:1px solid var(--line);background:var(--panel)}
main{padding:18px;overflow:auto}.grid{display:grid;grid-template-columns:repeat(2,minmax(280px,1fr));gap:14px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px}
.card h2{font-size:13px;color:var(--muted);margin:0 0 8px;font-weight:600}
img{width:100%;display:block;border-radius:6px;background:#05070a;min-height:80px}
label{display:block;color:var(--muted);margin:9px 0 4px;font-size:12px}
select,input,button{width:100%;padding:8px 9px;border-radius:7px;border:1px solid var(--line);background:#0f141c;color:var(--text)}
button{background:var(--accent);color:#041210;font-weight:700;border:0;cursor:pointer;margin-top:12px}
button:disabled{opacity:.55;cursor:wait}
.row{display:grid;grid-template-columns:1fr 1fr;gap:8px}
pre{white-space:pre-wrap;background:#0a0e14;border:1px solid var(--line);padding:10px;border-radius:8px;max-height:300px;overflow:auto}
.badge{color:var(--accent)}.muted{color:var(--muted)}
</style>
</head>
<body>
<header><div><h1>ParkPhoto 诊断工作台</h1><small>参数覆盖会触发增量重算；视图直接读取批处理输出文件。</small></div><small id="runInfo">就绪</small></header>
<div class="wrap">
<aside>
  <label>图像分组</label><select id="group"></select>
  <label>图像</label><select id="image"></select>
  <h3 style="font-size:14px;margin:18px 0 4px">参数覆盖</h3>
  <div class="row">
    <div><label>semi_threshold</label><input id="semi_threshold" type="number" step="0.01" min="0.01" max="0.99"></div>
    <div><label>fg_threshold</label><input id="fg_threshold" type="number" step="0.01" min="0.01" max="0.99"></div>
  </div>
  <div class="row">
    <div><label>splash_alpha_boost</label><input id="splash_alpha_boost" type="number" step="0.01" min="0.2" max="3"></div>
    <div><label>hair_alpha_boost</label><input id="hair_alpha_boost" type="number" step="0.01" min="0.2" max="3"></div>
  </div>
  <div class="row">
    <div><label>residue_suppression</label><input id="residue_suppression" type="number" step="0.01" min="0" max="1"></div>
    <div><label>completion_blend</label><input id="completion_blend" type="number" step="0.01" min="0" max="1"></div>
  </div>
  <button id="run">增量重算</button>
  <p class="muted">覆盖仅写入运行状态；原始真值文件通过 SHA-256 指纹保护，不会被修改。</p>
  <pre id="summary">尚未运行。</pre>
</aside>
<main>
  <div class="grid" id="grid">
    <div class="card"><h2>原图</h2><img id="img-source"></div>
    <div class="card"><h2>半透明掩码 + 透射估计</h2><img id="img-semi"></div>
    <div class="card"><h2>前景透明度</h2><img id="img-alpha"></div>
    <div class="card"><h2>补全主体</h2><img id="img-completion"></div>
    <div class="card"><h2>成品图</h2><img id="img-composite"></div>
    <div class="card"><h2>前景掩码</h2><img id="img-foreground"></div>
  </div>
</main>
</div>
<script>
const state = {data:null, version:Date.now()};
const params = ["semi_threshold","fg_threshold","splash_alpha_boost","hair_alpha_boost","residue_suppression","completion_blend"];
function el(id){return document.getElementById(id)}
function bust(path){return `/files/${path}?v=${state.version}`}
async function loadState(){
  const res = await fetch('/api/state',{cache:'no-store'});
  state.data = await res.json();
  const g = el('group'); g.innerHTML = '';
  for (const name of state.data.groups){ const o=document.createElement('option'); o.value=o.textContent=name; g.appendChild(o); }
  if (state.data.selected_groups && state.data.selected_groups.length){ g.value = state.data.selected_groups[0]; }
  prefillParams();
  fillImages();
}
function prefillParams(){
  const groupParams=(state.data.group_effective_parameters||{})[el('group').value]||{};
  for(const key of params){if(groupParams[key]!==undefined)el(key).value=groupParams[key]}
}
function fillImages(){
  const group = el('group').value;
  const ids = state.data.images.filter(x=>x.group===group).map(x=>x.id);
  const s=el('image'); s.innerHTML='';
  for(const id of ids){const o=document.createElement('option');o.value=o.textContent=id;s.appendChild(o)}
  if(ids.length) s.value=ids[0];
  render();
}
function render(){
  const id=el('image').value; if(!id)return;
  el('img-source').src=bust(`images/${id}.png`);
  el('img-semi').src=bust(`transmission/${id}_estimate.png`);
  el('img-alpha').src=bust(`alpha/${id}_foreground.png`);
  el('img-completion').src=bust(`completion/${id}_subject.png`);
  el('img-composite').src=bust(`composite/${id}.png`);
  el('img-foreground').src=bust(`masks/${id}_foreground.png`);
}
el('group').addEventListener('change',()=>{prefillParams();fillImages()});
el('image').addEventListener('change',render);
el('run').addEventListener('click',async()=>{
  const button=el('run');button.disabled=true;el('runInfo').textContent='重算中…';
  try{
    const overrides={};
    for(const key of params){const raw=el(key).value.trim();if(raw==='')continue;const value=Number(raw);if(Number.isFinite(value))overrides[key]=value}
    const body={groups:[el('group').value],overrides};
    const res=await fetch('/api/run',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});
    const data=await res.json();
    if(!res.ok) throw new Error(data.error||res.statusText);
    state.version=Date.now();
    el('summary').textContent=JSON.stringify(data,null,2);
    el('runInfo').textContent=`affected ${data.affected_image_ids.length} · pixel=${data.verification.pixel_exact}`;
    render();
  }catch(err){el('summary').textContent=String(err);el('runInfo').textContent='失败'}
  finally{button.disabled=false}
});
loadState().catch(err=>{el('summary').textContent=String(err)});
</script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    server_version = "ParkPhotoDiagnostics/1.0"

    def _send_json(self, payload: Any, status: int = 200) -> None:
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        payload = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802 - stdlib protocol name
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            payload = _diagnostic_html().encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path == "/api/state":
            self._send_json(self.server.state_payload())  # type: ignore[attr-defined]
            return
        if parsed.path.startswith("/files/"):
            relative = parsed.path[len("/files/") :]
            output_root = self.server.output_dir  # type: ignore[attr-defined]
            target = (output_root / relative).resolve()
            try:
                target.relative_to(output_root.resolve())
            except ValueError:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self._send_file(target)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802 - stdlib protocol name
        parsed = urlparse(self.path)
        if parsed.path != "/api/run":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2 * 1024 * 1024:
                raise ValueError("invalid request body size")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            groups = payload.get("groups") or None
            overrides = payload.get("overrides") or {}
            with self.server.run_lock:  # type: ignore[attr-defined]
                summary = run_batch(
                    self.server.dataset_dir,  # type: ignore[attr-defined]
                    self.server.output_dir,  # type: ignore[attr-defined]
                    groups=groups,
                    overrides=overrides,
                    incremental=True,
                    verify_full=True,
                )
            response = {
                "run_id": summary["run_id"],
                "affected_image_ids": summary["affected_image_ids"],
                "affected_intervals": summary["affected_intervals"],
                "verification": summary.get("verification", {}),
                "inspection": summary.get("inspection", {}),
            }
            self._send_json(response)
        except Exception as error:  # surface parameter errors in the view
            self._send_json({"error": str(error)}, status=400)

    def log_message(self, format: str, *args: Any) -> None:
        print(
            f"[diagnostics] {self.address_string()} - {format % args}",
            flush=True,
        )


def serve_diagnostics(
    dataset_dir: str | Path,
    output_dir: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    dataset_root, manifest = load_manifest(dataset_dir)
    output_root = Path(output_dir)
    state_path = output_root / "state.json"
    if not state_path.exists():
        raise FileNotFoundError(
            f"{state_path} is missing; run the batch pipeline before starting diagnostics"
        )

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def __init__(self, address: tuple[str, int]):
            super().__init__(address, _Handler)
            self.dataset_dir = dataset_root
            self.output_dir = output_root
            self.manifest = manifest
            self.run_lock = threading.Lock()

        def state_payload(self) -> dict[str, Any]:
            state = read_json(state_path)
            groups = list(manifest["groups"].keys())
            return {
                "schema": "parkphoto-diagnostics-v1",
                "groups": groups,
                "selected_groups": state.get("selected_groups", groups),
                "images": [
                    {
                        "id": image["id"],
                        "group": image["group"],
                        "global_index": image["global_index"],
                    }
                    for image in manifest["images"]
                ],
                "group_effective_parameters": state.get(
                    "group_effective_parameters", {}
                ),
                "last_run": state.get("last_run", {}),
            }

    server = Server((host, int(port)))
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print(f"ParkPhoto diagnostics: {url}", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping diagnostics server.")
    finally:
        server.server_close()


__all__ = ["serve_diagnostics"]

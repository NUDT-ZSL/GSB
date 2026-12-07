"""本地 Flask 服务：仅监听本机，不连接真实 DNS 或后端。"""

from __future__ import annotations

import os

from flask import Flask, jsonify, request

from .models import ProjectError
from .service import create_sample_project, slice_run, submit_and_run
from .storage import AuditStore


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    db_path = db_path or os.environ.get("CUTOVER_DB", "instance/cutover_audit.db")
    app.config["CUTOVER_DB"] = db_path

    def store() -> AuditStore:
        return AuditStore(app.config["CUTOVER_DB"])

    @app.errorhandler(ProjectError)
    def handle_project_error(err):
        return jsonify({"error": "invalid_project", "detail": str(err)}), 400

    @app.errorhandler(KeyError)
    def handle_key_error(err):
        return jsonify({"error": "not_found", "detail": str(err).strip("'")}), 404

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "component": "dns-cutover-kernel"})

    @app.post("/api/projects/sample")
    def generate_sample():
        payload = request.get_json(silent=True) or {}
        seed = int(payload.get("seed", 42))
        params = payload.get("params")
        project = create_sample_project(seed=seed, params=params)
        return jsonify(project)

    @app.post("/api/projects")
    def submit_project():
        project = request.get_json(force=True)
        with store() as db:
            outcome = submit_and_run(db, project)
        return jsonify({"run_id": outcome["run_id"], "summary": outcome["result"]["summary"]}), 201

    @app.get("/api/projects")
    def list_projects():
        with store() as db:
            return jsonify(db.list_projects())

    @app.get("/api/runs")
    def list_runs():
        with store() as db:
            return jsonify(db.list_runs(request.args.get("project_id")))

    @app.get("/api/runs/<run_id>")
    def get_run(run_id: str):
        section = request.args.get("section")
        with store() as db:
            result = db.get_run(run_id)
        if result is None:
            return jsonify({"error": "not_found", "detail": run_id}), 404
        return jsonify(slice_run(result, section))

    @app.get("/api/runs/<run_id>/audit")
    def get_audit(run_id: str):
        with store() as db:
            if db.get_run(run_id) is None:
                return jsonify({"error": "not_found", "detail": run_id}), 404
            records = db.query_audit(
                run_id,
                stage=request.args.get("stage"),
                terminal_id=request.args.get("terminal_id"),
                backend_id=request.args.get("backend_id"),
            )
        return jsonify({"run_id": run_id, "count": len(records), "records": records})

    @app.get("/")
    def dashboard():
        return (
            "<!doctype html><html lang='zh'><head><meta charset='utf-8'>"
            "<title>DNS 切换裁决内核</title></head><body>"
            "<h2>DNS 切换裁决内核（本地仿真）</h2>"
            "<ul>"
            "<li>POST /api/projects/sample 生成固定种子工程</li>"
            "<li>POST /api/projects 提交工程并触发推演</li>"
            "<li>GET /api/runs/&lt;run_id&gt;?section=resolution|decisions|drain|stranded|rollback|baseline</li>"
            "<li>GET /api/runs/&lt;run_id&gt;/audit?terminal_id=..&backend_id=..&stage=..</li>"
            "</ul></body></html>"
        )

    return app


def main() -> None:
    app = create_app()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")),
            debug=False, threaded=True)


if __name__ == "__main__":
    main()

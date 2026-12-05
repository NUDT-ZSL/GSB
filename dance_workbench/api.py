from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from .config import DEFAULT_DATA_DIR, REPO_ROOT
from .dataset import load_dataset
from .ensure import ensure_dataset
from .incremental import run_revision_workflow
from .pipeline import analyze_dataset
from .verify import build_acceptance_report

STATIC_DIR = REPO_ROOT / "dance_workbench" / "static"


def create_app(data_dir: str | Path | None = None) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    root = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    ensure_dataset(root)

    state: dict[str, Any] = {"dataset": None, "analysis": None}

    def dataset() -> dict[str, Any]:
        if state["dataset"] is None:
            state["dataset"] = load_dataset(root)
        return state["dataset"]

    def analysis() -> dict[str, Any]:
        if state["analysis"] is None:
            state["analysis"] = analyze_dataset(dataset())
        return state["analysis"]

    @app.get("/")
    def index():
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}

    @app.get("/api/health")
    def health():
        ds = dataset()
        return jsonify(
            {
                "status": "ok",
                "service": "dance-rehearsal-workbench",
                "data_dir": str(root),
                "seed": ds["cfg"]["seed"],
                "dataset_id": ds["cfg"]["dataset_id"],
                "cameras": [cam["id"] for cam in ds["cfg"]["cameras"]],
                "endpoints": [
                    "/api/health", "/api/config", "/api/offsets", "/api/mapping",
                    "/api/action-alignment", "/api/switches", "/api/conflicts",
                    "/api/timeline", "/api/diagnosis", "/api/formation/<node_id>",
                    "/api/diagnosis/conflict/<conflict_id>", "/api/acceptance", "/api/revise (POST)",
                ],
            }
        )

    @app.get("/api/config")
    def config():
        return jsonify(dataset()["cfg"])

    @app.get("/api/offsets")
    def offsets():
        return jsonify(analysis()["offset_table"])

    @app.get("/api/mapping")
    def mapping():
        return jsonify(analysis()["mapping_table"])

    @app.get("/api/action-alignment")
    def action_alignment():
        return jsonify(analysis()["action_alignment"])

    @app.get("/api/switches")
    def switches():
        return jsonify(analysis()["switch_plan"])

    @app.get("/api/conflicts")
    def conflicts():
        return jsonify(analysis()["conflict_list"])

    @app.get("/api/sight-audit")
    def sight_audit():
        return jsonify(analysis()["sight_audit"])

    @app.get("/api/timeline")
    def timeline():
        diag = analysis()["diagnosis"]
        return jsonify(
            {
                "schema": diag["schema"],
                "time_base": diag["time_base"],
                "program_duration_ms": diag["program_duration_ms"],
                "min_switch_interval_ms": diag["min_switch_interval_ms"],
                "camera_sync": diag["camera_sync"],
                "timeline_events": diag["timeline_events"],
            }
        )

    @app.get("/api/diagnosis")
    def diagnosis():
        return jsonify(analysis()["diagnosis"])

    @app.get("/api/diagnosis/conflict/<conflict_id>")
    def conflict_detail(conflict_id: str):
        diag = analysis()["diagnosis"]
        for item in diag["conflict_localization"]:
            if item["conflict_id"] == conflict_id:
                return jsonify(item)
        return jsonify({"error": "conflict_not_found", "conflict_id": conflict_id}), 404

    @app.get("/api/formation/<node_id>")
    def formation(node_id: str):
        ds = dataset()
        node = next((n for n in ds["cfg"]["nodes"] if n["id"] == node_id), None)
        if node is None:
            return jsonify({"error": "node_not_found", "node_id": node_id}), 404
        keyframe = next(kf for kf in ds["formations"]["keyframes"] if kf["formation_id"] == node["formation"])
        return jsonify({"node": node, "keyframe": keyframe, "camera_geometry": ds["ground_truth"]["camera_geometry"] if ds.get("ground_truth") else None})

    @app.get("/api/acceptance")
    def acceptance():
        ds = dataset()
        result = analysis()
        demo = ds["cfg"].get("revision_demo")
        incremental_report = None
        if demo:
            incremental_report = run_revision_workflow(
                ds, result, demo["camera_id"], int(demo["revised_start_offset_ms"]), reason=demo.get("reason")
            )
        report = build_acceptance_report(ds, result, incremental_report)
        return jsonify(report)

    @app.post("/api/revise")
    def revise():
        body = request.get_json(silent=True) or {}
        camera_id = body.get("camera_id")
        revised = body.get("revised_start_offset_ms")
        if not camera_id or revised is None:
            return jsonify({"error": "required fields: camera_id, revised_start_offset_ms"}), 400
        ds = dataset()
        if not any(cam["id"] == camera_id for cam in ds["cfg"]["cameras"]):
            return jsonify({"error": "unknown_camera", "camera_id": camera_id}), 400
        try:
            revised_int = int(revised)
        except (TypeError, ValueError):
            return jsonify({"error": "revised_start_offset_ms must be integer milliseconds"}), 400
        report = run_revision_workflow(
            ds,
            analysis(),
            camera_id,
            revised_int,
            reason=body.get("reason"),
        )
        return jsonify(report)

    @app.errorhandler(404)
    def not_found(_error):
        return jsonify({"error": "not_found", "message": "请访问 /api/health 查看可用接口"}), 404

    return app

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from .service import WorkbenchError, WorkbenchService


def _error_response(error: WorkbenchError):
    return (
        jsonify(
            {
                "ok": False,
                "code": int(error.code),
                "error_code": int(error.code),
                "error": str(error.code),
                "message": error.message,
                "description": error.message,
            }
        ),
        error.status,
    )


def create_app(
    service: WorkbenchService | None = None,
    root: str | Path | None = None,
) -> Flask:
    app = Flask(__name__)
    root_path = Path(
        root
        or os.environ.get("VOCAL_WORKBENCH_ROOT")
        or Path(__file__).resolve().parent.parent
    )
    workbench = service or WorkbenchService(
        root=root_path,
        sample_dir=os.environ.get("VOCAL_WORKBENCH_SAMPLE_DIR"),
        db_path=os.environ.get("VOCAL_WORKBENCH_DB"),
        output_dir=os.environ.get("VOCAL_WORKBENCH_OUTPUT"),
    )
    app.extensions["workbench"] = workbench

    @app.errorhandler(WorkbenchError)
    def handle_workbench_error(error: WorkbenchError):
        return _error_response(error)

    @app.errorhandler(404)
    def handle_not_found(_error):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": 40400,
                    "error": "40400",
                    "message": "route not found",
                }
            ),
            404,
        )

    @app.get("/health")
    @app.get("/api/health")
    def health() -> Any:
        workbench.ensure_ready()
        return jsonify(
            {
                "ok": True,
                "status": "ready",
                "sample_rate": workbench.sample_rate,
                "note_count": len(workbench.notes),
                "database": str(workbench.db_path),
            }
        )

    @app.get("/notes")
    @app.get("/api/notes")
    def notes() -> Any:
        return jsonify({"ok": True, "notes": workbench.list_notes()})

    @app.get("/notes/<note_id>")
    @app.get("/api/notes/<note_id>")
    def note_detail(note_id: str) -> Any:
        return jsonify({"ok": True, "note": workbench.get_note(note_id)})

    @app.get("/notes/<note_id>/diagnostics")
    @app.get("/api/notes/<note_id>/diagnostics")
    @app.get("/diagnostics/<note_id>")
    @app.get("/api/diagnostics/<note_id>")
    def diagnostics(note_id: str) -> Any:
        return jsonify(workbench.diagnostics(note_id))

    @app.post("/notes/<note_id>/correction")
    @app.post("/api/notes/<note_id>/correction")
    @app.post("/notes/<note_id>/parameters")
    @app.post("/api/notes/<note_id>/parameters")
    @app.post("/notes/<note_id>")
    @app.post("/api/notes/<note_id>")
    @app.patch("/notes/<note_id>/correction")
    @app.patch("/api/notes/<note_id>/correction")
    @app.patch("/notes/<note_id>/parameters")
    @app.patch("/api/notes/<note_id>/parameters")
    @app.patch("/notes/<note_id>")
    @app.patch("/api/notes/<note_id>")
    def update_correction(note_id: str) -> Any:
        payload = request.get_json(silent=True)
        if payload is None:
            raise WorkbenchError(
                40020, "request body must contain valid JSON", 400
            )
        result = workbench.update_note(note_id, payload)
        return jsonify(result)

    @app.post("/notes/correction")
    @app.post("/api/notes/correction")
    @app.post("/notes/batch-correction")
    @app.post("/api/notes/batch-correction")
    def update_batch() -> Any:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(
            payload.get("updates"), list
        ):
            raise WorkbenchError(
                40021,
                "request body must be {\"updates\": [{\"note_id\": ...}]}",
                400,
            )
        updates: list[tuple[str, dict[str, Any]]] = []
        for item in payload["updates"]:
            if not isinstance(item, dict) or not isinstance(
                item.get("note_id"), str
            ):
                raise WorkbenchError(
                    40022,
                    "each update requires a string note_id",
                    400,
                )
            parameters = {
                key: value
                for key, value in item.items()
                if key != "note_id"
            }
            updates.append((item["note_id"], parameters))
        return jsonify(workbench.update_notes(updates))

    @app.post("/recompute")
    @app.post("/api/recompute")
    @app.post("/incremental/recompute")
    @app.post("/api/incremental/recompute")
    def recompute() -> Any:
        payload = request.get_json(silent=True)
        if payload is None:
            payload = {}
        return jsonify(workbench.recompute(payload))

    @app.get("/report")
    @app.get("/api/report")
    def report() -> Any:
        workbench.ensure_ready()
        return jsonify(workbench.report)

    @app.get("/diagnostics")
    @app.get("/api/diagnostics")
    def diagnostics_summary() -> Any:
        workbench.ensure_ready()
        return jsonify(
            {
                "ok": True,
                "pitch_comparison": workbench.pitch_analysis.get(
                    "pitch_comparison", {}
                ),
                "acceptance": workbench.report.get("acceptance", {}),
                "incremental": workbench.report.get(
                    "incremental"
                ),
                "notes": workbench.list_notes(),
            }
        )

    @app.get("/result")
    @app.get("/api/result")
    def result() -> Any:
        workbench.ensure_ready()
        return jsonify(workbench.result_summary())

    return app


_global_app: Flask | None = None


def get_app() -> Flask:
    global _global_app
    if _global_app is None:
        _global_app = create_app()
    return _global_app


def __getattr__(name: str) -> Any:
    if name == "app":
        return get_app()
    raise AttributeError(name)

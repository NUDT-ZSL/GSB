"""Flask API and local workbench UI."""

from __future__ import annotations

import atexit
import time
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_file

from .service import ArtifactNotFound, TaskNotFound, TaskService
from .settings import (
    DEFAULT_CONFIG_PATH,
    REPOSITORY_ROOT,
    build_paths,
    canonical_json,
    load_generation_config,
)


def _error_response(
    message: str,
    status_code: int,
    code: str,
    **extra: Any,
) -> tuple[Response, int]:
    return (
        jsonify(
            {
                "error": {
                    "code": code,
                    "message": message,
                    **extra,
                }
            }
        ),
        status_code,
    )


def create_app(
    config_path: str | Path | None = None,
    runtime_root: str | Path | None = None,
    data_root: str | Path | None = None,
    repository_root: str | Path | None = None,
    start_executor: bool = True,
    recover_tasks: bool = True,
) -> Flask:
    template_root = (
        Path(repository_root) if repository_root else REPOSITORY_ROOT
    )
    app = Flask(
        __name__,
        template_folder=str(template_root / "templates"),
        static_folder=str(template_root / "static"),
    )
    app.json.ensure_ascii = False
    config = load_generation_config(config_path or DEFAULT_CONFIG_PATH)
    paths = build_paths(
        repository_root=repository_root,
        data_root=data_root,
        runtime_root=runtime_root,
    )
    service = TaskService(config, paths, start_executor=start_executor)
    app.extensions["workbench_service"] = service
    app.extensions["workbench_paths"] = paths
    app.extensions["workbench_config"] = config
    if start_executor and recover_tasks:
        service.recover_after_restart()
    atexit.register(service.shutdown)

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/health")
    def health() -> Response:
        return jsonify(
            {
                "status": "ok",
                "database": str(paths.database_path),
                "output_directory": str(paths.output_root),
                "config_version": config["version"],
                "task_workers": service.task_workers,
            }
        )

    @app.get("/api/config")
    def public_config() -> Response:
        return jsonify(
            {
                "generation_config": config,
                "config_fingerprint": canonical_json(config),
                "reference_manifest_sha256": service.reference_manifest_sha256,
                "paths": {
                    "database": str(paths.database_path),
                    "outputs": str(paths.output_root),
                },
            }
        )

    @app.get("/api/sample")
    def sample() -> tuple[Response, int] | Response:
        sample_path = paths.storyboard_root / "rainy_rooftop.txt"
        if not sample_path.exists():
            return _error_response(
                "sample storyboard is unavailable",
                404,
                "SAMPLE_NOT_FOUND",
            )
        return jsonify(
            {
                "storyboard_source": sample_path.name,
                "storyboard": sample_path.read_text(encoding="utf-8"),
                "seed": config["seed"],
            }
        )

    @app.post("/api/tasks")
    def submit_task() -> tuple[Response, int] | Response:
        payload = request.get_json(silent=True)
        if payload is None:
            return _error_response(
                "request body must be JSON",
                400,
                "INVALID_JSON",
            )
        storyboard = payload.get("storyboard")
        storyboard_path = payload.get("storyboard_path")
        source_name = payload.get("storyboard_source")
        if storyboard is None and storyboard_path is not None:
            candidate = (paths.storyboard_root / str(storyboard_path)).resolve()
            if not candidate.is_relative_to(paths.storyboard_root.resolve()):
                return _error_response(
                    "storyboard_path escapes data/storyboards",
                    400,
                    "INVALID_STORYBOARD_PATH",
                )
            if not candidate.exists():
                return _error_response(
                    "storyboard_path does not exist",
                    404,
                    "STORYBOARD_NOT_FOUND",
                )
            storyboard = candidate.read_text(encoding="utf-8")
            source_name = source_name or candidate.name
        if storyboard is None:
            default_path = paths.storyboard_root / "rainy_rooftop.txt"
            if not default_path.exists():
                return _error_response(
                    "storyboard is required",
                    400,
                    "STORYBOARD_REQUIRED",
                )
            storyboard = default_path.read_text(encoding="utf-8")
            source_name = source_name or default_path.name
        if not isinstance(storyboard, str) or not storyboard.strip():
            return _error_response(
                "storyboard must be a non-empty string",
                400,
                "STORYBOARD_REQUIRED",
            )
        seed = payload.get("seed", config["seed"])
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            return _error_response(
                "seed must be an integer",
                400,
                "INVALID_SEED",
            )
        try:
            submitted = service.submit(
                storyboard,
                seed=seed,
                storyboard_source=str(source_name) if source_name else None,
            )
        except ValueError as exc:
            return _error_response(str(exc), 400, "INVALID_INPUT")
        task = submitted["task"]
        status = service.get_task_status(task["id"])
        body = {
            "task_id": task["id"],
            "fingerprint": task["fingerprint"],
            "status": task["status"],
            "idempotent": submitted["idempotent"],
            "progress": status["progress"],
            "links": status["links"],
        }
        return jsonify(body), 200 if submitted["idempotent"] else 202

    @app.get("/api/tasks/<task_id>")
    def task_status(task_id: str) -> tuple[Response, int] | Response:
        try:
            return jsonify(service.get_task_status(task_id))
        except TaskNotFound:
            return _error_response("task not found", 404, "TASK_NOT_FOUND")

    @app.post("/api/tasks/<task_id>/retry")
    def retry_task(task_id: str) -> tuple[Response, int] | Response:
        try:
            return jsonify(service.retry(task_id))
        except TaskNotFound:
            return _error_response("task not found", 404, "TASK_NOT_FOUND")

    @app.get("/api/tasks/<task_id>/report")
    def task_report(task_id: str) -> tuple[Response, int] | Response:
        try:
            return jsonify(service.get_report(task_id))
        except TaskNotFound:
            return _error_response("task not found", 404, "TASK_NOT_FOUND")
        except ArtifactNotFound:
            status = service.get_task_status(task_id)
            return _error_response(
                "report is not ready",
                409,
                "REPORT_NOT_READY",
                task_status=status["status"],
            )

    @app.get("/api/tasks/<task_id>/log")
    def task_log(task_id: str) -> tuple[Response, int] | Response:
        try:
            return jsonify(service.get_log(task_id))
        except TaskNotFound:
            return _error_response("task not found", 404, "TASK_NOT_FOUND")
        except ArtifactNotFound:
            return _error_response(
                "generation log is not ready",
                409,
                "LOG_NOT_READY",
            )

    @app.post("/api/tasks/<task_id>/recompute")
    def recompute(task_id: str) -> tuple[Response, int] | Response:
        try:
            report = service.recompute_report(task_id, write=True)
            return jsonify(report)
        except TaskNotFound:
            return _error_response("task not found", 404, "TASK_NOT_FOUND")

    @app.get("/api/tasks/<task_id>/contact-sheet")
    def contact_sheet(task_id: str) -> tuple[Response, int] | Response:
        try:
            path = service.artifact_path(task_id, "contact_sheet.png")
            return send_file(path, mimetype="image/png")
        except (TaskNotFound, ArtifactNotFound):
            return _error_response(
                "contact sheet is not ready", 404, "CONTACT_SHEET_NOT_READY"
            )

    @app.get("/api/tasks/<task_id>/frames/<path:filename>")
    def frame_file(task_id: str, filename: str) -> tuple[Response, int] | Response:
        try:
            path = service.artifact_path(task_id, f"frames/{filename}")
            return send_file(path, mimetype="image/png", conditional=True)
        except ArtifactNotFound:
            return _error_response("frame not found", 404, "FRAME_NOT_FOUND")

    @app.get("/api/tasks/<task_id>/raw/<path:filename>")
    def raw_file(task_id: str, filename: str) -> tuple[Response, int] | Response:
        try:
            path = service.artifact_path(task_id, f"raw/{filename}")
            return send_file(path, mimetype="image/png", conditional=True)
        except ArtifactNotFound:
            return _error_response("raw frame not found", 404, "RAW_FRAME_NOT_FOUND")

    @app.get("/api/tasks/<task_id>/wait")
    def wait_for_task(task_id: str) -> tuple[Response, int] | Response:
        timeout = min(120.0, max(0.0, float(request.args.get("timeout", "30"))))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                status = service.get_task_status(task_id)
            except TaskNotFound:
                return _error_response("task not found", 404, "TASK_NOT_FOUND")
            if status["status"] in {
                "completed",
                "completed_with_errors",
                "failed",
            }:
                return jsonify(status)
            time.sleep(0.2)
        try:
            status = service.get_task_status(task_id)
        except TaskNotFound:
            return _error_response("task not found", 404, "TASK_NOT_FOUND")
        return jsonify({"timeout": True, **status})

    return app

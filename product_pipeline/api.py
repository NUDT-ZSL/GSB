"""Flask JSON API for generation, processing, reports, and local recompute."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

from .config import PIPELINE_VERSION, default_paths
from .db import Repository
from .errors import PipelineError, from_value_error
from .pipeline import (
    adjust_run,
    compare_runs,
    ensure_fixtures,
    full_recompute_from,
    get_run_report,
    resume_run,
    start_full_run,
)
from .reports import (
    crop_report,
    motion_report,
    quality_report,
    reuse_report,
)


_CONFIG_KEYS = {
    "smoothing_mode",
    "mode",
    "stable_mode",
    "target_width",
    "target_height",
    "output_width",
    "output_height",
    "target_resolution",
    "target_output_resolution",
    "output_resolution",
    "min_crop_ratio",
    "max_fill_ratio",
}

_BODY_KEYS = _CONFIG_KEYS | {
    "params",
    "config",
    "overrides",
    "start_frame",
    "end_frame",
    "start",
    "end",
    "frame_start",
    "frame_end",
    "max_new_frames",
    "run_id",
    "base_run_id",
    "reason",
    "note",
}


def _error_response(error: PipelineError, status: int | None = None):
    return (
        jsonify(
            {
                "ok": False,
                "error": error.to_dict(),
            }
        ),
        status or error.http_status,
    )


def _ok(data: Any, status: int = 200):
    return jsonify({"ok": True, "data": data}), status


def _json_body(required: bool = False) -> dict[str, Any]:
    if not request.data:
        if required:
            raise PipelineError("INVALID_JSON", "request body is required", 400)
        return {}
    body = request.get_json(silent=True)
    if body is None:
        raise PipelineError("INVALID_JSON", "request body must be valid JSON", 400)
    if not isinstance(body, dict):
        raise PipelineError("INVALID_PARAMETER", "JSON body must be an object", 400)
    return body


def _query_int(name: str, default: int | None = None) -> int | None:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise PipelineError(
            "INVALID_PARAMETER", f"{name} must be an integer", 400
        ) from exc


def _extract_config(body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    unknown_body = sorted(set(body) - _BODY_KEYS)
    if unknown_body:
        raise PipelineError(
            "INVALID_PARAMETER",
            f"unknown request parameter(s): {', '.join(unknown_body)}",
            400,
        )
    nested = None
    for key in ("params", "config", "overrides"):
        if key in body:
            if nested is not None:
                raise PipelineError(
                    "INVALID_PARAMETER",
                    "use only one of params, config, or overrides",
                    400,
                )
            nested = body[key]
            if not isinstance(nested, dict):
                raise PipelineError(
                    "INVALID_PARAMETER", f"{key} must be an object", 400
                )
    if nested is not None:
        source = nested
    else:
        source = {
            key: value for key, value in body.items() if key in _CONFIG_KEYS
        }
    unknown = sorted(set(source) - _CONFIG_KEYS)
    if unknown:
        raise PipelineError(
            "INVALID_PARAMETER",
            f"unknown configuration parameter(s): {', '.join(unknown)}",
            400,
        )
    config: dict[str, Any] = {}
    if "smoothing_mode" in source or "mode" in source or "stable_mode" in source:
        config["smoothing_mode"] = source.get(
            "smoothing_mode", source.get("mode", source.get("stable_mode"))
        )
    if "target_width" in source:
        config["target_width"] = source["target_width"]
    elif "output_width" in source:
        config["target_width"] = source["output_width"]
    if "target_height" in source:
        config["target_height"] = source["target_height"]
    elif "output_height" in source:
        config["target_height"] = source["output_height"]
    resolution_keys = [
        key
        for key in (
            "target_resolution",
            "target_output_resolution",
            "output_resolution",
        )
        if key in source
    ]
    if len(resolution_keys) > 1:
        raise PipelineError(
            "INVALID_PARAMETER",
            "use only one target resolution parameter",
            400,
        )
    if resolution_keys:
        resolution = source[resolution_keys[0]]
        if isinstance(resolution, dict):
            if "width" not in resolution or "height" not in resolution:
                raise PipelineError(
                    "INVALID_PARAMETER",
                    "target_resolution must contain width and height",
                    400,
                )
            config["target_width"] = resolution["width"]
            config["target_height"] = resolution["height"]
        elif isinstance(resolution, (list, tuple)) and len(resolution) == 2:
            config["target_width"], config["target_height"] = resolution
        else:
            raise PipelineError(
                "INVALID_PARAMETER",
                "target_resolution must be [width, height] or an object",
                400,
            )
    for key in ("min_crop_ratio", "max_fill_ratio"):
        if key in source:
            config[key] = source[key]
    return config, bool(nested is not None)


def _range_from(
    body: dict[str, Any],
    require: bool = False,
) -> tuple[int | None, int | None]:
    start = body.get(
        "start_frame", body.get("frame_start", body.get("start"))
    )
    end = body.get("end_frame", body.get("frame_end", body.get("end")))
    if require and (start is None or end is None):
        raise PipelineError(
            "INVALID_PARAMETER",
            "start_frame and end_frame are required",
            400,
        )
    if start is None and end is None:
        return None, None
    if (start is None) != (end is None):
        raise PipelineError(
            "INVALID_PARAMETER",
            "start_frame and end_frame must be supplied together",
            400,
        )
    try:
        start_i = int(start)
        end_i = int(end)
    except (TypeError, ValueError) as exc:
        raise PipelineError(
            "INVALID_PARAMETER", "frame range values must be integers", 400
        ) from exc
    return start_i, end_i


def _max_new_frames(body: dict[str, Any]) -> int | None:
    if "max_new_frames" not in body:
        return None
    value = body["max_new_frames"]
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise PipelineError(
            "INVALID_PARAMETER", "max_new_frames must be an integer", 400
        ) from exc
    if number < 0:
        raise PipelineError(
            "INVALID_PARAMETER", "max_new_frames must be non-negative", 400
        )
    return number


def _bundle(
    run_id: str,
    root: Path | None,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    return {
        "run": get_run_report(run_id, root)["summary"],
        "quality_report": quality_report(run_id, root),
        "crop_report": crop_report(run_id, root),
        "reuse": reuse_report(run_id, root),
    }


def create_app(root: Path | str | None = None) -> Flask:
    app = Flask(__name__)
    app.config["PRODUCT_PIPELINE_ROOT"] = str(root) if root else None

    def pipeline_root() -> Path | None:
        configured = app.config.get("PRODUCT_PIPELINE_ROOT")
        return Path(configured) if configured else None

    def repository() -> Repository:
        paths = default_paths(pipeline_root())
        return Repository(paths["database"])

    @app.errorhandler(PipelineError)
    def handle_pipeline_error(error: PipelineError):
        return _error_response(error)

    @app.errorhandler(ValueError)
    def handle_value_error(error: ValueError):
        return _error_response(from_value_error(error))

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        code = "NOT_FOUND" if error.code == 404 else "HTTP_ERROR"
        return _error_response(
            PipelineError(code, error.description, error.code or 500)
        )

    @app.errorhandler(Exception)
    def handle_unexpected(error: Exception):
        app.logger.exception("unhandled pipeline API error")
        return _error_response(
            PipelineError("INTERNAL_ERROR", "internal processing error", 500)
        )

    @app.get("/health")
    def health():
        metadata_path = default_paths(pipeline_root())["metadata"]
        return _ok(
            {
                "status": "ok",
                "pipeline_version": PIPELINE_VERSION,
                "fixtures_ready": metadata_path.exists(),
                "database": str(default_paths(pipeline_root())["database"]),
            }
        )

    @app.get("/api/fixtures")
    def fixtures():
        try:
            metadata = ensure_fixtures(pipeline_root())
        except Exception as exc:
            raise PipelineError(
                "FIXTURE_NOT_READY", f"could not load fixtures: {exc}", 409
            ) from exc
        return _ok(
            {
                "seed": metadata["seed"],
                "frame_count": metadata["frame_count"],
                "width": metadata["width"],
                "height": metadata["height"],
                "readout": metadata["readout"],
                "scene": metadata["scene"],
                "quality_limits": metadata["quality_limits"],
            }
        )

    @app.post("/api/generate")
    def generate():
        body = _json_body()
        try:
            seed = int(body.get("seed", 20261129))
            frame_count = int(body.get("frame_count", 20))
            force = bool(body.get("force", False))
        except (TypeError, ValueError) as exc:
            raise PipelineError(
                "INVALID_PARAMETER", "seed and frame_count must be integers", 400
            ) from exc
        if not 3 <= frame_count <= 600:
            raise PipelineError(
                "INVALID_PARAMETER", "frame_count must be in [3, 600]", 400
            )
        if not 0 <= seed <= 2**32 - 1:
            raise PipelineError(
                "INVALID_PARAMETER", "seed must be in [0, 2^32-1]", 400
            )
        metadata = ensure_fixtures(
            pipeline_root(), seed=seed, frame_count=frame_count, force=force
        )
        return _ok(
            {
                "seed": metadata["seed"],
                "frame_count": metadata["frame_count"],
                "width": metadata["width"],
                "height": metadata["height"],
                "fixtures_dir": str(default_paths(pipeline_root())["fixtures"]),
                "metadata_file": str(default_paths(pipeline_root())["metadata"]),
            },
            201,
        )

    @app.post("/api/runs")
    @app.post("/api/process")
    def create_run():
        body = _json_body()
        config, _ = _extract_config(body)
        start, end = _range_from(body)
        max_new = _max_new_frames(body)
        summary = start_full_run(
            pipeline_root(),
            config_patch=config,
            start_frame=start,
            end_frame=end,
            max_new_frames=max_new,
        )
        bundle = _bundle(summary["run_id"], pipeline_root(), start, end)
        bundle["incremental"] = {
            "kind": "full",
            "newly_processed_frames": summary.get("newly_processed_frames"),
        }
        return _ok(bundle, 201)

    @app.get("/api/runs")
    def list_runs():
        limit = _query_int("limit", 100)
        runs = repository().list_runs(limit=max(1, int(limit)))
        return _ok({"runs": runs})

    @app.get("/api/runs/<run_id>")
    def run_detail(run_id: str):
        return _ok(get_run_report(run_id, pipeline_root()))

    @app.get("/api/runs/<run_id>/status")
    def run_status(run_id: str):
        return _ok(get_run_report(run_id, pipeline_root())["summary"])

    @app.get("/api/runs/<run_id>/report")
    def run_report(run_id: str):
        return _ok(_bundle(run_id, pipeline_root()))

    @app.post("/api/runs/<run_id>/adjust")
    @app.post("/api/runs/<run_id>/recompute")
    def adjust(run_id: str):
        body = _json_body(required=True)
        config, _ = _extract_config(body)
        start, end = _range_from(body, require=True)
        max_new = _max_new_frames(body)
        summary = adjust_run(
            run_id,
            config,
            int(start),
            int(end),
            root=pipeline_root(),
            max_new_frames=max_new,
        )
        bundle = _bundle(summary["run_id"], pipeline_root(), start, end)
        bundle["incremental"] = {
            "kind": "incremental",
            "baseline_run_id": run_id,
            "affected_range": [int(start), int(end)],
            "newly_processed_frames": summary.get("newly_processed_frames"),
            "reused_frame_count": summary.get("reused_frame_count"),
        }
        return _ok(bundle, 201)

    @app.post("/api/incremental")
    def incremental():
        body = _json_body(required=True)
        run_id = body.get("run_id", body.get("base_run_id"))
        if not isinstance(run_id, str) or not run_id:
            raise PipelineError(
                "INVALID_PARAMETER", "run_id or base_run_id is required", 400
            )
        return adjust(run_id)

    @app.post("/api/runs/<run_id>/resume")
    def resume(run_id: str):
        body = _json_body()
        summary = resume_run(
            run_id,
            pipeline_root(),
            max_new_frames=_max_new_frames(body),
        )
        return _ok(_bundle(summary["run_id"], pipeline_root()))

    @app.post("/api/runs/<run_id>/full-recompute")
    def full_recompute(run_id: str):
        body = _json_body()
        summary = full_recompute_from(
            run_id,
            pipeline_root(),
            max_new_frames=_max_new_frames(body),
        )
        bundle = _bundle(summary["run_id"], pipeline_root())
        bundle["incremental"] = {
            "kind": "full_recompute",
            "source_run_id": run_id,
            "newly_processed_frames": summary.get("newly_processed_frames"),
        }
        return _ok(bundle, 201)

    @app.get("/api/runs/<run_id>/quality")
    def quality(run_id: str):
        return _ok(
            quality_report(
                run_id,
                pipeline_root(),
                _query_int("start_frame"),
                _query_int("end_frame"),
            )
        )

    @app.get("/api/runs/<run_id>/crops")
    def crops(run_id: str):
        return _ok(
            crop_report(
                run_id,
                pipeline_root(),
                _query_int("start_frame"),
                _query_int("end_frame"),
            )
        )

    @app.get("/api/runs/<run_id>/reuse")
    def reuse(run_id: str):
        return _ok(
            reuse_report(
                run_id,
                pipeline_root(),
                _query_int("start_frame"),
                _query_int("end_frame"),
            )
        )

    @app.get("/api/runs/<run_id>/motion")
    def motion(run_id: str):
        return _ok(
            motion_report(
                run_id,
                pipeline_root(),
                _query_int("start_frame"),
                _query_int("end_frame"),
            )
        )

    @app.get("/api/runs/<run_id>/frames/<int:frame_index>")
    def frame_detail(run_id: str, frame_index: int):
        record = repository().get_frame(run_id, frame_index)
        if record is None:
            raise PipelineError(
                "FRAME_NOT_FOUND",
                f"frame {frame_index} does not exist in run {run_id}",
                404,
            )
        return _ok(record)

    @app.get("/api/runs/<run_id>/compare/<other_run_id>")
    def compare(run_id: str, other_run_id: str):
        return _ok(
            compare_runs(
                run_id,
                other_run_id,
                pipeline_root(),
                _query_int("start_frame"),
                _query_int("end_frame"),
            )
        )

    return app


app = create_app()

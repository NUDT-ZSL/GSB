"""Flask diagnostic dashboard."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flask import Flask, abort, jsonify, render_template, request, send_file, send_from_directory, url_for

from .storage import BatchStore
from .utils import json_safe, read_json


def _json_response(payload: Any):
    return app_response(json_safe(payload))


def app_response(payload: Any):
    from flask import Response

    return Response(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        mimetype="application/json; charset=utf-8",
    )


def _frame_public(record: dict[str, Any], batch_id: str) -> dict[str, Any]:
    geometry = record.get("geometry", {})
    tracking = record.get("tracking", {})
    trend = dict(record.get("trend") or {})
    if trend:
        trend["interpolated"] = record["frame"] in trend.get("interpolated_frames", [])
    return {
        "frame": record["frame"],
        "time_s": record["time_s"],
        "tracking_status": record["tracking_status"],
        "tracking": {
            "confidence": tracking.get("tracking_confidence"),
            "reason_code": tracking.get("reason_code"),
            "reason": tracking.get("reason"),
            "matched_count": tracking.get("matched_count"),
            "residual_px": tracking.get("residual_px"),
            "mask_evidence": tracking.get("mask_evidence"),
            "visibility": tracking.get("visibility"),
            "features": tracking.get("features", []),
            "line": tracking.get("line"),
        },
        "pose": record.get("pose"),
        "truth_pose": record.get("truth_pose"),
        "pose_error": record.get("pose_error"),
        "trend": trend,
        "geometry": {
            "redirect_url": url_for("media", batch_id=batch_id, relpath=geometry["corrected_path"]),
            "corrected_url": url_for("media", batch_id=batch_id, relpath=geometry["corrected_path"]),
            "overlay_url": url_for("media", batch_id=batch_id, relpath=geometry["overlay_path"]),
            "mask_url": url_for("media", batch_id=batch_id, relpath=geometry["mask_corrected_path"]),
            "residual_url": url_for("media", batch_id=batch_id, relpath=geometry["residual_visual_path"]),
            "raw_url": url_for("source_frame", batch_id=batch_id, frame_index=record["frame"]),
            "raw_mask_url": url_for("source_mask", batch_id=batch_id, frame_index=record["frame"]),
            "residual_stats_px": geometry.get("residual_stats_px"),
            "corrected_sha256": geometry.get("corrected_sha256"),
            "control_point_max_error_px": geometry.get("control_point_max_error_px"),
            "reproducibility": geometry.get("reproducibility"),
        },
        "tracking_evaluation": record.get("tracking_evaluation"),
    }


def compact_result(result: dict[str, Any]) -> dict[str, Any]:
    batch_id = result["batch_id"]
    frames = [_frame_public(record, batch_id) for record in result.get("frames", [])]
    return {
        "batch_id": batch_id,
        "buoy_id": result.get("buoy_id"),
        "scenario": result.get("scenario"),
        "seed": result.get("seed"),
        "status": result.get("status"),
        "frame_count": result.get("frame_count"),
        "fps": result.get("fps"),
        "calibration": result.get("calibration"),
        "geometry": {
            "status": result.get("geometry", {}).get("status"),
            "pixel_reproducible": result.get("geometry", {}).get("pixel_reproducible"),
            "control_point_validation": {
                key: result.get("geometry", {}).get("control_point_validation", {}).get(key)
                for key in ("control_point_max_error_px", "tolerance_px", "pass", "status")
            },
            "reproducibility_check": result.get("geometry", {}).get("reproducibility_check"),
        },
        "tracking": result.get("tracking", {}),
        "pose_statistics": result.get("pose_statistics", {}),
        "wrap_handling": {
            "event_count": result.get("wrap_handling", {}).get("event_count"),
            "events": result.get("wrap_handling", {}).get("events", []),
            "statistics_rule": result.get("wrap_handling", {}).get("statistics_rule"),
        },
        "trend_analysis": {
            "overall": result.get("trend_analysis", {}).get("overall", {}),
            "frame_labels": result.get("trend_analysis", {}).get("frame_labels", []),
            "participation": result.get("trend_analysis", {}).get("participation", []),
            "label_counts": result.get("trend_analysis", {}).get("label_counts", {}),
            "label_transitions": result.get("trend_analysis", {}).get("label_transitions", []),
            "config": result.get("trend_analysis", {}).get("config", {}),
        },
        "alerts": result.get("alerts", {}),
        "pose_series": result.get("pose_series", []),
        "frames": frames,
        "acceptance": result.get("acceptance", {}),
        "persistence": result.get("persistence", {}),
        "processing_config": result.get("processing_config", {}),
    }


def create_app(
    *,
    db_path: str | Path = "var/buoy_monitor.sqlite3",
    results_root: str | Path = "results",
    data_root: str | Path = "data",
) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["DB_PATH"] = str(Path(db_path))
    app.config["RESULTS_ROOT"] = str(Path(results_root).resolve())
    app.config["DATA_ROOT"] = str(Path(data_root).resolve())

    def store() -> BatchStore:
        return BatchStore(app.config["DB_PATH"])

    def get_result(batch_id: str) -> dict[str, Any] | None:
        with store() as database:
            row = database.get_batch(batch_id)
        if row is not None:
            return row["result"]
        candidate = Path(app.config["RESULTS_ROOT"]) / batch_id / "result.json"
        if candidate.exists():
            return read_json(candidate)
        return None

    def batches(buoy_id: str | None = None) -> list[dict[str, Any]]:
        with store() as database:
            return database.list_batches(buoy_id)

    @app.get("/")
    def index():
        all_batches = batches()
        current = request.args.get("batch") or (all_batches[0]["batch_id"] if all_batches else None)
        return render_template("dashboard.html", batches=all_batches, batch_id=current)

    @app.get("/batch/<batch_id>")
    def batch_page(batch_id: str):
        all_batches = batches()
        if not any(item["batch_id"] == batch_id for item in all_batches):
            candidate = Path(app.config["RESULTS_ROOT"]) / batch_id / "result.json"
            if not candidate.exists():
                abort(404, description="batch not found")
        return render_template("dashboard.html", batches=all_batches, batch_id=batch_id)

    @app.get("/api/batches")
    def api_batches():
        return _json_response(batches(request.args.get("buoy_id")))

    @app.get("/api/batches/<batch_id>")
    def api_batch(batch_id: str):
        result = get_result(batch_id)
        if result is None:
            return _json_response({"error": "batch not found", "batch_id": batch_id}), 404
        return _json_response(compact_result(result))

    @app.get("/api/batches/<batch_id>/full")
    def api_batch_full(batch_id: str):
        result = get_result(batch_id)
        if result is None:
            return _json_response({"error": "batch not found", "batch_id": batch_id}), 404
        return _json_response(result)

    @app.get("/api/batches/<batch_id>/frames/<int:frame_index>")
    def api_frame(batch_id: str, frame_index: int):
        result = get_result(batch_id)
        if result is None:
            return _json_response({"error": "batch not found", "batch_id": batch_id}), 404
        if frame_index < 0 or frame_index >= len(result.get("frames", [])):
            return _json_response({"error": "frame out of range", "frame": frame_index}), 404
        return _json_response(_frame_public(result["frames"][frame_index], batch_id))

    @app.get("/api/batches/<batch_id>/comparison")
    def api_comparison(batch_id: str):
        result = get_result(batch_id)
        if result is None:
            return _json_response({"error": "batch not found", "batch_id": batch_id}), 404
        return _json_response(result.get("persistence", {}))

    @app.get("/media/<batch_id>/<path:relpath>")
    def media(batch_id: str, relpath: str):
        result = get_result(batch_id)
        if result is None:
            abort(404)
        artifact_root = Path(result["artifact_root"]).resolve()
        requested = (artifact_root / relpath).resolve()
        try:
            requested.relative_to(artifact_root)
        except ValueError:
            abort(404)
        if not requested.exists() or not requested.is_file():
            abort(404)
        return send_from_directory(artifact_root, relpath, conditional=True)

    @app.get("/source/<batch_id>/<int:frame_index>")
    def source_frame(batch_id: str, frame_index: int):
        result = get_result(batch_id)
        if result is None or not (0 <= frame_index < len(result.get("frames", []))):
            abort(404)
        path = Path(result["frames"][frame_index]["source_frame_path"])
        if not path.is_absolute():
            path = (Path.cwd() / path).resolve()
        if not path.exists():
            abort(404)
        return send_file(path, conditional=True)

    @app.get("/source/<batch_id>/<int:frame_index>/mask")
    def source_mask(batch_id: str, frame_index: int):
        result = get_result(batch_id)
        if result is None or not (0 <= frame_index < len(result.get("frames", []))):
            abort(404)
        path = Path(result["frames"][frame_index]["source_mask_path"])
        if not path.is_absolute():
            path = (Path.cwd() / path).resolve()
        if not path.exists():
            abort(404)
        return send_file(path, conditional=True)

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "db": app.config["DB_PATH"]})

    return app

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from flask import Flask, Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from .engine import json_clean
from .errors import BusinessError
from .service import ProjectService
from .snapshots import snapshot_field_payload, snapshot_geometry_payload


def create_app(sample_path: str | Path | None = None) -> Flask:
    root = Path(__file__).resolve().parents[1]
    resolved_sample = Path(
        sample_path
        or os.environ.get("SEISMIC_SAMPLE")
        or root / "samples" / "demo_project.json"
    )
    app = Flask(__name__)
    app.json.sort_keys = False
    service = ProjectService(resolved_sample)
    app.extensions["seismic_service"] = service
    api = Blueprint("seismic_api", __name__, url_prefix="/api")

    @app.after_request
    def add_cors_headers(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return response

    @app.errorhandler(BusinessError)
    def handle_business_error(error: BusinessError):
        status = 404 if error.code.endswith("NOT_FOUND") else 400
        return (
            jsonify(
                json_clean(
                    {
                        "ok": False,
                        "error": error.to_dict(),
                    }
                )
            ),
            status,
        )

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        if isinstance(error, HTTPException):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "HTTP_ERROR",
                            "message": error.description,
                        },
                    }
                ),
                error.code or 500,
            )
        return (
            jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": str(error),
                    },
                }
            ),
            500,
        )

    @api.get("/health")
    def health():
        return jsonify(
            {
                "ok": True,
                "service": "seismic-exhibit",
                "sample": str(resolved_sample),
                "projects": len(service.states),
            }
        )

    @api.get("/projects")
    def list_projects():
        return jsonify(
            {
                "ok": True,
                "projects": service.list_projects(),
            }
        )

    @api.get("/projects/<project_id>")
    def project_summary(project_id: str):
        summary = service.project_summary(project_id)
        return jsonify(
            {
                "ok": True,
                "project_id": project_id,
                "revision": summary["revision"],
                "result_source": summary["result_source"],
                "project": summary,
            }
        )

    @api.post("/projects/<project_id>/changes")
    def project_changes(project_id: str):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise BusinessError(
                "REQUEST_BODY_INVALID",
                "body",
                "请求体必须是 JSON 对象",
            )
        changes = body.get("changes")
        patch = body.get("patch")
        if changes is not None and not isinstance(changes, list):
            raise BusinessError(
                "REQUEST_FIELD_INVALID",
                "body.changes",
                "changes 必须是数组",
            )
        if patch is not None and not isinstance(patch, dict):
            raise BusinessError(
                "REQUEST_FIELD_INVALID",
                "body.patch",
                "patch 必须是对象",
            )
        computation = service.apply_changes(
            project_id,
            changes=changes,
            patch=patch,
        )
        state = service.state(project_id)
        payload: dict[str, Any] = {
            "ok": True,
            "project_id": project_id,
            "revision": state.engine.revision,
            "result_source": computation.result_source,
            "recompute": computation.recompute,
        }
        if body.get("verify"):
            payload["verification"] = service.verify(project_id)
        if body.get("include") == "result":
            payload["result"] = computation.result_payload(
                include_snapshot_fields=bool(body.get("include_snapshot_fields", False))
            )
        return jsonify(json_clean(payload))

    @api.post("/projects/<project_id>/full-recompute")
    def full_recompute(project_id: str):
        state = service.state(project_id)
        computation = service.force_full(project_id)
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": computation.result_source,
                    "recompute": computation.recompute,
                }
            )
        )

    @api.post("/projects/<project_id>/verify-recompute")
    def verify_recompute(project_id: str):
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    **service.verify(project_id),
                }
            )
        )

    @api.get("/projects/<project_id>/result")
    def project_result(project_id: str):
        state = service.state(project_id)
        computation = state.engine.computation
        include_fields = request.args.get("include_fields", "0") in {"1", "true", "yes"}
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": computation.result_source,
                    "recompute": computation.recompute,
                    "result": computation.result_payload(
                        include_snapshot_fields=include_fields
                    ),
                }
            )
        )

    @api.get("/projects/<project_id>/travel-times")
    def travel_times(project_id: str):
        state = service.state(project_id)
        result = state.engine.computation.result_payload(
            include_response_arrays=False
        )
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": state.engine.computation.result_source,
                    "time_base": result["time_base"],
                    "travel_times": result["travel_times"],
                    "diagnostics": result["diagnostics"],
                }
            )
        )

    @api.get("/projects/<project_id>/responses")
    def responses(project_id: str):
        state = service.state(project_id)
        computation = state.engine.computation
        result = computation.result_payload(include_response_arrays=True)
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": computation.result_source,
                    "time_base": result["time_base"],
                    "base_arrival": computation.base_arrival,
                    "response_start_time": computation.structure.response_start_time,
                    "onset_within_tolerance": computation.structure.onset_within_tolerance,
                    "set": {
                        "time": result["structure"]["time"],
                        "base_acceleration": result["amplification"]["base_acceleration"],
                        "floor_displacements": result["structure"]["floor_displacements"],
                        "story_drifts": result["structure"]["story_drifts"],
                        "drift_angles": result["structure"]["drift_angles"],
                    },
                }
            )
        )

    @api.get("/projects/<project_id>/snapshots")
    def snapshots(project_id: str):
        state = service.state(project_id)
        computation = state.engine.computation
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": computation.result_source,
                    "time_base": {
                        "id": "event_origin_seconds",
                        "unit": "s",
                    },
                    "sequence_anomalies": list(
                        computation.project.time.sequence_anomalies
                    ),
                    "snapshots": [
                        snapshot_geometry_payload(computation.project, snapshot)
                        for snapshot in computation.snapshots
                    ],
                }
            )
        )

    @api.get("/projects/<project_id>/snapshots/<snapshot_id>")
    def snapshot_detail(project_id: str, snapshot_id: str):
        state = service.state(project_id)
        computation = state.engine.computation
        snapshot = next(
            (
                item
                for item in computation.snapshots
                if item.id == snapshot_id
            ),
            None,
        )
        if snapshot is None:
            raise BusinessError(
                "SNAPSHOT_NOT_FOUND",
                "snapshot_id",
                f"快照 {snapshot_id!r} 不存在",
                {
                    "available_snapshot_ids": [
                        item.id for item in computation.snapshots
                    ]
                },
            )
        include_field = request.args.get("include_field", "1") not in {
            "0",
            "false",
            "no",
        }
        payload: dict[str, Any] = {
            "ok": True,
            "project_id": project_id,
            "revision": state.engine.revision,
            "result_source": computation.result_source,
            "snapshot": snapshot_geometry_payload(computation.project, snapshot),
        }
        if include_field:
            payload["field"] = snapshot_field_payload(computation.project, snapshot)
        comparison = next(
            (
                item
                for item in computation.comparisons
                if item["slice_id"] == snapshot_id
            ),
            None,
        )
        payload["comparison"] = comparison
        return jsonify(json_clean(payload))

    @api.get("/projects/<project_id>/comparisons")
    def comparisons(project_id: str):
        state = service.state(project_id)
        computation = state.engine.computation
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": computation.result_source,
                    "time_base": "shared_seconds_from_event_origin",
                    "comparisons": list(computation.comparisons),
                }
            )
        )

    @api.get("/projects/<project_id>/diagnostics")
    def diagnostics(project_id: str):
        state = service.state(project_id)
        computation = state.engine.computation
        return jsonify(
            json_clean(
                {
                    "ok": True,
                    "project_id": project_id,
                    "revision": state.engine.revision,
                    "result_source": computation.result_source,
                    "diagnostics": list(computation.diagnostics),
                    "acceptance": {
                        "onset_within_tolerance": bool(
                            computation.structure.onset_within_tolerance
                        ),
                        "onset_offset": computation.structure.onset_offset,
                        "base_arrival": computation.base_arrival,
                        "response_start_time": computation.structure.response_start_time,
                    },
                    "boundary_handling": computation.boundary_handling(),
                }
            )
        )

    app.register_blueprint(api)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)

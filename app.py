from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from imaging_federation.engine import (
    DEFAULT_BITWIDTHS,
    DEFAULT_BLOCK_SIZE,
    DEFAULT_FINAL_LOSS_DEVIATION,
    DEFAULT_MAX_LOSS_DEVIATION,
    DEFAULT_SPARSITY_RATES,
)
from imaging_federation.errors import ServiceError
from imaging_federation.jobs import JobManager


BASE_DIR = Path(__file__).resolve().parent


def create_app(
    *,
    base_dir: Path | None = None,
    job_dir: Path | None = None,
) -> Flask:
    app = Flask(__name__)
    root = (base_dir or BASE_DIR).resolve()
    app.config["SERVICE_ROOT"] = root
    app.config["JOB_MANAGER"] = JobManager(
        root,
        job_dir or root / "jobs",
    )
    app.json.ensure_ascii = False

    def manager() -> JobManager:
        return app.config["JOB_MANAGER"]

    @app.errorhandler(ServiceError)
    def handle_service_error(error: ServiceError):
        return jsonify({"error": error.to_dict()}), error.status_code

    @app.errorhandler(404)
    def handle_not_found(_error):
        return (
            jsonify(
                {
                    "error": {
                        "code": "not_found",
                        "message": "the requested endpoint does not exist",
                    }
                }
            ),
            404,
        )

    @app.errorhandler(405)
    def handle_method_not_allowed(_error):
        return (
            jsonify(
                {
                    "error": {
                        "code": "method_not_allowed",
                        "message": "the requested method is not allowed",
                    }
                }
            ),
            405,
        )

    @app.get("/")
    def index():
        return jsonify(
            {
                "service": "federated-segmentation-gradient-accounting",
                "schema_version": "1.0",
                "docs": "README.md",
                "endpoints": {
                    "health": "GET /health",
                    "submit": "POST /api/jobs",
                    "status": "GET /api/jobs/<job_id>",
                    "result": "GET /api/jobs/<job_id>/result",
                    "cancel": "DELETE /api/jobs/<job_id>",
                },
            }
        )

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "service": "gradient-accounting"})

    @app.get("/api/defaults")
    def defaults():
        return jsonify(
            {
                "model_spec_path": "assets/model_spec.json",
                "manifest_path": "assets/gradients_manifest.json",
                "dataset_path": "assets/dataset.npz",
                "block_size": DEFAULT_BLOCK_SIZE,
                "bitwidths": list(DEFAULT_BITWIDTHS),
                "sparsity_rates": list(DEFAULT_SPARSITY_RATES),
                "convergence_tolerance": {
                    "max_loss_deviation": DEFAULT_MAX_LOSS_DEVIATION,
                    "final_loss_deviation": DEFAULT_FINAL_LOSS_DEVIATION,
                },
                "include_block_values": True,
            }
        )

    @app.post("/api/jobs")
    def submit_job():
        body: Any = request.get_json(silent=True)
        if body is None:
            if request.get_data(cache=True):
                return (
                    jsonify(
                        {
                            "error": {
                                "code": "invalid_json",
                                "message": "request body must contain valid JSON",
                            }
                        }
                    ),
                    400,
                )
            body = {}
        if not isinstance(body, dict):
            return (
                jsonify(
                    {
                        "error": {
                            "code": "invalid_request",
                            "message": "request body must be a JSON object",
                        }
                    }
                ),
                400,
            )
        summary, created = manager().submit(body)
        payload = dict(summary)
        payload["created"] = created
        return jsonify(payload), 202 if created else 200

    @app.get("/api/jobs")
    def list_jobs():
        return jsonify({"jobs": manager().list()})

    @app.get("/api/jobs/<job_id>")
    def job_status(job_id: str):
        return jsonify(manager().summary(job_id))

    @app.get("/api/jobs/<job_id>/result")
    @app.get("/api/jobs/<job_id>/results")
    def job_result(job_id: str):
        return jsonify(manager().report(job_id))

    @app.delete("/api/jobs/<job_id>")
    @app.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id: str):
        return jsonify(manager().cancel(job_id)), 202

    return app


app = create_app()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the local gradient-compression accounting service"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--job-dir", default=os.environ.get("JOB_DIR", "jobs"))
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    application = create_app(job_dir=BASE_DIR / arguments.job_dir)
    application.run(
        host=arguments.host,
        port=arguments.port,
        debug=False,
        threaded=True,
        use_reloader=False,
    )

"""Flask diagnostics service backed exclusively by local project files."""

from __future__ import annotations

import os
from pathlib import Path

from flask import Flask, abort, jsonify, render_template

from .pipeline import project_summary
from .project import read_json

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent
DEFAULT_PROJECT_DIR = REPO_DIR / "projects" / "fixed_seed"


def create_app(project_dir: str | Path | None = None) -> Flask:
    selected = (
        Path(project_dir)
        if project_dir is not None
        else Path(os.environ.get("AUDIOBOOK_PROJECT", DEFAULT_PROJECT_DIR))
    ).resolve()
    app = Flask(
        __name__,
        template_folder=str(PACKAGE_DIR / "templates"),
        static_folder=None,
    )
    app.config["AUDIOBOOK_PROJECT"] = str(selected)

    def summary():
        if not (selected / "manifest.json").exists():
            abort(404, description=f"project manifest not found in {selected}")
        return project_summary(selected)

    @app.get("/")
    def index():
        data = summary()
        if data["analysis"] is None:
            return (
                render_template(
                    "missing_analysis.html",
                    project=str(selected),
                ),
                503,
            )
        return render_template(
            "index.html",
            project=str(selected),
            manifest=data["manifest"],
            analysis=data["analysis"],
            remix=data["remix_verification"],
        )

    @app.get("/diagnostics")
    def diagnostics():
        return index()

    @app.get("/api/health")
    def health():
        analysis = selected / "results" / "analysis.json"
        return jsonify(
            {
                "ok": (selected / "manifest.json").exists(),
                "project": str(selected),
                "analysis_ready": analysis.exists(),
            }
        )

    @app.get("/api/project")
    def api_project():
        return jsonify(summary())

    @app.get("/api/chapters/<chapter_id>")
    def api_chapter(chapter_id: str):
        data = summary()
        analysis = data["analysis"]
        if analysis is None:
            abort(404, description="analysis.json is missing")
        chapter = next(
            (item for item in analysis["chapters"] if item["id"] == chapter_id),
            None,
        )
        if chapter is None:
            abort(404, description=f"unknown chapter {chapter_id}")
        return jsonify(chapter)

    @app.get("/api/remix-verification")
    def api_remix():
        path = selected / "results" / "remix_verification.json"
        if not path.exists():
            abort(404, description="remix_verification.json is missing")
        return jsonify(read_json(path))

    return app

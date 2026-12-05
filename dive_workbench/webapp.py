"""Flask service for layout adjustment and project inspection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_file

from .constants import DATA_DIR, DEFAULT_SEED, PROJECTS_DIR, ROOT
from .generator import generate_samples
from .pipeline import (
    build_project,
    load_project,
    project_name_for_seed,
    project_summary,
    render_saved_segment,
    update_segment_layout,
)
from .revision import revise_camera


def _project_path(name: str) -> Path:
    if not name or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for character in name):
        raise ValueError("invalid project name")
    return PROJECTS_DIR / name / "project.json"


def ensure_demo_project(seed: int = DEFAULT_SEED) -> Path:
    data_root = DATA_DIR
    if not (data_root / "manifest.json").exists():
        generate_samples(seed, data_root)
    project_path = _project_path(project_name_for_seed(seed))
    if not project_path.exists():
        build_project(
            seed=seed,
            data_root=data_root,
            project_dir=project_path.parent,
            render=True,
        )
    return project_path


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_SORT_KEYS"] = False

    @app.errorhandler(Exception)
    def handle_error(error: Exception):
        status = 400 if isinstance(error, (ValueError, KeyError)) else 500
        return jsonify({"error": type(error).__name__, "message": str(error)}), status

    @app.before_request
    def ensure_project_available():
        ensure_demo_project()

    @app.get("/")
    def index():
        default_path = _project_path(project_name_for_seed(DEFAULT_SEED))
        if not default_path.exists():
            return (
                "<h1>潜水训练编排工作台</h1>"
                "<p>尚未生成工程。请运行 <code>python generate_samples.py "
                "--seed 20240601</code>，然后运行 <code>python app.py</code>。</p>"
            )
        project = load_project(default_path)
        rows = "".join(
            "<tr>"
            f"<td>{segment['id']}</td><td>{segment['label']}</td>"
            f"<td>{segment['unified']['start_s']:.3f}</td>"
            f"<td>{segment['unified']['end_s']:.3f}</td>"
            f"<td>{segment['sync']['error_ms']:.1f} ms</td>"
            f"<td>{segment['assessment']['subtitle_coverage_ratio_max']:.4f}</td>"
            f"<td>{'通过' if segment['assessment']['passes'] else '不通过'}</td>"
            "</tr>"
            for segment in project["segments"]
        )
        return (
            "<h1>潜水训练编排工作台</h1>"
            f"<p>工程：{default_path}</p>"
            "<p>布局调整接口：<code>PUT /api/projects/"
            f"{project_name_for_seed(DEFAULT_SEED)}/segments/&lt;id&gt;/layout</code></p>"
            "<table border=1 cellpadding=6><tr><th>片段</th><th>词汇</th>"
            "<th>统一开始</th><th>统一结束</th><th>同步误差</th>"
            "<th>字幕遮挡率</th><th>结论</th></tr>"
            f"{rows}</table>"
        )

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "root": str(ROOT)})

    @app.get("/api/projects")
    def list_projects():
        projects = []
        if PROJECTS_DIR.exists():
            for path in sorted(PROJECTS_DIR.glob("*/project.json")):
                try:
                    project = load_project(path)
                    projects.append(
                        {
                            "name": path.parent.name,
                            "seed": project["seed"],
                            "segments": len(project["segments"]),
                            "nonconforming": len(project["nonconforming"]),
                        }
                    )
                except Exception:
                    continue
        return jsonify({"projects": projects})

    @app.get("/api/projects/<name>")
    def project_info(name: str):
        project = load_project(_project_path(name))
        return jsonify(project_summary(project))

    @app.get("/api/projects/<name>/segments")
    def segments(name: str):
        project = load_project(_project_path(name))
        return jsonify({"segments": project["segments"]})

    @app.get("/api/projects/<name>/segments/<segment_id>")
    def segment_info(name: str, segment_id: str):
        project = load_project(_project_path(name))
        segment = next(
            (item for item in project["segments"] if item["id"] == segment_id), None
        )
        if segment is None:
            raise KeyError(f"Unknown segment {segment_id}")
        return jsonify(segment)

    @app.put("/api/projects/<name>/segments/<segment_id>/layout")
    def adjust_layout(name: str, segment_id: str):
        payload: dict[str, Any] = request.get_json(force=True)
        overrides = payload.get("layout", payload)
        segment = update_segment_layout(
            _project_path(name), segment_id, overrides
        )
        return jsonify({"segment": segment})

    @app.post("/api/projects/<name>/segments/<segment_id>/render")
    def render_segment(name: str, segment_id: str):
        payload = request.get_json(silent=True) or {}
        output = (
            Path(payload["output"])
            if payload.get("output")
            else PROJECTS_DIR / name / "exports" / segment_id
        )
        manifest = render_saved_segment(
            _project_path(name), segment_id, output
        )
        return jsonify({"output": str(output), "manifest": manifest})

    @app.get("/api/projects/<name>/segments/<segment_id>/frames/<int:frame_index>")
    def rendered_frame(name: str, segment_id: str, frame_index: int):
        project = load_project(_project_path(name))
        segment = next(
            (item for item in project["segments"] if item["id"] == segment_id), None
        )
        if segment is None or "render" not in segment:
            raise KeyError(f"Segment {segment_id} has no rendered frames")
        root = Path(project["_project_root"])
        frames = segment["render"]["frames"]
        if frame_index < 0 or frame_index >= len(frames):
            raise KeyError(f"Frame {frame_index} out of range")
        path = root / "renders" / segment_id / frames[frame_index]["path"]
        return send_file(path, mimetype="image/png")

    @app.post("/api/projects/<name>/revisions")
    def revise(name: str):
        payload = request.get_json(force=True)
        report = revise_camera(
            _project_path(name),
            payload,
            data_root=Path(payload.get("data_root", DATA_DIR)),
        )
        return jsonify(report)

    @app.post("/api/projects/build")
    def build():
        payload = request.get_json(force=True)
        seed = int(payload.get("seed", DEFAULT_SEED))
        project_dir = PROJECTS_DIR / project_name_for_seed(seed)
        project = build_project(
            seed=seed,
            data_root=Path(payload.get("data_root", DATA_DIR)),
            project_dir=project_dir,
            render=bool(payload.get("render", True)),
        )
        return jsonify(project_summary(project))

    return app

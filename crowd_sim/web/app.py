"""本地 Flask 交互视图：俯视回放、事件高亮、状态回查与重放确认。"""

from __future__ import annotations

import os

from flask import Flask, jsonify, render_template, request

from ..database import SimulationDatabase
from ..replay import replay_check
from ..scene import SceneValidationError, load_scene_file
from ..simulator import CrowdSimulator, state_hash


def create_app(db_path: str, default_scene_path: str) -> Flask:
    app = Flask(
        __name__,
        template_folder=os.path.join(os.path.dirname(__file__), "templates"),
        static_folder=os.path.join(os.path.dirname(__file__), "static"),
    )
    app.config["DB_PATH"] = db_path
    app.config["SCENE_PATH"] = default_scene_path

    def database() -> SimulationDatabase:
        return SimulationDatabase(app.config["DB_PATH"])

    def resolve_run_id(run_id_raw: str | None) -> int:
        if run_id_raw:
            return int(run_id_raw)
        with database() as db:
            latest = db.latest_run_id()
        if latest is None:
            raise LookupError("数据库中尚无推演记录，请先运行 run 或 /api/run")
        return latest

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/scene")
    def scene_detail():
        scene = load_scene_file(app.config["SCENE_PATH"])
        return jsonify(scene.to_dict())

    @app.get("/api/runs")
    def runs():
        with database() as db:
            return jsonify(db.list_runs())

    @app.post("/api/run")
    def execute_run():
        scene = load_scene_file(app.config["SCENE_PATH"])
        simulator = CrowdSimulator(scene)
        frames = simulator.run()
        digest = state_hash(frames)
        label = request.json.get("label", "web-run") if request.is_json else "web-run"
        with database() as db:
            run_id = db.save_run(scene, frames, digest, label=label)
        return jsonify({"run_id": run_id, "frame_count": len(frames), "state_hash": digest})

    @app.get("/api/frame/<int:frame>")
    def frame_detail(frame: int):
        run_id = resolve_run_id(request.args.get("run_id"))
        with database() as db:
            payload = db.get_frame(run_id, frame)
            run = db.get_run(run_id)
        if payload is None:
            return jsonify({"error": f"run {run_id} 中不存在帧 {frame}"}), 404
        payload["run"] = run
        return jsonify(payload)

    @app.get("/api/agent/<agent_id>")
    def agent_detail(agent_id: str):
        run_id = resolve_run_id(request.args.get("run_id"))
        frame_raw = request.args.get("frame")
        with database() as db:
            if frame_raw is not None:
                payload = db.get_agent_frame(run_id, agent_id, int(frame_raw))
                if payload is None:
                    return jsonify({"error": "未找到对应记录员帧状态"}), 404
                return jsonify(payload)
            return jsonify(db.get_agent_frames(run_id, agent_id))

    @app.get("/api/event/<int:event_id>")
    def event_detail(event_id: int):
        run_id = resolve_run_id(request.args.get("run_id"))
        with database() as db:
            payload = db.get_event(run_id, event_id)
        if payload is None:
            return jsonify({"error": f"未找到事件 {event_id}"}), 404
        return jsonify(payload)

    @app.get("/api/events")
    def events():
        run_id = resolve_run_id(request.args.get("run_id"))
        kind = request.args.get("kind")
        with database() as db:
            return jsonify(db.list_events(run_id, kind))

    @app.get("/api/replay")
    def replay():
        scene = load_scene_file(app.config["SCENE_PATH"])
        return jsonify(replay_check(scene))

    @app.post("/api/recompute")
    def recompute():
        """对当前场景做局部参数调整，重新推演并持久化为新 run。"""
        payload = request.get_json(force=True)
        adjustments = payload.get("adjustments", {})
        label = payload.get("label", "recompute")
        from ..replay import recompute as run_recompute

        scene = load_scene_file(app.config["SCENE_PATH"])
        try:
            adjusted, _, frames = run_recompute(scene, adjustments)
        except SceneValidationError as exc:
            return jsonify({"error": "调整后场景非法，已拒绝推进", "details": exc.errors}), 400
        digest = state_hash(frames)
        with database() as db:
            run_id = db.save_run(adjusted, frames, digest, label=label)
        return jsonify(
            {
                "run_id": run_id,
                "frame_count": len(frames),
                "state_hash": digest,
                "adjusted_scene": adjusted.to_dict(),
            }
        )

    @app.errorhandler(SceneValidationError)
    def handle_invalid_scene(exc: SceneValidationError):
        return jsonify({"error": "场景非法，拒绝帧推进", "details": exc.errors}), 400

    return app

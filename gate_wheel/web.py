from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from flask import Flask, abort, jsonify, render_template

from .errors import GateWheelError
from .models import WheelConfig
from .storage import StateStore


def read_trace(db_path: str | Path) -> dict[str, Any]:
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'config'").fetchone()
        if row is None:
            raise ValueError("state database has no wheel config")
        config = json.loads(row["value"])
    finally:
        conn.close()
    wheel = WheelConfig(
        slots=int(config["slots"]),
        tick_minutes=int(config["tick_minutes"]),
        start_minute=int(config.get("start_minute", 0)),
        initial_pointer=int(config.get("initial_pointer", 0)),
    )
    with StateStore.open(path, wheel) as store:
        return store.build_trace()


def create_app(db_path: str | Path) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = str(Path(db_path))

    @app.get("/")
    def dashboard():
        try:
            trace = read_trace(app.config["DB_PATH"])
        except (FileNotFoundError, ValueError, sqlite3.Error, GateWheelError) as exc:
            return (
                render_template(
                    "dashboard.html",
                    trace=None,
                    error=str(exc),
                ),
                503,
            )
        return render_template("dashboard.html", trace=trace, error=None)

    @app.get("/api/trace")
    def api_trace():
        try:
            return jsonify(read_trace(app.config["DB_PATH"]))
        except (FileNotFoundError, ValueError, sqlite3.Error, GateWheelError) as exc:
            return jsonify({"ok": False, "code": "E_EVENT", "message": str(exc)}), 503

    @app.get("/api/summary")
    def api_summary():
        try:
            trace = read_trace(app.config["DB_PATH"])
        except (FileNotFoundError, ValueError, sqlite3.Error, GateWheelError) as exc:
            return jsonify({"ok": False, "code": "E_EVENT", "message": str(exc)}), 503
        return jsonify(
            {
                "ok": True,
                "config": trace["config"],
                "final_state": trace["final_state"],
                "summary": trace["summary"],
                "verification": trace["verification"],
            }
        )

    @app.get("/api/steps/<int:step_seq>")
    def api_step(step_seq: int):
        try:
            trace = read_trace(app.config["DB_PATH"])
        except (FileNotFoundError, ValueError, sqlite3.Error, GateWheelError) as exc:
            return jsonify({"ok": False, "code": "E_EVENT", "message": str(exc)}), 503
        for step in trace["steps"]:
            if step["seq"] == step_seq:
                return jsonify(step)
        abort(404)

    @app.get("/api/messages")
    def api_messages():
        try:
            trace = read_trace(app.config["DB_PATH"])
        except (FileNotFoundError, ValueError, sqlite3.Error, GateWheelError) as exc:
            return jsonify({"ok": False, "code": "E_EVENT", "message": str(exc)}), 503
        return jsonify({"ok": True, "messages": trace["messages"], "slots": trace["slots"]})

    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True})

    return app


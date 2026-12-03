"""Flask interactive diagnostic view and JSON API.

Serves a single-page overlay (denoised AO + contact shadow + coloured
occlusion boundaries + constructed anchors + truth-deviation markers) and
endpoints for session state, per-pixel sample-direction traces and ASCII.
The frontend is vanilla JS with no external/network dependencies.
"""

from __future__ import annotations

import base64
import os
import threading
from typing import Any

import numpy as np
from flask import Flask, jsonify, render_template, request, Response

from .ao import trace_pixel
from .ascii_view import render_from_cache_bundle
from .config import DEFAULT_DB_PATH, DEFAULT_RUN_DIR, SOURCE_NAMES
from .geometry import encode_uint8_array
from .pipeline import SESSION_REGISTRY, load_run_cache
from .storage import StationStore

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

_BUNDLE_CACHE: dict[str, dict[str, Any]] = {}
_BUNDLE_LOCK = threading.Lock()


def _b64_u8(array: np.ndarray) -> str:
    return base64.b64encode(np.asarray(array, dtype=np.uint8).tobytes()).decode("ascii")


def get_bundle(sid: str, run_dir: str = DEFAULT_RUN_DIR) -> dict[str, Any] | None:
    with _BUNDLE_LOCK:
        if sid in _BUNDLE_CACHE:
            return _BUNDLE_CACHE[sid]
    bundle = load_run_cache(sid, run_dir)
    if bundle is not None:
        with _BUNDLE_LOCK:
            _BUNDLE_CACHE[sid] = bundle
    return bundle


def create_app(run_dir: str = DEFAULT_RUN_DIR, db_path: str = DEFAULT_DB_PATH) -> Flask:
    app = Flask(
        __name__,
        template_folder=os.path.join(WEB_DIR, "templates"),
        static_folder=os.path.join(WEB_DIR, "static"),
    )
    app.config["RUN_DIR"] = run_dir
    app.config["DB_PATH"] = db_path

    def store() -> StationStore:
        return StationStore(app.config["DB_PATH"])

    @app.route("/")
    def index() -> str:
        return render_template("index.html")

    @app.route("/api/health")
    def health() -> Any:
        info: dict[str, Any] = {"ok": True, "run_dir": run_dir}
        try:
            with store() as st:
                info["db"] = st.db_fingerprint()
                info["stations"] = [s["station_id"] for s in st.list_stations()]
        except Exception as exc:  # pragma: no cover - db optional for web
            info["db_error"] = str(exc)
        return jsonify(info)

    @app.route("/api/sessions")
    def api_sessions() -> Any:
        committed: dict[tuple[str, str], dict[str, Any]] = {}
        try:
            with store() as st:
                for row in st.list_results():
                    committed[(row["station_id"], row["view"])] = row
        except Exception:
            pass
        sessions = []
        for sid, reg in SESSION_REGISTRY.items():
            bundle = get_bundle(sid, run_dir)
            meta = bundle["meta"] if bundle else None
            truth = (meta or {}).get("truth", [])
            sessions.append({
                "sid": sid,
                "label": reg["label"],
                "station": reg["station"],
                "view_type": reg["view_type"],
                "cache_ready": bundle is not None,
                "truth_probes": len(truth),
                "truth_pass": sum(1 for t in truth if t.get("within_tolerance")),
                "truth_total": len(truth),
                "committed": bool(committed.get((reg["station"], sid))),
                "boundary_components": (meta or {}).get("boundaries", {}).get("kept_components", 0),
            })
        return jsonify({"sessions": sessions, "source_names": {str(k): v for k, v in SOURCE_NAMES.items()}})

    @app.route("/api/state")
    def api_state() -> Any:
        sid = request.args.get("sid", "st03_closeup")
        bundle = get_bundle(sid, run_dir)
        if bundle is None:
            return jsonify({"error": "cache_missing", "sid": sid,
                            "hint": "run `python run_cave.py bootstrap` or `python run_cave.py run --sid " + sid + "`"}), 404
        data = bundle["arrays"]
        meta = bundle["meta"]
        h, w = meta["camera"]["height"], meta["camera"]["width"]
        ao_den = np.clip(data["ao_denoised"], 0, 1)
        ao_raw = np.clip(data["ao_raw"], 0, 1)
        payload = {
            "sid": sid,
            "width": w,
            "height": h,
            "layers": {
                "ao_den_u8": _b64_u8((ao_den * 255).astype(np.uint8)),
                "ao_raw_u8": _b64_u8((ao_raw * 255).astype(np.uint8)),
                "contact_u8": _b64_u8(data["contact"].astype(np.uint8) * 255),
                "source_u8": encode_uint8_array(data["boundary_source"]),
                "valid_u8": _b64_u8(data["valid"].astype(np.uint8) * 255),
            },
            "meta": meta,
        }
        return jsonify(payload)

    @app.route("/api/pixel")
    def api_pixel() -> Any:
        sid = request.args.get("sid", "st03_closeup")
        x = int(request.args.get("x", 0))
        y = int(request.args.get("y", 0))
        bundle = get_bundle(sid, run_dir)
        if bundle is None:
            return jsonify({"error": "cache_missing"}), 404
        meta = bundle["meta"]
        cfg = Config_from_meta(meta["config"])
        trace = trace_pixel(bundle["buf"], cfg, x, y)
        truth_match = None
        for row in meta.get("truth", []):
            if row["pixel"] == [x, y]:
                truth_match = row
                break
        from .config import DEGEN_REASONS
        trace["truth"] = truth_match
        trace["degen_reasons"] = [
            reason for bit, reason in (
                (1, DEGEN_REASONS[1]), (2, DEGEN_REASONS[2]), (4, DEGEN_REASONS[3]))
            if int(trace.get("degen_bits", 0)) & bit
        ]
        trace["tag_name"] = {0: "main_passage", 1: "recess", 2: "protruding_rock",
                              3: "branch_entrance", 4: "satellite_rock"}.get(trace.get("tag", -1), "none")
        return jsonify(trace)

    @app.route("/api/ascii")
    def api_ascii() -> Response:
        sid = request.args.get("sid", "st03_closeup")
        width = int(request.args.get("width", 100))
        bundle = get_bundle(sid, run_dir)
        if bundle is None:
            return Response("cache missing; run bootstrap first", status=404, mimetype="text/plain")
        return Response(render_from_cache_bundle(bundle, width=width), mimetype="text/plain; charset=utf-8")

    return app


def Config_from_meta(cfg_dict: dict[str, Any]) -> Config:
    from .config import Config

    return Config(**{k: v for k, v in cfg_dict.items() if k in Config.__dataclass_fields__})


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Cave AO diagnostic Flask server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--run-dir", default=DEFAULT_RUN_DIR)
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    args = parser.parse_args()
    app = create_app(args.run_dir, args.db)
    print(f"[cave-survey] diagnostic view: http://{args.host}:{args.port}/")
    app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()

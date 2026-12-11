"""Flask query service for sample and station attribution."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request


def _read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _int(value: str) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


class ResultStore:
    def __init__(self, result_dir: str | Path = "results") -> None:
        self.result_dir = Path(result_dir)
        self.class_labels: list[str] = []
        self.summary: dict[str, Any] = {}
        self.records_by_sample: dict[str, list[dict[str, Any]]] = {}
        self.stations: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        summary_path = self.result_dir / "summary.json"
        if summary_path.exists():
            self.summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.class_labels = list(self.summary.get("class_labels", []))

        records_path = self.result_dir / "records.tsv"
        if not records_path.exists():
            return
        rows = _read_tsv(records_path)
        if rows:
            p_columns = sorted(
                (key for key in rows[0] if key.startswith("p_")),
                key=lambda key: int(key.split("_", 1)[1]),
            )
            if not self.class_labels:
                self.class_labels = [f"class_{index}" for index in range(len(p_columns))]
            for row in rows:
                record = {
                    "sample_id": row["sample_id"],
                    "station_id": row["station_id"],
                    "depth_band": row["depth_band"],
                    "arrival_seq": _int(row.get("arrival_seq", "0")),
                    "status": row.get("status", ""),
                    "status_reason": row.get("status_reason", ""),
                    "category": row.get("category") or None,
                    "window_id": row.get("window_id") or None,
                    "valid_positions": _int(row.get("valid_positions", "0")),
                    "used_bins": _int(row.get("used_bins", "0")),
                    "padding_ratio": _float(row.get("padding_ratio", "0")),
                    "weight": _float(row.get("sample_weight", "0")),
                    "effective_weight": _float(row.get("effective_weight", "0")),
                    "valid_weight_sum": _float(row.get("valid_weight_sum", "0")),
                    "copy_count": _int(row.get("copy_count", "1")),
                    "probabilities": {
                        label: _float(row.get(f"p_{index}", "0"))
                        for index, label in enumerate(self.class_labels)
                    },
                    "contributes": bool(row.get("window_id")),
                }
                self.records_by_sample.setdefault(row["sample_id"], []).append(record)

        stations_path = self.result_dir / "stations.tsv"
        if not stations_path.exists():
            return
        for row in _read_tsv(stations_path):
            station_id = row["station_id"]
            p_columns = sorted(
                (key for key in row if key.startswith("share_")),
                key=lambda key: int(key.split("_", 1)[1]),
            )
            # Do not assume share keys are always named share_N if a custom
            # writer omitted them; p_ columns are the canonical fallback.
            if not p_columns:
                p_columns = sorted(
                    (key for key in row if key.startswith("p_")),
                    key=lambda key: int(key.split("_", 1)[1]),
                )
            labels = self.class_labels or [
                f"class_{index}" for index in range(len(p_columns))
            ]
            self.stations[station_id] = {
                "station_id": station_id,
                "record_count": _int(row.get("record_count", "0")),
                "rejected_count": _int(row.get("rejected_count", "0")),
                "void_count": _int(row.get("void_count", "0")),
                "total_weight": _float(row.get("total_weight", "0")),
                "valid_positions": _int(row.get("valid_positions", "0")),
                "position_weight": _float(row.get("position_weight", "0")),
                "empty": bool(_int(row.get("empty", "0"))),
                "small_sample": bool(_int(row.get("small_sample", "0"))),
                "note": row.get("note", ""),
                "shares": {
                    label: _float(row.get(f"share_{index}", "0"))
                    for index, label in enumerate(labels)
                },
                "class_counts": {
                    label: _int(row.get(f"class_count_{index}", "0"))
                    for index, label in enumerate(labels)
                },
                "vote_shares": {
                    label: _float(row.get(f"vote_share_{index}", "0"))
                    for index, label in enumerate(labels)
                },
            }

    def sample(self, sample_id: str) -> dict[str, Any] | None:
        matches = self.records_by_sample.get(sample_id)
        if not matches:
            return None
        return {
            "sample_id": sample_id,
            "match_count": len(matches),
            "matches": matches,
            "record": matches[0],
        }

    def station(self, station_id: str) -> dict[str, Any] | None:
        return self.stations.get(station_id)


INDEX_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>验潮归口查询</title>
<style>
body{font:15px/1.6 system-ui,sans-serif;max-width:880px;margin:40px auto;padding:0 20px;color:#18323d}
input{width:260px;padding:7px}button{padding:7px 14px}pre{background:#f4f8f9;padding:16px;overflow:auto}
</style></head><body>
<h1>验潮归口查询</h1>
<p>查询样本编号或站位编号，查看累积窗口、有效位置计权、类别概率与处置原因。</p>
<p>样本 <input id="sample" placeholder="例如 S000001">
<button onclick="lookup('samples',document.getElementById('sample').value)">查询样本</button></p>
<p>站位 <input id="station" placeholder="例如 ST001">
<button onclick="lookup('stations',document.getElementById('station').value)">查询站位</button></p>
<pre id="out">等待查询。</pre>
<script>
async function lookup(kind,id){if(!id)return;const r=await fetch('/api/'+kind+'/'+encodeURIComponent(id));
document.getElementById('out').textContent=JSON.stringify(await r.json(),null,2);}
</script></body></html>"""


def create_app(result_dir: str | Path = "results") -> Flask:
    app = Flask(__name__)
    store = ResultStore(result_dir)
    app.config["RESULT_STORE"] = store

    @app.get("/")
    def index() -> str:
        return INDEX_HTML

    @app.get("/health")
    def health() -> Any:
        return jsonify(
            {
                "status": "ok",
                "result_dir": str(store.result_dir),
                "sample_count": len(store.records_by_sample),
                "station_count": len(store.stations),
            }
        )

    @app.get("/api/samples/<path:sample_id>")
    @app.get("/samples/<path:sample_id>")
    def sample(sample_id: str) -> Any:
        result = store.sample(sample_id)
        if result is None:
            return jsonify({"error": "sample_not_found", "sample_id": sample_id}), 404
        return jsonify(result)

    @app.get("/api/stations/<path:station_id>")
    @app.get("/stations/<path:station_id>")
    def station(station_id: str) -> Any:
        result = store.station(station_id)
        if result is None:
            return jsonify({"error": "station_not_found", "station_id": station_id}), 404
        return jsonify(result)

    @app.get("/api/summary")
    def summary() -> Any:
        return jsonify(store.summary)

    @app.errorhandler(404)
    def not_found(_: Any) -> Any:
        return jsonify({"error": "not_found", "path": request.path}), 404

    return app


app = create_app()

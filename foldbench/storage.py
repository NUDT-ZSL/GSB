"""SQLite version persistence for affine params, metrics and preview PNGs."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from PIL import Image

from .config import resolve_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    version_label TEXT,
    created_at TEXT NOT NULL,
    edit_summary TEXT,
    config_json TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    tolerances_json TEXT NOT NULL,
    consistency_json TEXT,
    defect_count INTEGER DEFAULT 0,
    defect_summary_json TEXT
);
CREATE TABLE IF NOT EXISTS panel_results (
    version_id INTEGER NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    panel_id TEXT NOT NULL,
    panel_name TEXT,
    affine_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    preview_png BLOB,
    preview_hash TEXT,
    tile_width INTEGER,
    tile_height INTEGER,
    PRIMARY KEY (version_id, panel_id)
);
CREATE TABLE IF NOT EXISTS defects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    seq INTEGER,
    defect_id TEXT,
    panel_id TEXT,
    panel_name TEXT,
    region_id TEXT,
    region_label TEXT,
    reg_id TEXT,
    defect_class TEXT,
    class_label TEXT,
    direction_label TEXT,
    metric_name TEXT,
    value REAL,
    measured REAL,
    limit_value REAL,
    excess REAL,
    unit TEXT,
    attribution TEXT
);
CREATE INDEX IF NOT EXISTS idx_defects_version ON defects(version_id);
CREATE INDEX IF NOT EXISTS idx_versions_project ON versions(project_id, id);
"""


def _json_default(value: Any):
    import numpy as np
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (Image.Image,)):
        return None
    raise TypeError(f"not JSON serializable: {type(value)}")


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1, default=_json_default, sort_keys=False)


class VersionStore:
    """Local SQLite store; one row per saved recompute version."""

    def __init__(self, db_path: str):
        self.db_path = resolve_path(db_path) if not os.path.isabs(db_path) else db_path
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ save
    def save_version(self, *, project_id: str, cfg: Dict[str, Any], spec: Dict[str, Any],
                     tolerances: Dict[str, float], panels: Dict[str, Dict[str, Any]],
                     defects: List[Dict[str, Any]], consistency: Optional[Dict[str, Any]],
                     label: str = "", edit_summary: str = "") -> int:
        created_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        summary = {
            "total": len(defects),
            "by_class": {
                "offset": sum(1 for d in defects if d["class"] == "offset"),
                "stretch": sum(1 for d in defects if d["class"] == "stretch"),
                "residual": sum(1 for d in defects if d["class"] == "residual"),
            },
            "panels": sorted({d["panel_id"] for d in defects}),
        }
        cur = self.conn.execute(
            """INSERT INTO versions
               (project_id, version_label, created_at, edit_summary, config_json,
                spec_json, tolerances_json, consistency_json, defect_count, defect_summary_json)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (project_id, label, created_at, edit_summary,
             dumps_json({k: v for k, v in cfg.items() if not k.startswith("_")}),
             dumps_json(spec), dumps_json(tolerances),
             dumps_json(consistency) if consistency is not None else None,
             len(defects), dumps_json(summary)),
        )
        version_id = int(cur.lastrowid)
        for pid, panel in panels.items():
            metrics = {
                "registrations": panel.get("registrations", []),
                "marks": panel.get("marks", []),
            }
            png_blob = panel.get("preview_png", b"") or b""
            self.conn.execute(
                """INSERT INTO panel_results
                   (version_id, panel_id, panel_name, affine_json, metrics_json,
                    summary_json, preview_png, preview_hash, tile_width, tile_height)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (version_id, pid, panel.get("panel_name", pid),
                 dumps_json(panel.get("affine", {})), dumps_json(metrics),
                 dumps_json(panel.get("summary", {})),
                 png_blob if png_blob else None,
                 panel.get("preview_hash", ""),
                 panel.get("tile_size", [0, 0])[0],
                 panel.get("tile_size", [0, 0])[1]),
            )
        for defect in defects:
            self.conn.execute(
                """INSERT INTO defects
                   (version_id, seq, defect_id, panel_id, panel_name, region_id,
                    region_label, reg_id, defect_class, class_label, direction_label,
                    metric_name, value, measured, limit_value, excess, unit, attribution)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (version_id, defect.get("seq"), defect.get("defect_id"),
                 defect.get("panel_id"), defect.get("panel_name"),
                 defect.get("region_id"), defect.get("region_label"),
                 defect.get("reg_id"), defect.get("class"), defect.get("class_label"),
                 defect.get("direction_label"), defect.get("metric_name"),
                 defect.get("value"), defect.get("measured"), defect.get("limit"),
                 defect.get("excess"), defect.get("unit"), defect.get("attribution")),
            )
        self.conn.commit()
        return version_id

    # ------------------------------------------------------------------ read
    def list_versions(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if project_id is None:
            rows = self.conn.execute(
                "SELECT * FROM versions ORDER BY id DESC").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM versions WHERE project_id=? ORDER BY id DESC", (project_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["defect_summary"] = json.loads(item.pop("defect_summary_json") or "{}")
            item["tolerances"] = json.loads(item["tolerances_json"])
            item["consistency"] = json.loads(item["consistency_json"]) if item["consistency_json"] else None
            result.append(item)
        return result

    def latest_version_id(self, project_id: str = "aurora_carton") -> Optional[int]:
        row = self.conn.execute(
            "SELECT MAX(id) AS mid FROM versions WHERE project_id=?", (project_id,)).fetchone()
        return int(row["mid"]) if row and row["mid"] is not None else None

    def load_version(self, version_id: int) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
        if row is None:
            raise KeyError(f"version {version_id} not found")
        version = dict(row)
        version["spec"] = json.loads(version.pop("spec_json"))
        version["config"] = json.loads(version.pop("config_json"))
        version["tolerances"] = json.loads(version.pop("tolerances_json"))
        version["consistency"] = json.loads(version["consistency_json"]) if version["consistency_json"] else None
        version["defect_summary"] = json.loads(version.pop("defect_summary_json") or "{}")

        panel_rows = self.conn.execute(
            "SELECT * FROM panel_results WHERE version_id=? ORDER BY panel_id", (version_id,)).fetchall()
        panels: Dict[str, Dict[str, Any]] = {}
        for pr in panel_rows:
            metrics = json.loads(pr["metrics_json"])
            preview = None
            if pr["preview_png"]:
                import io
                preview = Image.open(io.BytesIO(pr["preview_png"])).convert("RGBA")
            panels[pr["panel_id"]] = {
                "panel_id": pr["panel_id"],
                "panel_name": pr["panel_name"],
                "affine": json.loads(pr["affine_json"]),
                "registrations": metrics.get("registrations", []),
                "marks": metrics.get("marks", []),
                "summary": json.loads(pr["summary_json"]),
                "preview_image": preview,
                "preview_png": bytes(pr["preview_png"]) if pr["preview_png"] else b"",
                "preview_hash": pr["preview_hash"],
                "tile_size": [pr["tile_width"] or 0, pr["tile_height"] or 0],
            }
        defect_rows = self.conn.execute(
            "SELECT * FROM defects WHERE version_id=? ORDER BY seq", (version_id,)).fetchall()
        defects = [dict(d) for d in defect_rows]
        for d in defects:
            d["limit"] = d.pop("limit_value")
            d["class"] = d.pop("defect_class")
            d.setdefault("direction", d.get("direction_label", ""))
            if d["class"] == "residual" and str(d.get("region_id", "")).startswith("M_"):
                d["region_kind"] = "mark"
        return {"version": version, "panels": panels, "defects": defects}

    # ------------------------------------------------------------------ diff
    def diff_versions(self, version_a: int, version_b: int) -> Dict[str, Any]:
        """Compare offsets / stretch / mark residuals and defect panel sets."""
        va = self.load_version(version_a)
        vb = self.load_version(version_b)
        a_panels, b_panels = va["panels"], vb["panels"]

        panel_deltas: List[Dict[str, Any]] = []
        for pid in sorted(set(a_panels) | set(b_panels)):
            pa = a_panels.get(pid)
            pb = b_panels.get(pid)
            reg_a = {m["reg_id"]: m for m in (pa["registrations"] if pa else [])}
            reg_b = {m["reg_id"]: m for m in (pb["registrations"] if pb else [])}
            reg_deltas = []
            for rid in sorted(set(reg_a) | set(reg_b)):
                ma, mb = reg_a.get(rid), reg_b.get(rid)
                fields = {}
                for key in ("offset_u_px", "offset_v_px", "stretch_u", "stretch_v"):
                    av = float(ma[key]) if ma and key in ma else None
                    bv = float(mb[key]) if mb and key in mb else None
                    if av is not None and bv is not None:
                        fields[key] = {"a": av, "b": bv, "delta": round(bv - av, 5)}
                if fields and any(abs(f["delta"]) > 1e-9 for f in fields.values()):
                    reg_deltas.append({"reg_id": rid, "region_id": (mb or ma).get("region_id"),
                                       "panel_id": pid, "fields": fields})
            mark_a = {m["mark_id"]: m for m in (pa["marks"] if pa else [])}
            mark_b = {m["mark_id"]: m for m in (pb["marks"] if pb else [])}
            mark_deltas = []
            for mid in sorted(set(mark_a) | set(mark_b)):
                ra = mark_a.get(mid, {}).get("residual_px")
                rb = mark_b.get(mid, {}).get("residual_px")
                if ra is not None and rb is not None and abs(rb - ra) > 1e-9:
                    mark_deltas.append({"mark_id": mid, "panel_id": pid,
                                       "a": ra, "b": rb, "delta": round(rb - ra, 4)})
            aff_a = (pa or {}).get("affine", {})
            aff_b = (pb or {}).get("affine", {})
            affine_changed = any(abs(float(aff_a.get(k, 0)) - float(aff_b.get(k, 0))) > 1e-9
                                 for k in ("a", "b", "c", "d", "e", "f"))
            panel_deltas.append({
                "panel_id": pid,
                "affine_changed": affine_changed,
                "registration_deltas": reg_deltas,
                "mark_deltas": mark_deltas,
            })

        defects_a = va["defects"]
        defects_b = vb["defects"]
        set_a = {d["panel_id"] for d in defects_a}
        set_b = {d["panel_id"] for d in defects_b}
        class_counts_a = va["version"]["defect_summary"].get("by_class", {})
        class_counts_b = vb["version"]["defect_summary"].get("by_class", {})
        defect_keys_a = {d["defect_id"] for d in defects_a}
        defect_keys_b = {d["defect_id"] for d in defects_b}

        return {
            "version_a": version_a,
            "version_b": version_b,
            "label_a": va["version"].get("version_label"),
            "label_b": vb["version"].get("version_label"),
            "panel_deltas": panel_deltas,
            "defect_panel_set_a": sorted(set_a),
            "defect_panel_set_b": sorted(set_b),
            "defect_panels_added": sorted(set_b - set_a),
            "defect_panels_removed": sorted(set_a - set_b),
            "defect_ids_added": sorted(defect_keys_b - defect_keys_a),
            "defect_ids_removed": sorted(defect_keys_a - defect_keys_b),
            "class_counts_a": class_counts_a,
            "class_counts_b": class_counts_b,
            "improved": len(defect_keys_b) < len(defect_keys_a),
        }

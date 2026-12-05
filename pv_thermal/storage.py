from __future__ import annotations

import hashlib
import io
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .types import ComponentResult


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _component_meta(component: ComponentResult) -> dict[str, Any]:
    frames_meta = []
    for result in component.frames:
        params = dict(result.correction_params)
        frames_meta.append(
            {
                "frame_index": int(result.truth.frame_index),
                "power_kw": float(result.truth.power_kw),
                "power_low": bool(result.power_low),
                "mean_c": float(result.corrected_mk.mean() / 1000.0),
                "zero_frame": bool(result.zero_frame),
                "fit_fallback": bool(result.fit_fallback),
                "shadow_hit_rate": float(result.shadow_hit_rate),
                "estimated_pixels": int(result.shadow_mask.sum()),
                "annotated_pixels": int(result.truth.shadow_annotation.sum()),
                "shadow_drop_c": float(result.shadow_drop_est_c),
                "shadow_direction_deg": float(result.shadow_direction_deg),
                "shadow_polygon": [[int(x), int(y)] for x, y in result.shadow_polygon],
                "gain_truth_peak": float(result.truth.vignette_peak_truth),
                "gain_truth_offset": list(result.truth.vignette_offset_truth),
                "shadow_annotation_bbox": _bbox(result.truth.shadow_annotation),
                "correction_params": params,
            }
        )
    return {
        "component_id": component.component_id,
        "metrics": dict(component.metrics),
        "gain_parameters": dict(component.gain_parameters),
        "validation": dict(component.validation),
        "review_items": [item.to_dict() for item in component.review_items],
        "shadow_summaries": list(component.shadow_summaries),
        "fallback_frames": int(component.fallback_frames),
        "zero_frames": int(component.zero_frames),
        "reused": bool(component.reused),
        "frames": frames_meta,
    }


def _bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def serialize_component(component: ComponentResult) -> bytes:
    meta = _component_meta(component)
    frames = component.frames
    corr = np.stack([frame.corrected_mk for frame in frames], axis=0).astype(np.int32)
    desh = np.stack([frame.deshadowed_mk for frame in frames], axis=0).astype(np.int32)
    masks = np.stack([frame.shadow_mask.astype(np.uint8) for frame in frames], axis=0)
    gains = np.stack([frame.gain_field.astype(np.float32) for frame in frames], axis=0)
    raw = np.stack([frame.truth.raw_mk for frame in frames], axis=0).astype(np.int32)
    truth_masks = np.stack(
        [frame.truth.shadow_annotation.astype(np.uint8) for frame in frames], axis=0
    )
    truth_gain = np.stack([frame.truth.gain_truth.astype(np.float32) for frame in frames], axis=0)
    buffer = io.BytesIO()
    np.savez_compressed(
        buffer,
        meta=np.asarray(json.dumps(_json_safe(meta), ensure_ascii=False)),
        corrected=np.asarray(corr),
        deshadowed=np.asarray(desh),
        shadow_masks=np.asarray(masks),
        gain_fields=np.asarray(gains),
        raw_mk=np.asarray(raw),
        truth_masks=np.asarray(truth_masks),
        truth_gain=np.asarray(truth_gain),
        corrected_mean_mk=np.asarray(component.corrected_mean_mk),
        deshadowed_mean_mk=np.asarray(component.deshadowed_mean_mk),
    )
    return buffer.getvalue()


def deserialize_component(payload: bytes) -> dict[str, Any]:
    with np.load(io.BytesIO(payload), allow_pickle=False) as archive:
        meta = json.loads(str(archive["meta"].item()))
        arrays = {
            "corrected": np.asarray(archive["corrected"]),
            "deshadowed": np.asarray(archive["deshadowed"]),
            "shadow_masks": np.asarray(archive["shadow_masks"]),
            "gain_fields": np.asarray(archive["gain_fields"]),
            "raw_mk": np.asarray(archive["raw_mk"]),
            "truth_masks": np.asarray(archive["truth_masks"]),
            "truth_gain": np.asarray(archive["truth_gain"]),
            "corrected_mean_mk": np.asarray(archive["corrected_mean_mk"]),
            "deshadowed_mean_mk": np.asarray(archive["deshadowed_mean_mk"]),
        }
    return {"meta": meta, "arrays": arrays}


def parameter_hash(payload: Any) -> str:
    encoded = json.dumps(_json_safe(payload), sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class InspectionStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self._initialize()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "InspectionStore":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.connection.close()

    def _initialize(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT UNIQUE NOT NULL,
            seed INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            mode TEXT NOT NULL,
            config_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS components (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL,
            component_id TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            gain_parameters_json TEXT NOT NULL,
            validation_json TEXT NOT NULL,
            review_json TEXT NOT NULL,
            gain_truth_peak REAL NOT NULL,
            gain_est_peak REAL NOT NULL,
            gain_offset_x REAL NOT NULL,
            gain_offset_y REAL NOT NULL,
            std_mk REAL NOT NULL,
            range_mk REAL NOT NULL,
            skew REAL NOT NULL,
            severity REAL NOT NULL,
            fallback_frames INTEGER NOT NULL,
            zero_frames INTEGER NOT NULL,
            reused INTEGER NOT NULL DEFAULT 0,
            UNIQUE(batch_code, component_id)
        );
        CREATE TABLE IF NOT EXISTS frames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL,
            component_id TEXT NOT NULL,
            frame_index INTEGER NOT NULL,
            power_kw REAL NOT NULL,
            power_low INTEGER NOT NULL,
            zero_frame INTEGER NOT NULL,
            fit_fallback INTEGER NOT NULL,
            gain_peak_est REAL NOT NULL,
            gain_offset_x REAL NOT NULL,
            gain_offset_y REAL NOT NULL,
            gain_coefficients_json TEXT NOT NULL,
            fit_residual REAL NOT NULL,
            shadow_pixels INTEGER NOT NULL,
            annotated_shadow_pixels INTEGER NOT NULL,
            shadow_hit_rate REAL NOT NULL,
            shadow_drop_c REAL NOT NULL,
            shadow_direction_deg REAL NOT NULL,
            shadow_polygon_json TEXT NOT NULL,
            UNIQUE(batch_code, component_id, frame_index)
        );
        CREATE TABLE IF NOT EXISTS review_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL,
            component_id TEXT NOT NULL,
            category TEXT NOT NULL,
            polygon_json TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            severity REAL NOT NULL,
            level TEXT NOT NULL,
            region_pixels INTEGER NOT NULL,
            detail TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS shadow_summaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL,
            component_id TEXT NOT NULL,
            frame_index INTEGER NOT NULL,
            summary_json TEXT NOT NULL,
            UNIQUE(batch_code, component_id, frame_index)
        );
        CREATE TABLE IF NOT EXISTS component_cache (
            component_id TEXT PRIMARY KEY,
            batch_code TEXT NOT NULL,
            parameter_hash TEXT NOT NULL,
            payload BLOB NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_components_component_batch
            ON components(component_id, batch_code);
        CREATE INDEX IF NOT EXISTS idx_components_batch
            ON components(batch_code, component_id);
        CREATE INDEX IF NOT EXISTS idx_frames_component_batch
            ON frames(component_id, batch_code, frame_index);
        CREATE INDEX IF NOT EXISTS idx_frames_batch
            ON frames(batch_code, component_id, frame_index);
        CREATE INDEX IF NOT EXISTS idx_review_component_batch
            ON review_items(component_id, batch_code);
        CREATE INDEX IF NOT EXISTS idx_shadow_component_batch
            ON shadow_summaries(component_id, batch_code, frame_index);
        """
        self.connection.executescript(schema)
        self.connection.commit()

    def save_batch(
        self,
        *,
        batch_code: str,
        seed: int,
        mode: str,
        config: dict[str, Any],
        components: Iterable[ComponentResult],
        reused_components: Iterable[dict[str, Any]] | None = None,
        cache_hash: str = "",
        update_cache: bool = True,
    ) -> None:
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cursor = self.connection.cursor()
        try:
            cursor.execute(
                "INSERT OR REPLACE INTO batches(batch_code, seed, created_at, mode, config_json) "
                "VALUES (?,?,?,?,?)",
                (
                    batch_code,
                    int(seed),
                    created_at,
                    str(mode),
                    json.dumps(_json_safe(config), ensure_ascii=False, sort_keys=True),
                ),
            )
            for component in components:
                meta = _component_meta(component)
                self._insert_component_meta(cursor, batch_code, meta)
                if update_cache:
                    cursor.execute(
                        "INSERT INTO component_cache(component_id, batch_code, parameter_hash, payload, updated_at) "
                        "VALUES (?,?,?,?,?) ON CONFLICT(component_id) DO UPDATE SET "
                        "batch_code=excluded.batch_code, parameter_hash=excluded.parameter_hash, "
                        "payload=excluded.payload, updated_at=excluded.updated_at",
                        (
                            component.component_id,
                            batch_code,
                            cache_hash,
                            serialize_component(component),
                            created_at,
                        ),
                    )
            for cached in reused_components or []:
                meta = dict(cached["meta"])
                meta["reused"] = True
                self._insert_component_meta(cursor, batch_code, meta)
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def _insert_component_meta(
        self,
        cursor: sqlite3.Cursor,
        batch_code: str,
        meta: dict[str, Any],
    ) -> None:
        component_id = str(meta["component_id"])
        metrics = dict(meta.get("metrics", {}))
        gain = dict(meta.get("gain_parameters", {}))
        validation = dict(meta.get("validation", {}))
        reviews = list(meta.get("review_items", []))
        offset = gain.get("mean_offset", [0.0, 0.0])
        cursor.execute(
            "INSERT OR REPLACE INTO components("
            "batch_code, component_id, metrics_json, gain_parameters_json, validation_json, "
            "review_json, gain_truth_peak, gain_est_peak, gain_offset_x, gain_offset_y, "
            "std_mk, range_mk, skew, severity, fallback_frames, zero_frames, reused"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                batch_code,
                component_id,
                json.dumps(_json_safe(metrics), ensure_ascii=False),
                json.dumps(_json_safe(gain), ensure_ascii=False),
                json.dumps(_json_safe(validation), ensure_ascii=False),
                json.dumps(_json_safe(reviews), ensure_ascii=False),
                float(gain.get("mean_truth_peak", 0.0)),
                float(gain.get("mean_peak_gain", 0.0)),
                float(offset[0]) if len(offset) > 0 else 0.0,
                float(offset[1]) if len(offset) > 1 else 0.0,
                float(metrics.get("std_mk", 0.0)),
                float(metrics.get("range_mk", 0.0)),
                float(metrics.get("skew", 0.0)),
                float(metrics.get("severity", 0.0)),
                int(meta.get("fallback_frames", 0)),
                int(meta.get("zero_frames", 0)),
                1 if meta.get("reused", False) else 0,
            ),
        )
        for item in reviews:
            cursor.execute(
                "INSERT INTO review_items(batch_code, component_id, category, polygon_json, "
                "metrics_json, severity, level, region_pixels, detail) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    batch_code,
                    component_id,
                    str(item.get("category", "")),
                    json.dumps(_json_safe(item.get("polygon", []))),
                    json.dumps(_json_safe(item.get("metrics_breached", []))),
                    float(item.get("severity", 0.0)),
                    str(item.get("level", "normal")),
                    int(item.get("region_pixels", 0)),
                    str(item.get("detail", "")),
                ),
            )
        for summary in meta.get("shadow_summaries", []):
            cursor.execute(
                "INSERT OR REPLACE INTO shadow_summaries("
                "batch_code, component_id, frame_index, summary_json) VALUES (?,?,?,?)",
                (
                    batch_code,
                    component_id,
                    int(summary.get("frame_index", -1)),
                    json.dumps(_json_safe(summary), ensure_ascii=False),
                ),
            )
        for frame in meta.get("frames", []):
            params = dict(frame.get("correction_params", {}))
            cursor.execute(
                "INSERT OR REPLACE INTO frames("
                "batch_code, component_id, frame_index, power_kw, power_low, zero_frame, "
                "fit_fallback, gain_peak_est, gain_offset_x, gain_offset_y, gain_coefficients_json, "
                "fit_residual, shadow_pixels, annotated_shadow_pixels, shadow_hit_rate, "
                "shadow_drop_c, shadow_direction_deg, shadow_polygon_json"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_code,
                    component_id,
                    int(frame.get("frame_index", -1)),
                    float(frame.get("power_kw", 0.0)),
                    1 if frame.get("power_low", False) else 0,
                    1 if frame.get("zero_frame", False) else 0,
                    1 if frame.get("fit_fallback", False) else 0,
                    float(params.get("peak_gain", 0.0)),
                    float(params.get("offset_x", 0.0)),
                    float(params.get("offset_y", 0.0)),
                    json.dumps(_json_safe(params.get("coefficients", []))),
                    float(params.get("fit_residual", 0.0)),
                    int(frame.get("estimated_pixels", 0)),
                    int(frame.get("annotated_pixels", 0)),
                    float(frame.get("shadow_hit_rate", 0.0)),
                    float(frame.get("shadow_drop_c", 0.0)),
                    float(frame.get("shadow_direction_deg", 0.0)),
                    json.dumps(_json_safe(frame.get("shadow_polygon", []))),
                ),
            )

    def load_cache(self, component_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT payload, batch_code, parameter_hash FROM component_cache WHERE component_id=?",
            (component_id,),
        ).fetchone()
        if row is None:
            return None
        loaded = deserialize_component(bytes(row["payload"]))
        loaded["batch_code"] = str(row["batch_code"])
        loaded["parameter_hash"] = str(row["parameter_hash"])
        return loaded

    def latest_batch(self) -> str | None:
        row = self.connection.execute(
            "SELECT batch_code FROM batches ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return None if row is None else str(row["batch_code"])

    def trend_report(
        self,
        *,
        component_id: str | None = None,
        threshold: float = 0.05,
    ) -> list[dict[str, Any]]:
        if component_id:
            component_ids = [component_id]
        else:
            component_ids = [
                str(row["component_id"])
                for row in self.connection.execute(
                    "SELECT DISTINCT component_id FROM components ORDER BY component_id"
                )
            ]

        reports: list[dict[str, Any]] = []
        for cid in component_ids:
            rows = self.connection.execute(
                "SELECT c.*, b.created_at FROM components c "
                "JOIN batches b ON b.batch_code=c.batch_code "
                "WHERE c.component_id=? ORDER BY b.id DESC LIMIT 2",
                (cid,),
            ).fetchall()
            if len(rows) < 2:
                reports.append(
                    {
                        "component_id": cid,
                        "previous_batch": None,
                        "current_batch": rows[0]["batch_code"] if rows else None,
                        "threshold": float(threshold),
                        "changes": [],
                        "needs_review": False,
                        "note": "insufficient history",
                    }
                )
                continue
            current, previous = rows[0], rows[1]
            current_gain = json.loads(current["gain_parameters_json"])
            previous_gain = json.loads(previous["gain_parameters_json"])
            changes = _compare_gain_parameters(previous_gain, current_gain, threshold)
            reports.append(
                {
                    "component_id": cid,
                    "previous_batch": str(previous["batch_code"]),
                    "current_batch": str(current["batch_code"]),
                    "threshold": float(threshold),
                    "changes": changes,
                    "needs_review": any(item["needs_review"] for item in changes),
                }
            )
        return reports


def _compare_gain_parameters(
    previous: dict[str, Any],
    current: dict[str, Any],
    threshold: float,
) -> list[dict[str, Any]]:
    pairs: list[tuple[str, float, float]] = []
    for key in ("mean_peak_gain", "mean_fit_residual"):
        pairs.append((key, float(previous.get(key, 0.0)), float(current.get(key, 0.0))))
    previous_offset = list(previous.get("mean_offset", [0.0, 0.0]))
    current_offset = list(current.get("mean_offset", [0.0, 0.0]))
    for index, axis in enumerate(("x", "y")):
        pairs.append(
            (
                f"mean_offset_{axis}",
                float(previous_offset[index]) if index < len(previous_offset) else 0.0,
                float(current_offset[index]) if index < len(current_offset) else 0.0,
            )
        )
    previous_coefficients = list(previous.get("mean_coefficients", []))
    current_coefficients = list(current.get("mean_coefficients", []))
    for index in range(max(len(previous_coefficients), len(current_coefficients))):
        old = float(previous_coefficients[index]) if index < len(previous_coefficients) else 0.0
        new = float(current_coefficients[index]) if index < len(current_coefficients) else 0.0
        pairs.append((f"mean_coefficient_{index}", old, new))

    changes: list[dict[str, Any]] = []
    for name, old, new in pairs:
        delta = new - old
        denominator = max(abs(old), 1.0e-6)
        relative = abs(delta) / denominator
        changes.append(
            {
                "parameter": name,
                "previous": old,
                "current": new,
                "absolute_change": delta,
                "relative_change": relative,
                "threshold": float(threshold),
                "needs_review": bool(relative > threshold),
            }
        )
    return changes

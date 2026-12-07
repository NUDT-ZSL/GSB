from __future__ import annotations

import json
import sqlite3
import zlib
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .textutil import canonical_json


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    seed INTEGER NOT NULL,
    params_json TEXT NOT NULL,
    input_manifest_json TEXT NOT NULL,
    patch_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS reference_plates (
    reference_id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL,
    glaze_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    default_for_recipe INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    mean_rgb_json TEXT NOT NULL,
    dominant_rgb_json TEXT NOT NULL,
    dominant_hue_deg REAL NOT NULL,
    hue_hist_json TEXT NOT NULL,
    mean_saturation REAL NOT NULL,
    mean_value REAL NOT NULL,
    stats_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trials (
    trial_id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_line TEXT NOT NULL,
    parsed_json TEXT NOT NULL,
    prepared_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    warning_ids_json TEXT NOT NULL,
    condition_trusted INTEGER NOT NULL,
    untrusted_reasons_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS frames (
    frame_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    trial_id TEXT NOT NULL,
    recipe_id TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    frame_seed INTEGER NOT NULL,
    reference_id TEXT NOT NULL,
    resolved_glaze_name TEXT NOT NULL,
    condition_trusted INTEGER NOT NULL,
    untrusted_reasons_json TEXT NOT NULL,
    warning_ids_json TEXT NOT NULL,
    latent_layout_json TEXT NOT NULL,
    latent_vector_json TEXT NOT NULL,
    semantic_json TEXT NOT NULL,
    reference_stats_json TEXT NOT NULL,
    provenance_sha256 TEXT NOT NULL,
    params_json TEXT NOT NULL,
    image_path TEXT NOT NULL,
    image_sha256 TEXT NOT NULL,
    pixel_sha256 TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    forward_trajectory_sha256 TEXT NOT NULL,
    denoise_trajectory_sha256 TEXT NOT NULL,
    target_latent_sha256 TEXT NOT NULL,
    final_latent_sha256 TEXT NOT NULL,
    histogram_tv REAL NOT NULL,
    dominant_hue_distance REAL NOT NULL,
    fidelity_score REAL NOT NULL,
    over_threshold INTEGER NOT NULL,
    major_deviation_json TEXT NOT NULL,
    fidelity_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_frames_recipe_seed ON frames(recipe_id, seed);
CREATE INDEX IF NOT EXISTS idx_frames_trial ON frames(trial_id);

CREATE TABLE IF NOT EXISTS provenance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    component TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    missing INTEGER NOT NULL,
    invalid INTEGER NOT NULL,
    trusted INTEGER NOT NULL,
    reference_id TEXT,
    detail TEXT NOT NULL,
    frame_ids_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_provenance_frame ON provenance(frame_id);
CREATE INDEX IF NOT EXISTS idx_provenance_component ON provenance(component);

CREATE TABLE IF NOT EXISTS noise_schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id TEXT NOT NULL,
    seed INTEGER NOT NULL,
    frame_seed INTEGER NOT NULL,
    step INTEGER NOT NULL,
    derived_seed INTEGER NOT NULL,
    beta REAL NOT NULL,
    alpha REAL NOT NULL,
    alpha_cumprod REAL NOT NULL,
    sigma REAL NOT NULL,
    epsilon_sha256 TEXT NOT NULL,
    epsilon_mean REAL NOT NULL,
    epsilon_rms REAL NOT NULL,
    UNIQUE(frame_id, step)
);

CREATE TABLE IF NOT EXISTS latent_trajectory (
    frame_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    step INTEGER NOT NULL,
    shape_json TEXT NOT NULL,
    blob BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY(frame_id, direction, step)
);

CREATE TABLE IF NOT EXISTS warnings (
    warning_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    severity TEXT NOT NULL,
    trial_id TEXT NOT NULL,
    recipe_id TEXT NOT NULL,
    component TEXT,
    detail TEXT NOT NULL,
    frame_ids_json TEXT NOT NULL,
    condition_untrusted INTEGER NOT NULL,
    run_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS incremental_jobs (
    run_id TEXT PRIMARY KEY,
    base_run_id TEXT,
    patch_json TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    affected_frames_json TEXT NOT NULL,
    unchanged_evidence_json TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.initialize()

    def initialize(self) -> None:
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.commit()
        self.connection.close()

    def insert_run(
        self,
        *,
        run_id: str,
        mode: str,
        seed: int,
        params: dict[str, Any],
        input_manifest: dict[str, Any],
        patch: dict[str, Any],
        created_at: str,
        note: str = "",
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO runs(
                run_id, mode, seed, params_json, input_manifest_json,
                patch_json, created_at, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                mode=excluded.mode,
                seed=excluded.seed,
                params_json=excluded.params_json,
                input_manifest_json=excluded.input_manifest_json,
                patch_json=excluded.patch_json,
                created_at=excluded.created_at,
                note=excluded.note
            """,
            (
                run_id,
                mode,
                int(seed),
                canonical_json(params),
                canonical_json(input_manifest),
                canonical_json(patch),
                created_at,
                note,
            ),
        )
        self.connection.commit()

    def upsert_reference(self, record: dict[str, Any]) -> None:
        self.connection.execute(
            """
            INSERT INTO reference_plates(
                reference_id, recipe_id, glaze_name, file_path, sha256,
                default_for_recipe, width, height, mean_rgb_json,
                dominant_rgb_json, dominant_hue_deg, hue_hist_json,
                mean_saturation, mean_value, stats_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(reference_id) DO UPDATE SET
                recipe_id=excluded.recipe_id,
                glaze_name=excluded.glaze_name,
                file_path=excluded.file_path,
                sha256=excluded.sha256,
                default_for_recipe=excluded.default_for_recipe,
                width=excluded.width,
                height=excluded.height,
                mean_rgb_json=excluded.mean_rgb_json,
                dominant_rgb_json=excluded.dominant_rgb_json,
                dominant_hue_deg=excluded.dominant_hue_deg,
                hue_hist_json=excluded.hue_hist_json,
                mean_saturation=excluded.mean_saturation,
                mean_value=excluded.mean_value,
                stats_json=excluded.stats_json
            """,
            (
                record["reference_id"],
                record["recipe_id"],
                record["glaze_name"],
                record["file_path"],
                record["sha256"],
                int(bool(record["default_for_recipe"])),
                int(record["width"]),
                int(record["height"]),
                canonical_json(record["mean_rgb"]),
                canonical_json(record["dominant_rgb"]),
                float(record["dominant_hue_deg"]),
                canonical_json(record["hue_hist"]),
                float(record["mean_saturation"]),
                float(record["mean_value"]),
                canonical_json(record),
            ),
        )
        self.connection.commit()

    def upsert_trial(
        self, parsed: dict[str, Any], prepared: dict[str, Any], warnings: list[dict[str, Any]]
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO trials(
                trial_id, recipe_id, source_id, source_line, parsed_json,
                prepared_json, warnings_json, warning_ids_json,
                condition_trusted, untrusted_reasons_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trial_id) DO UPDATE SET
                recipe_id=excluded.recipe_id,
                source_id=excluded.source_id,
                source_line=excluded.source_line,
                parsed_json=excluded.parsed_json,
                prepared_json=excluded.prepared_json,
                warnings_json=excluded.warnings_json,
                warning_ids_json=excluded.warning_ids_json,
                condition_trusted=excluded.condition_trusted,
                untrusted_reasons_json=excluded.untrusted_reasons_json
            """,
            (
                prepared["trial_id"],
                prepared["recipe_id"],
                parsed["source_id"],
                parsed["source_line"],
                canonical_json(parsed),
                canonical_json(prepared),
                canonical_json(warnings),
                canonical_json(prepared["warning_ids"]),
                int(bool(prepared["condition_trusted"])),
                canonical_json(prepared["untrusted_reasons"]),
            ),
        )
        self.connection.commit()

    def replace_warnings(
        self,
        trial_id: str,
        warnings: Iterable[dict[str, Any]],
        recipe_id: str,
        run_id: str,
    ) -> None:
        self.connection.execute("DELETE FROM warnings WHERE trial_id = ?", (trial_id,))
        for warning in warnings:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO warnings(
                    warning_id, code, severity, trial_id, recipe_id, component,
                    detail, frame_ids_json, condition_untrusted, run_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    warning["warning_id"],
                    warning["code"],
                    warning.get("severity", "error"),
                    trial_id,
                    recipe_id,
                    warning.get("component"),
                    warning["detail"],
                    canonical_json(warning.get("affected_frame_ids", [])),
                    int(True),
                    run_id,
                ),
            )
        self.connection.commit()

    def upsert_frame(
        self,
        record: dict[str, Any],
        provenance: list[dict[str, Any]],
        diffusion: dict[str, Any],
    ) -> None:
        frame_id = record["frame_id"]
        self.connection.execute("DELETE FROM provenance WHERE frame_id = ?", (frame_id,))
        self.connection.execute("DELETE FROM noise_schedule WHERE frame_id = ?", (frame_id,))
        self.connection.execute(
            "DELETE FROM latent_trajectory WHERE frame_id = ?", (frame_id,)
        )
        self.connection.execute(
            """
            INSERT INTO frames(
                frame_id, run_id, trial_id, recipe_id, frame_index, seed,
                frame_seed, reference_id, resolved_glaze_name, condition_trusted,
                untrusted_reasons_json, warning_ids_json, latent_layout_json,
                latent_vector_json, semantic_json, reference_stats_json,
                provenance_sha256, params_json, image_path, image_sha256,
                pixel_sha256, width, height, forward_trajectory_sha256,
                denoise_trajectory_sha256, target_latent_sha256,
                final_latent_sha256, histogram_tv, dominant_hue_distance,
                fidelity_score, over_threshold, major_deviation_json, fidelity_json
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            ON CONFLICT(frame_id) DO UPDATE SET
                run_id=excluded.run_id,
                trial_id=excluded.trial_id,
                recipe_id=excluded.recipe_id,
                frame_index=excluded.frame_index,
                seed=excluded.seed,
                frame_seed=excluded.frame_seed,
                reference_id=excluded.reference_id,
                resolved_glaze_name=excluded.resolved_glaze_name,
                condition_trusted=excluded.condition_trusted,
                untrusted_reasons_json=excluded.untrusted_reasons_json,
                warning_ids_json=excluded.warning_ids_json,
                latent_layout_json=excluded.latent_layout_json,
                latent_vector_json=excluded.latent_vector_json,
                semantic_json=excluded.semantic_json,
                reference_stats_json=excluded.reference_stats_json,
                provenance_sha256=excluded.provenance_sha256,
                params_json=excluded.params_json,
                image_path=excluded.image_path,
                image_sha256=excluded.image_sha256,
                pixel_sha256=excluded.pixel_sha256,
                width=excluded.width,
                height=excluded.height,
                forward_trajectory_sha256=excluded.forward_trajectory_sha256,
                denoise_trajectory_sha256=excluded.denoise_trajectory_sha256,
                target_latent_sha256=excluded.target_latent_sha256,
                final_latent_sha256=excluded.final_latent_sha256,
                histogram_tv=excluded.histogram_tv,
                dominant_hue_distance=excluded.dominant_hue_distance,
                fidelity_score=excluded.fidelity_score,
                over_threshold=excluded.over_threshold,
                major_deviation_json=excluded.major_deviation_json,
                fidelity_json=excluded.fidelity_json
            """,
            (
                frame_id,
                record["run_id"],
                record["trial_id"],
                record["recipe_id"],
                int(record["frame_index"]),
                int(record["seed"]),
                int(record["frame_seed"]),
                record["reference_id"],
                record["resolved_glaze_name"],
                int(bool(record["condition_trusted"])),
                canonical_json(record["untrusted_reasons"]),
                canonical_json(record["warning_ids"]),
                canonical_json(record["latent_layout"]),
                canonical_json(record["latent_vector"]),
                canonical_json(record["semantic"]),
                canonical_json(record["reference_stats"]),
                record["provenance_sha256"],
                canonical_json(record["params"]),
                record["image_path"],
                record["image_sha256"],
                record["pixel_sha256"],
                int(record["width"]),
                int(record["height"]),
                record["forward_trajectory_sha256"],
                record["denoise_trajectory_sha256"],
                record["target_latent_sha256"],
                record["final_latent_sha256"],
                float(record["histogram_tv"]),
                float(record["dominant_hue_distance"]),
                float(record["fidelity_score"]),
                int(bool(record["over_threshold"])),
                canonical_json(record["major_deviation"]),
                canonical_json(record["fidelity"]),
            ),
        )
        for seq, component in enumerate(provenance):
            self.connection.execute(
                """
                INSERT INTO provenance(
                    frame_id, seq, component, value_json, source_type, source_id,
                    missing, invalid, trusted, reference_id, detail, frame_ids_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    frame_id,
                    seq,
                    component["component"],
                    canonical_json(component["value"]),
                    component["source_type"],
                    component["source_id"],
                    int(bool(component["missing"])),
                    int(bool(component["invalid"])),
                    int(bool(component["trusted"])),
                    component.get("reference_id"),
                    component["detail"],
                    canonical_json(component["frame_ids"]),
                ),
            )
        for schedule in diffusion["noise_records"]:
            self.connection.execute(
                """
                INSERT INTO noise_schedule(
                    frame_id, seed, frame_seed, step, derived_seed, beta, alpha,
                    alpha_cumprod, sigma, epsilon_sha256, epsilon_mean, epsilon_rms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    schedule["frame_id"],
                    schedule["seed"],
                    schedule["frame_seed"],
                    schedule["step"],
                    schedule["derived_seed"],
                    schedule["beta"],
                    schedule["alpha"],
                    schedule["alpha_cumprod"],
                    schedule["sigma"],
                    schedule["epsilon_sha256"],
                    schedule["epsilon_mean"],
                    schedule["epsilon_rms"],
                ),
            )
        for direction, arrays, records in (
            ("forward", diffusion["forward"], diffusion["noise_records"]),
            ("denoise", diffusion["denoise"], diffusion["denoise_records"]),
        ):
            for array, meta in zip(arrays, records):
                compressed = zlib.compress(
                    np.ascontiguousarray(array, dtype=np.float32).tobytes(), level=6
                )
                self.connection.execute(
                    """
                    INSERT OR REPLACE INTO latent_trajectory(
                        frame_id, direction, step, shape_json, blob, sha256
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        frame_id,
                        direction,
                        int(meta["step"]),
                        canonical_json(list(array.shape)),
                        compressed,
                        meta["latent_sha256"],
                    ),
                )
        self.connection.commit()

    def get_frames(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM frames ORDER BY recipe_id, frame_index, frame_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def get_frame(self, frame_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM frames WHERE frame_id = ?", (frame_id,)
        ).fetchone()
        return dict(row) if row else None

    def find_frames(self, recipe_id: str, seed: int) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT * FROM frames
            WHERE recipe_id = ? AND seed = ?
            ORDER BY frame_index, frame_id
            """,
            (recipe_id, int(seed)),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_provenance(self, frame_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM provenance WHERE frame_id = ? ORDER BY seq",
            (frame_id,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["value"] = json.loads(item.pop("value_json"))
            item["frame_ids"] = json.loads(item.pop("frame_ids_json"))
            item["missing"] = bool(item["missing"])
            item["invalid"] = bool(item["invalid"])
            item["trusted"] = bool(item["trusted"])
            result.append(item)
        return result

    def find_affected_frames(
        self, recipe_id: str, components: Iterable[str]
    ) -> list[dict[str, Any]]:
        component_set = set(components)
        rows = self.connection.execute(
            """
            SELECT DISTINCT f.frame_id, f.recipe_id, f.trial_id, f.frame_index,
                            p.component
            FROM frames f
            JOIN provenance p ON p.frame_id = f.frame_id
            WHERE f.recipe_id = ?
            ORDER BY f.frame_id, p.component
            """,
            (recipe_id,),
        ).fetchall()
        result = []
        for row in rows:
            if row["component"] in component_set:
                result.append(dict(row))
        return result

    def all_provenance_for_recipe(self, recipe_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT p.* FROM provenance p
            JOIN frames f ON f.frame_id = p.frame_id
            WHERE f.recipe_id = ?
            ORDER BY p.frame_id, p.seq
            """,
            (recipe_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_trajectory(self, frame_id: str) -> dict[str, dict[int, np.ndarray]]:
        rows = self.connection.execute(
            "SELECT * FROM latent_trajectory WHERE frame_id = ? ORDER BY direction, step",
            (frame_id,),
        ).fetchall()
        trajectories: dict[str, dict[int, np.ndarray]] = {"forward": {}, "denoise": {}}
        for row in rows:
            shape = tuple(json.loads(row["shape_json"]))
            data = zlib.decompress(row["blob"])
            array = np.frombuffer(data, dtype=np.float32).reshape(shape)
            trajectories.setdefault(row["direction"], {})[int(row["step"])] = array
        return trajectories

    def get_noise_schedule(self, frame_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM noise_schedule WHERE frame_id = ? ORDER BY step",
            (frame_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_reference(self, reference_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM reference_plates WHERE reference_id = ?",
            (reference_id,),
        ).fetchone()
        return dict(row) if row else None

    def get_warnings(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM warnings ORDER BY warning_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def get_trials(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM trials ORDER BY recipe_id, trial_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return dict(row) if row else None

    def latest_run(self, mode: str | None = None) -> dict[str, Any] | None:
        if mode:
            row = self.connection.execute(
                "SELECT * FROM runs WHERE mode = ? ORDER BY created_at DESC LIMIT 1",
                (mode,),
            ).fetchone()
        else:
            row = self.connection.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def insert_incremental_job(
        self,
        *,
        run_id: str,
        base_run_id: str | None,
        patch: dict[str, Any],
        manifest: dict[str, Any],
        affected_frames: list[str],
        unchanged_evidence: list[dict[str, Any]],
    ) -> None:
        self.connection.execute(
            """
            INSERT OR REPLACE INTO incremental_jobs(
                run_id, base_run_id, patch_json, manifest_json,
                affected_frames_json, unchanged_evidence_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                base_run_id,
                canonical_json(patch),
                canonical_json(manifest),
                canonical_json(affected_frames),
                canonical_json(unchanged_evidence),
            ),
        )
        self.connection.commit()

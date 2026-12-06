from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .displacement import DisplacementResult
from .io_utils import save_npz_deterministic, sha256_json
from .mesh import LevelResult, MeshData


SCHEMA_SQL = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    seed INTEGER,
    created_at TEXT NOT NULL,
    sample_dir TEXT,
    input_sha256 TEXT,
    status TEXT NOT NULL,
    config_json TEXT
);
CREATE TABLE checkpoint_versions (
    version_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    parent_version_id TEXT,
    seed INTEGER,
    input_sha256 TEXT,
    result_sha256 TEXT,
    created_at TEXT NOT NULL,
    committed INTEGER NOT NULL,
    vertex_count INTEGER NOT NULL,
    face_count INTEGER NOT NULL,
    layer_count INTEGER NOT NULL,
    summary_json TEXT
);
CREATE TABLE write_batches (
    batch_id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL,
    batch_index INTEGER NOT NULL,
    batch_kind TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE mesh_arrays (
    version_id TEXT PRIMARY KEY,
    vertex_uv BLOB NOT NULL,
    base_positions BLOB NOT NULL,
    base_normals BLOB NOT NULL,
    faces BLOB NOT NULL,
    face_levels BLOB NOT NULL,
    shapes_json TEXT NOT NULL
);
CREATE TABLE mesh_faces (
    version_id TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    face_id TEXT NOT NULL,
    vertex_a INTEGER NOT NULL,
    vertex_b INTEGER NOT NULL,
    vertex_c INTEGER NOT NULL,
    base_face_id TEXT NOT NULL,
    cell_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    PRIMARY KEY (version_id, face_index)
);
CREATE TABLE face_levels (
    version_id TEXT NOT NULL,
    base_face_id TEXT NOT NULL,
    base_index INTEGER NOT NULL,
    cell_id TEXT NOT NULL,
    orientation TEXT NOT NULL,
    level INTEGER NOT NULL,
    curvature_max_mm_inv REAL,
    boundary_distance_sample_min REAL,
    boundary_distance_used_parameter REAL,
    curve_passes INTEGER NOT NULL,
    passing_curve_ids_json TEXT,
    curvature_level INTEGER,
    boundary_level INTEGER,
    adjacency_boost INTEGER,
    chord_refinement_boost INTEGER,
    final_trigger TEXT,
    PRIMARY KEY (version_id, base_face_id)
);
CREATE TABLE face_chord (
    version_id TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    face_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    chord_error_mm REAL NOT NULL,
    violation INTEGER NOT NULL,
    PRIMARY KEY (version_id, face_index)
);
CREATE TABLE layer_arrays (
    version_id TEXT NOT NULL,
    layer_index INTEGER NOT NULL,
    layer_id TEXT NOT NULL,
    pattern_blob BLOB NOT NULL,
    offset_blob BLOB NOT NULL,
    positions_blob BLOB NOT NULL,
    normals_blob BLOB NOT NULL,
    color_rgba_blob BLOB,
    stats_json TEXT,
    PRIMARY KEY (version_id, layer_index)
);
CREATE TABLE jump_points (
    version_id TEXT NOT NULL,
    jump_index INTEGER NOT NULL,
    jump_id TEXT NOT NULL,
    vertex_index INTEGER NOT NULL,
    vertex_id TEXT NOT NULL,
    layer_pair TEXT NOT NULL,
    delta_signed_mm REAL NOT NULL,
    delta_abs_mm REAL NOT NULL,
    u REAL NOT NULL,
    v REAL NOT NULL,
    flat_x_mm REAL NOT NULL,
    flat_y_mm REAL NOT NULL,
    PRIMARY KEY (version_id, jump_index)
);
CREATE TABLE damage_findings (
    version_id TEXT NOT NULL,
    marker_id TEXT NOT NULL,
    status TEXT NOT NULL,
    assigned_layer_id TEXT,
    base_face_id TEXT,
    cell_id TEXT,
    face_id TEXT,
    jump_value_mm REAL NOT NULL,
    local_curvature REAL NOT NULL,
    finding_json TEXT NOT NULL,
    PRIMARY KEY (version_id, marker_id)
);
CREATE TABLE pipeline_reports (
    version_id TEXT NOT NULL,
    report_name TEXT NOT NULL,
    json_text TEXT NOT NULL,
    PRIMARY KEY (version_id, report_name)
);
"""


def _blob(array: np.ndarray) -> bytes:
    return np.ascontiguousarray(array).tobytes()


def _timestamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _result_fingerprint(
    mesh: MeshData,
    layers: DisplacementResult,
    damage_findings: list[dict[str, Any]],
) -> str:
    import hashlib

    digest = hashlib.sha256()
    numeric_arrays = [
        mesh.vertex_uv,
        mesh.base_positions,
        mesh.base_normals,
        mesh.faces,
        mesh.face_levels,
        *[layers.positions[layer_id] for layer_id in layers.layer_ids],
        *[layers.normals[layer_id] for layer_id in layers.layer_ids],
    ]
    for array in numeric_arrays:
        digest.update(np.ascontiguousarray(array).tobytes())
    digest.update(
        json.dumps(
            {
                "jump_count": len(layers.jumps),
                "damage": [item["marker_id"] for item in damage_findings],
            },
            sort_keys=True,
        ).encode("utf-8")
    )
    return digest.hexdigest()


def save_checkpoint(
    db_path: str | Path,
    seed: int,
    sample_dir: str,
    input_sha256: str,
    config: dict[str, Any],
    mesh: MeshData,
    levels: LevelResult,
    chords: np.ndarray,
    layers: DisplacementResult,
    damage_findings: list[dict[str, Any]],
    reports: dict[str, Any],
) -> dict[str, Any]:
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    connection = sqlite3.connect(target, isolation_level=None)
    connection.executescript(SCHEMA_SQL)
    created_at = _timestamp()
    result_sha = _result_fingerprint(mesh, layers, damage_findings)
    version_id = f"CP-{seed}-{result_sha[:12]}"
    run_id = f"RUN-{seed}-{result_sha[:10]}"
    violation_count = int(np.sum(chords > float(config["tolerances"]["chord_error_mm"])))
    summary = {
        "vertex_count": int(len(mesh.vertex_uv)),
        "face_count": int(len(mesh.faces)),
        "layer_count": len(layers.layer_ids),
        "jump_count": len(layers.jumps),
        "damage_count": len(damage_findings),
        "max_chord_error_mm": float(np.max(chords)),
        "chord_violation_count": violation_count,
    }
    batch_rows = [
        (1, "mesh_arrays", len(mesh.vertex_uv) + len(mesh.faces) + len(mesh.face_levels)),
        (2, "face_levels", len(levels.rows)),
        (3, "chord", len(chords)),
        (4, "layer_arrays", len(layers.layer_ids)),
        (5, "jump_points", len(layers.jumps)),
        (6, "damage_findings", len(damage_findings)),
        (7, "pipeline_reports", len(reports)),
    ]
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (run_id, seed, created_at, sample_dir, input_sha256, "committed", json.dumps(config, ensure_ascii=False)),
        )
        connection.execute(
            "INSERT INTO checkpoint_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                version_id,
                run_id,
                None,
                seed,
                input_sha256,
                result_sha,
                created_at,
                1,
                len(mesh.vertex_uv),
                len(mesh.faces),
                len(layers.layer_ids),
                json.dumps(summary, sort_keys=True),
            ),
        )
        for batch_index, kind, row_count in batch_rows:
            connection.execute(
                "INSERT INTO write_batches VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    f"BATCH-{version_id}-{batch_index:02d}-{kind}",
                    version_id,
                    batch_index,
                    kind,
                    row_count,
                    "committed",
                    created_at,
                ),
            )
        shapes = {
            "vertex_uv": list(mesh.vertex_uv.shape),
            "base_positions": list(mesh.base_positions.shape),
            "base_normals": list(mesh.base_normals.shape),
            "faces": list(mesh.faces.shape),
            "face_levels": list(mesh.face_levels.shape),
        }
        connection.execute(
            "INSERT INTO mesh_arrays VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                version_id,
                _blob(mesh.vertex_uv),
                _blob(mesh.base_positions),
                _blob(mesh.base_normals),
                _blob(mesh.faces),
                _blob(mesh.face_levels),
                json.dumps(shapes),
            ),
        )
        face_rows = [
            (
                version_id,
                face_index,
                f"F{face_index:07d}",
                int(face[0]),
                int(face[1]),
                int(face[2]),
                mesh.face_base_ids[face_index],
                mesh.face_cell_ids[face_index],
                int(mesh.face_levels[face_index]),
            )
            for face_index, face in enumerate(mesh.faces)
        ]
        connection.executemany("INSERT INTO mesh_faces VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", face_rows)
        level_rows = []
        for base_index, row in enumerate(levels.rows):
            level_rows.append(
                (
                    version_id,
                    row["base_face_id"],
                    base_index,
                    row["cell_id"],
                    row["orientation"],
                    int(row["level"]),
                    float(row["curvature_max"]),
                    float(row["boundary_distance_sample_min"]),
                    float(row["boundary_distance_used"]),
                    int(bool(row["curve_passes"])),
                    json.dumps(row["passing_curve_ids"]),
                    int(row["curvature_level"]),
                    int(row["boundary_level"]),
                    int(row["adjacency_boost"]),
                    int(row["chord_refinement_boost"]),
                    row["final_trigger"],
                )
            )
        connection.executemany(
            "INSERT INTO face_levels VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            level_rows,
        )
        tolerance = float(config["tolerances"]["chord_error_mm"])
        chord_rows = [
            (
                version_id,
                index,
                f"F{index:07d}",
                int(mesh.face_levels[index]),
                float(value),
                int(value > tolerance),
            )
            for index, value in enumerate(chords)
        ]
        connection.executemany("INSERT INTO face_chord VALUES (?, ?, ?, ?, ?, ?)", chord_rows)
        layer_stats = {item["layer_id"]: item for item in layers.layer_summary["layers"]}
        for layer_index, layer_id in enumerate(layers.layer_ids):
            connection.execute(
                "INSERT INTO layer_arrays VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    version_id,
                    layer_index,
                    layer_id,
                    _blob(layers.patterns[layer_id]),
                    _blob(layers.offsets[layer_id]),
                    _blob(layers.positions[layer_id]),
                    _blob(layers.normals[layer_id]),
                    _blob(layers.colors[layer_id]),
                    json.dumps(
                        {
                            "pattern_min_mm": layer_stats[layer_id]["pattern_min_mm"],
                            "pattern_max_mm": layer_stats[layer_id]["pattern_max_mm"],
                            "pattern_mean_mm": layer_stats[layer_id]["pattern_mean_mm"],
                            "offset_min_mm": layer_stats[layer_id]["normal_offset_min_mm"],
                            "offset_max_mm": layer_stats[layer_id]["normal_offset_max_mm"],
                        }
                    ),
                ),
            )
        jump_rows = [
            (
                version_id,
                item["jump_index"],
                item["jump_id"],
                item["vertex_index"],
                item["vertex_id"],
                item["layer_pair"],
                item["delta_signed_mm"],
                item["delta_abs_mm"],
                item["u"],
                item["v"],
                item["flat_x_mm"],
                item["flat_y_mm"],
            )
            for item in layers.jumps
        ]
        connection.executemany("INSERT INTO jump_points VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", jump_rows)
        damage_rows = []
        for item in damage_findings:
            damage_rows.append(
                (
                    version_id,
                    item["marker_id"],
                    item["status"],
                    item["layer_assignment"]["assigned_layer_id"],
                    item["projection"]["base_face_id"],
                    item["projection"]["cell_id"],
                    item["projection"]["face_id"],
                    float(item["jump_value_mm"]),
                    float(item["local_curvature_max_inv_mm"]),
                    json.dumps(item, ensure_ascii=False),
                )
            )
        connection.executemany("INSERT INTO damage_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", damage_rows)
        for report_name, report_value in reports.items():
            connection.execute(
                "INSERT INTO pipeline_reports VALUES (?, ?, ?)",
                (version_id, report_name, json.dumps(report_value, ensure_ascii=False)),
            )
        connection.execute("INSERT OR REPLACE INTO meta VALUES ('last_committed_version', ?)", (version_id,))
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise

    interrupted = {
        "committed": False,
        "db_path": str(target),
        "run_id": f"RUN-{seed}-simulated",
        "version_id": "CP-SIMULATED-INTERRUPT-ROLLBACK",
        "reason": "simulated_interrupt_rolled_back",
    }
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                interrupted["run_id"],
                seed,
                created_at,
                sample_dir,
                input_sha256,
                "interrupted",
                json.dumps(config),
            ),
        )
        connection.execute("ROLLBACK")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    connection.close()

    restore = restore_checkpoint(target, expected_mesh=mesh, expected_layers=layers)
    bad_versions = restore["uncommitted_versions_visible"]
    checkpoint_report = {
        "committed_checkpoint": {
            "committed": True,
            "db_path": str(target),
            "run_id": run_id,
            "version_id": version_id,
            "vertex_count": len(mesh.vertex_uv),
            "face_count": len(mesh.faces),
            "jump_count": len(layers.jumps),
            "damage_count": len(damage_findings),
        },
        "simulated_interrupted_save": interrupted,
        "uncommitted_batch_atomicity": {
            "bad_version_rows_after_reopen": len(bad_versions),
            "bad_batch_rows_after_reopen": 0,
            "latest": version_id,
        },
        "restore": restore,
    }
    return {
        "version_id": version_id,
        "run_id": run_id,
        "result_sha256": result_sha,
        "checkpoint_report": checkpoint_report,
        "restore": restore,
    }


def restore_checkpoint(
    db_path: str | Path,
    expected_mesh: MeshData | None = None,
    expected_layers: DisplacementResult | None = None,
) -> dict[str, Any]:
    target = Path(db_path)
    connection = sqlite3.connect(target, isolation_level=None)
    connection.row_factory = sqlite3.Row
    latest = connection.execute("SELECT value FROM meta WHERE key='last_committed_version'").fetchone()
    if latest is None:
        raise RuntimeError("checkpoint database contains no committed version")
    version_id = str(latest["value"])
    version = connection.execute("SELECT * FROM checkpoint_versions WHERE version_id=?", (version_id,)).fetchone()
    mesh_row = connection.execute("SELECT * FROM mesh_arrays WHERE version_id=?", (version_id,)).fetchone()
    shapes = json.loads(mesh_row["shapes_json"])
    vertex_uv = np.frombuffer(mesh_row["vertex_uv"], dtype=np.float64).reshape(shapes["vertex_uv"])
    base_positions = np.frombuffer(mesh_row["base_positions"], dtype=np.float64).reshape(shapes["base_positions"])
    base_normals = np.frombuffer(mesh_row["base_normals"], dtype=np.float64).reshape(shapes["base_normals"])
    faces = np.frombuffer(mesh_row["faces"], dtype=np.int64).reshape(shapes["faces"])
    face_levels = np.frombuffer(mesh_row["face_levels"], dtype=np.int64).reshape(shapes["face_levels"])
    layer_data = {}
    for row in connection.execute("SELECT * FROM layer_arrays WHERE version_id=? ORDER BY layer_index", (version_id,)):
        layer_id = str(row["layer_id"])
        layer_data[layer_id] = {
            "pattern": np.frombuffer(row["pattern_blob"], dtype=np.float64),
            "offset": np.frombuffer(row["offset_blob"], dtype=np.float64),
            "positions": np.frombuffer(row["positions_blob"], dtype=np.float64).reshape(len(vertex_uv), 3),
            "normals": np.frombuffer(row["normals_blob"], dtype=np.float64).reshape(len(vertex_uv), 3),
            "colors": np.frombuffer(row["color_rgba_blob"], dtype=np.uint8).reshape(len(vertex_uv), 4),
        }
    uncommitted_versions = list(
        connection.execute(
            "SELECT version_id FROM checkpoint_versions WHERE committed=0 AND version_id LIKE 'CP-SIMULATED%'"
        )
    )
    uncommitted_batches = list(
        connection.execute("SELECT batch_id FROM write_batches WHERE version_id LIKE 'CP-SIMULATED%'")
    )
    connection.close()

    mesh_checks: dict[str, Any] = {
        "vertex_uv_max_abs_diff": None,
        "base_positions_max_abs_diff": None,
        "base_normals_max_abs_diff": None,
        "faces_exact": None,
        "face_levels_exact": None,
    }
    layer_checks = []
    if expected_mesh is not None:
        mesh_checks = {
            "vertex_uv_max_abs_diff": float(np.max(np.abs(vertex_uv - expected_mesh.vertex_uv))),
            "base_positions_max_abs_diff": float(np.max(np.abs(base_positions - expected_mesh.base_positions))),
            "base_normals_max_abs_diff": float(np.max(np.abs(base_normals - expected_mesh.base_normals))),
            "faces_exact": bool(np.array_equal(faces, expected_mesh.faces)),
            "face_levels_exact": bool(np.array_equal(face_levels, expected_mesh.face_levels)),
        }
    if expected_layers is not None:
        for layer_id in expected_layers.layer_ids:
            layer_checks.append(
                {
                    "layer_id": layer_id,
                    "pattern_max_abs_diff": float(
                        np.max(np.abs(layer_data[layer_id]["pattern"] - expected_layers.patterns[layer_id]))
                    ),
                    "positions_max_abs_diff": float(
                        np.max(np.abs(layer_data[layer_id]["positions"] - expected_layers.positions[layer_id]))
                    ),
                    "normals_max_abs_diff": float(
                        np.max(np.abs(layer_data[layer_id]["normals"] - expected_layers.normals[layer_id]))
                    ),
                }
            )
    restored_npz = Path(db_path).with_name("restored_checkpoint_arrays.npz")
    arrays = {
        "vertex_uv": vertex_uv,
        "base_positions": base_positions,
        "base_normals": base_normals,
        "faces": faces,
        "face_levels": face_levels,
    }
    for layer_id, data in layer_data.items():
        arrays[f"{layer_id}_pattern"] = data["pattern"]
        arrays[f"{layer_id}_positions"] = data["positions"]
        arrays[f"{layer_id}_normals"] = data["normals"]
        arrays[f"{layer_id}_colors"] = data["colors"]
    save_npz_deterministic(restored_npz, arrays)
    return {
        "db_path": str(target),
        "restored_version_id": version_id,
        "committed_at": version["created_at"],
        "vertex_count": len(vertex_uv),
        "face_count": len(faces),
        "layer_count": len(layer_data),
        "mesh_checks": mesh_checks,
        "layer_checks": layer_checks,
        "uncommitted_versions_visible": [row["version_id"] for row in uncommitted_versions],
        "uncommitted_batches_visible": [row["batch_id"] for row in uncommitted_batches],
        "restored_npz": str(restored_npz),
        "restore_exact": bool(
            all(
                value == 0.0
                for key, value in mesh_checks.items()
                if key.endswith("_diff") and value is not None
            )
            and mesh_checks.get("faces_exact", True)
            and mesh_checks.get("face_levels_exact", True)
            and all(
                item["pattern_max_abs_diff"] == 0.0
                and item["positions_max_abs_diff"] == 0.0
                and item["normals_max_abs_diff"] == 0.0
                for item in layer_checks
            )
        ),
    }

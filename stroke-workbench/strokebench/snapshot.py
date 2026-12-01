"""Project snapshot persistence and read-back verification (requirement 8)."""

from __future__ import annotations

import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .codes import snapshot_error
from .generator import generate_contour
from .io_utils import ensure_dir, load_json, write_json

SNAPSHOT_SCHEMA = "strokebench-snapshot/v1"
INDEX_NAME = "snapshot_index.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def contour_sha256(points: Any) -> str:
    arr = np.asarray(points, dtype=float)
    return hashlib.sha256(json.dumps(arr.tolist(), sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def snapshot_filename(char: str, stroke_id: str, command_id: str) -> str:
    safe = lambda s: "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(s))
    return f"{safe(char)}__{safe(stroke_id)}__{safe(command_id)}.json"


def save_snapshot(
    snapshots_dir: str | Path,
    *,
    command: dict[str, Any],
    source_contour_points: Any,
    generation_result: Any,
    target_bbox_pt: list[float],
) -> tuple[Path, dict[str, Any]]:
    """Persist edit parameters + source ring + synthesized contour."""
    snapshots_dir = ensure_dir(snapshots_dir)
    target = command["slots"]["target"]
    path = snapshots_dir / snapshot_filename(target["target_char"], target["target_stroke_id"], command["command_id"])
    points = np.asarray(generation_result.points, dtype=float)
    record = {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "snapshot_id": f"{target['target_char']}/{target['target_stroke_id']}/{command['command_id']}",
        "command_id": command["command_id"],
        "char": target["target_char"],
        "stroke_id": target["target_stroke_id"],
        "created_at": _now_iso(),
        "generator": {
            "name": "latent-decode-v1",
            "python": platform.python_version(),
            "numpy": np.__version__,
        },
        "params": {
            "instruction_text": command["text"],
            "structured_slots": command["slots"],
            "seed": command["seed"],
            "steps": command["steps"],
            "control_coefficients": command["coefficients"],
            "coefficient_overrides": command.get("coefficient_overrides", {}),
        },
        "target_bbox_pt": target_bbox_pt,
        "source_contour_points": np.asarray(source_contour_points, dtype=float).tolist(),
        "contour_points": points.tolist(),
        "point_sources": ["redrawn"] * len(points),
        "contour_sha256": contour_sha256(points),
        "generation_diagnostics": generation_result.diagnostics,
        "latent_sequence": generation_result.latent_sequence,
    }
    write_json(path, record)

    index_path = snapshots_dir / INDEX_NAME
    index: dict[str, Any]
    if index_path.exists():
        index = load_json(index_path)
    else:
        index = {"schema": "strokebench-snapshot-index/v1", "snapshots": []}
    entry = {
        "snapshot_id": record["snapshot_id"],
        "command_id": command["command_id"],
        "char": record["char"],
        "stroke_id": record["stroke_id"],
        "file": path.name,
        "contour_sha256": record["contour_sha256"],
        "n_points": len(points),
        "created_at": record["created_at"],
    }
    entries = [e for e in index.get("snapshots", []) if e["snapshot_id"] != entry["snapshot_id"]]
    entries.append(entry)
    entries.sort(key=lambda e: e["created_at"])
    index["snapshots"] = entries
    write_json(index_path, index)
    return path, record


def load_snapshot(path: str | Path) -> dict[str, Any]:
    return load_json(path)


def first_point_difference(expected: Any, actual: Any) -> int | None:
    """Return the index of the first differing point, or None if equal."""
    exp = np.asarray(expected, dtype=float)
    act = np.asarray(actual, dtype=float)
    n = min(len(exp), len(act))
    for i in range(n):
        if exp[i].shape != act[i].shape or not np.array_equal(exp[i], act[i]):
            return i
    if len(exp) != len(act):
        return n
    return None


def reproduce_from_snapshot(snapshot: dict[str, Any]) -> np.ndarray:
    params = snapshot["params"]
    result = generate_contour(
        snapshot["source_contour_points"],
        seed=int(params["seed"]),
        steps=int(params["steps"]),
        coefficients=params["control_coefficients"],
    )
    return np.asarray(result.points, dtype=float)


def verify_snapshot(snapshot_path: str | Path, *, external_contour: Any | None = None) -> dict[str, Any]:
    """Read a snapshot back and verify its contour against the parameter replay.

    Raises ``BusinessError(E_SNAPSHOT)`` with ``first_diff_index`` on mismatch.
    """
    path = Path(snapshot_path)
    snapshot = load_snapshot(path)
    stored = np.asarray(snapshot["contour_points"], dtype=float)

    if external_contour is not None:
        candidate = np.asarray(external_contour, dtype=float)
        comparison_target = stored
        label = "external-contour-vs-snapshot"
    else:
        candidate = reproduce_from_snapshot(snapshot)
        comparison_target = stored
        label = "reproduced-from-params-vs-snapshot"

    diff_index = first_point_difference(comparison_target, candidate)
    if diff_index is not None:
        raise snapshot_error(
            f"快照轮廓与参数复现结果不一致（{label}），首个差异点序号 {diff_index}",
            snapshot_file=str(path),
            snapshot_id=snapshot.get("snapshot_id"),
            first_diff_index=diff_index,
            comparison=label,
            stored_n_points=len(comparison_target),
            candidate_n_points=len(candidate),
        )
    if external_contour is None and snapshot.get("contour_sha256"):
        if contour_sha256(stored) != snapshot["contour_sha256"]:
            raise snapshot_error(
                "快照 contour_sha256 校验失败",
                snapshot_file=str(path),
                first_diff_index=0,
            )
    return {
        "ok": True,
        "snapshot_file": str(path),
        "snapshot_id": snapshot.get("snapshot_id"),
        "command_id": snapshot.get("command_id"),
        "char": snapshot.get("char"),
        "stroke_id": snapshot.get("stroke_id"),
        "n_points": int(len(stored)),
        "comparison": label,
        "first_diff_index": None,
        "contour_sha256": snapshot.get("contour_sha256"),
    }

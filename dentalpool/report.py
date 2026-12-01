"""JSON run-record persistence, history listing and run comparison."""

import json
import os
import tempfile
from typing import Any, Dict, List, Optional

from .errors import WorkbenchError, E_WRITE


def atomic_write_json(path: str, payload: Dict[str, Any]) -> str:
    """Write JSON via a same-directory temp file + atomic replace."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
    prefix=".tmp_run_", suffix=".json", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
    except OSError as exc:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise WorkbenchError(
            E_WRITE, f"运行记录写入失败 {path}: {exc}", {"path": path}
        ) from exc
    return path


def save_run_record(record: Dict[str, Any], runs_dir: str) -> str:
    """Save ``<runs_dir>/<run_id>.json`` and refresh ``latest.json``."""
    os.makedirs(runs_dir, exist_ok=True)
    run_id = record.get("run_id") or "run_unnamed"
    path = os.path.join(runs_dir, f"{run_id}.json")
    atomic_write_json(path, record)
    latest_path = os.path.join(runs_dir, "latest.json")
    atomic_write_json(latest_path, record)
    return path


def load_run_record(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def resolve_run_ref(runs_dir: str, ref: str) -> Optional[str]:
    """Resolve a run id / prefix / file path to an existing JSON record."""
    if os.path.isfile(ref):
        return os.path.abspath(ref)
    direct = os.path.join(runs_dir, ref if ref.endswith(".json") else f"{ref}.json")
    if os.path.isfile(direct):
        return os.path.abspath(direct)
    if os.path.isdir(runs_dir):
        for name in sorted(os.listdir(runs_dir)):
            if not name.endswith(".json"):
                continue
            stem = name[:-5]
            if stem == ref or stem.startswith(ref) or name.startswith(ref):
                return os.path.abspath(os.path.join(runs_dir, name))
    return None


def list_run_records(runs_dir: str) -> List[Dict[str, Any]]:
    if not os.path.isdir(runs_dir):
        return []
    entries: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(runs_dir)):
        if not (name.startswith("run_") and name.endswith(".json")):
            continue
        path = os.path.join(runs_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                rec = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        cfg = rec.get("config_summary", {})
        attr = rec.get("attribution", {}).get("diff_summary", {})
        entries.append(
            {
                "path": path,
                "run_id": rec.get("run_id", name[:-5]),
                "timestamp": rec.get("timestamp"),
                "status": rec.get("status", "?"),
                "window_size": cfg.get("window_size"),
                "stride": cfg.get("stride"),
                "pool_types": cfg.get("pool_types"),
                "coordinate_mode": (cfg.get("upsample") or {}).get("coordinate_mode"),
                "tolerance": cfg.get("tolerance"),
                "overlap_vertices": attr.get("overlap_vertices"),
                "diff_entries": attr.get("diff_entries"),
                "max_response_conflicts": attr.get("max_response_conflicts"),
            }
        )
    entries.sort(key=lambda e: e["run_id"])
    return entries


def compare_records(path_a: str, path_b: str) -> Dict[str, Any]:
    """Compare configuration summary and check/attribution outcomes."""
    rec_a = load_run_record(path_a)
    rec_b = load_run_record(path_b)
    cfg_a = rec_a.get("config_summary", {})
    cfg_b = rec_b.get("config_summary", {})
    config_diff: Dict[str, Dict[str, Any]] = {}
    keys = sorted(set(cfg_a) | set(cfg_b))
    for key in keys:
        if cfg_a.get(key) != cfg_b.get(key):
            config_diff[key] = {"a": cfg_a.get(key), "b": cfg_b.get(key)}

    def outcome(rec):
        attr = rec.get("attribution", {}).get("diff_summary", {})
        cons = rec.get("conservation", {})
        cons_status = {pt: rep.get("status") for pt, rep in cons.items()}
        max_resid = max(
            (rep.get("max_abs_window_residual", 0.0) for rep in cons.values()),
            default=0.0,
        )
        return {
            "status": rec.get("status"),
            "overlap_vertices": attr.get("overlap_vertices"),
            "diff_entries": attr.get("diff_entries"),
            "max_response_conflicts": attr.get("max_response_conflicts"),
            "conservation_status": cons_status,
            "max_abs_window_residual": max_resid,
        }

    return {
        "a": {"run_id": rec_a.get("run_id"), "path": path_a, "outcome": outcome(rec_a)},
        "b": {"run_id": rec_b.get("run_id"), "path": path_b, "outcome": outcome(rec_b)},
        "config_diff": config_diff,
        "changed": bool(config_diff),
    }

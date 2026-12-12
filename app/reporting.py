from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

from .storage import (
    connect,
    fetch_all_assignments,
    fetch_all_inconsistencies,
    metrics_row,
    query_swaps,
    run_row,
    segment_summaries,
)


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _write_json(path: Path, value: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, default=_json_default)
        handle.write("\n")
    os.replace(temp, path)


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    temp = path.with_suffix(path.suffix + ".tmp")
    count = 0
    with temp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, default=_json_default))
            handle.write("\n")
            count += 1
    os.replace(temp, path)
    return count


def write_result_files(
    db_path: str | Path,
    run_id: str,
    result_dir: str | Path,
) -> dict[str, Any]:
    directory = Path(result_dir)
    directory.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        run = run_row(conn, run_id)
        metrics = metrics_row(conn, run_id) or {}
        assignments_path = directory / "assignments.jsonl"
        inconsistencies_path = directory / "inconsistencies.jsonl"
        assignment_count = _write_jsonl(
            assignments_path, fetch_all_assignments(conn, run_id)
        )
        inconsistency_count = _write_jsonl(
            inconsistencies_path, fetch_all_inconsistencies(conn, run_id)
        )
        segments = segment_summaries(conn, run_id, include_request_ids=True)
        swaps = query_swaps(conn, run_id)
        _write_json(directory / "segments.json", segments)
        _write_json(directory / "swaps.json", swaps)
        _write_json(directory / "metrics.json", metrics)
        summary = {
            "run_id": run_id,
            "status": "completed",
            "run": run,
            "metrics": metrics,
            "files": {
                "assignments": str(assignments_path),
                "segments": str(directory / "segments.json"),
                "inconsistencies": str(inconsistencies_path),
                "swaps": str(directory / "swaps.json"),
                "metrics": str(directory / "metrics.json"),
                "database": str(Path(db_path).resolve()),
            },
            "counts": {
                "assignments": assignment_count,
                "inconsistencies": inconsistency_count,
                "segments": len(segments),
                "swaps": len(swaps),
            },
        }
        _write_json(directory / "summary.json", summary)
        return summary
    finally:
        conn.close()

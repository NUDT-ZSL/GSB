"""Stable JSON rendering and report-file helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


SECTION_FILES = [
    ("01_utilization_curve.json", "utilization_curve"),
    ("02_timeout_risks.json", "timeout_risks"),
    ("03_scaling_decisions.json", "scaling_decisions"),
    ("04_migration_records.json", "migration_records"),
    ("05_effect_summary.json", "effect_summary"),
    ("06_blocked_decisions.json", "blocked_decisions"),
    ("07_anomaly_log.json", "anomaly_log"),
    ("08_conservation_audit.json", "conservation_audit"),
    ("09_incremental_consistency.json", "incremental_consistency"),
]


def render_json(value: Any, compact: bool = False) -> str:
    if compact:
        text = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=False,
        )
    else:
        text = json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=False,
        )
    return text + "\n"


def write_json(path: str | Path, value: Any, compact: bool = False) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_json(value, compact=compact))


def write_report_bundle(
    output: str | Path,
    report: Dict[str, Any],
    compact: bool = False,
) -> Path:
    """Write a single report JSON or a numbered section bundle."""

    path = Path(output)
    if path.suffix.lower() == ".json":
        write_json(path, report, compact=compact)
        return path
    path.mkdir(parents=True, exist_ok=True)
    write_json(path / "report.json", report, compact=compact)
    for filename, section in SECTION_FILES:
        write_json(path / filename, report.get(section, []), compact=compact)
    return path / "report.json"

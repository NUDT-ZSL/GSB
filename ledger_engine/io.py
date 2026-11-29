"""JSON input/output helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .model import LedgerData, parse_ledger


OUTPUT_FILES = {
    "run_summary": "run_summary.json",
    "unmatched_reports": "unmatched_reports.json",
    "high_incidence_grids": "high_incidence_grids.json",
    "overdue_cases": "overdue_cases.json",
    "reconciliation": "reconciliation.json",
    "district_summary": "district_summary.json",
    "facility_current_ledger": "facility_current_ledger.json",
    "pending_facilities": "pending_facilities.json",
}


def _read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"missing input file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc


def load_input_dir(input_dir: str | Path) -> Mapping[str, Any]:
    """Load either a combined ledger.json or individual collection files."""

    root = Path(input_dir)
    combined = root / "ledger.json"
    if combined.exists():
        data = _read_json(combined)
        if not isinstance(data, Mapping):
            raise ValueError(f"{combined} must contain a JSON object")
        return dict(data)

    data: dict[str, Any] = {}
    collection_keys = {
        "road_grids.json": "road_grids",
        "facilities.json": "facilities",
        "reports.json": "reports",
        "dispatches.json": "dispatches",
        "disposals.json": "disposals",
        "policy.json": "policy",
    }
    for filename, key in collection_keys.items():
        path = root / filename
        if path.exists():
            data[key] = _read_json(path)
        elif filename in ("road_grids.json", "facilities.json", "reports.json", "policy.json"):
            raise FileNotFoundError(f"missing input file: {path}")
        else:
            data[key] = []
    return data


def load_changes_file(path: str | Path) -> list[Mapping[str, Any]]:
    raw = _read_json(Path(path))
    if isinstance(raw, Mapping) and "changes" in raw:
        raw = raw["changes"]
    if not isinstance(raw, list):
        raise ValueError("changes file must be a list or an object containing a changes list")
    if any(not isinstance(change, Mapping) for change in raw):
        raise ValueError("each change must be an object")
    return list(raw)


def write_json(path: str | Path, value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_input_dir(input_dir: str | Path, data: Mapping[str, Any]) -> None:
    root = Path(input_dir)
    root.mkdir(parents=True, exist_ok=True)
    write_json(root / "road_grids.json", data["road_grids"])
    write_json(root / "facilities.json", data["facilities"])
    write_json(root / "reports.json", data["reports"])
    write_json(root / "dispatches.json", data.get("dispatches", []))
    write_json(root / "disposals.json", data.get("disposals", []))
    write_json(root / "policy.json", data["policy"])


def write_changes_file(path: str | Path, changes: list[Mapping[str, Any]]) -> None:
    write_json(path, {"changes": changes})


def write_analysis_files(output_dir: str | Path, analysis: Mapping[str, Any]) -> None:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    for key, filename in OUTPUT_FILES.items():
        write_json(root / filename, analysis[key])
    write_json(root / "analysis.json", analysis)


def parse_input_dir(input_dir: str | Path) -> tuple[LedgerData, Mapping[str, Any]]:
    raw = load_input_dir(input_dir)
    return parse_ledger(raw), raw

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .adjudicator import build_analysis, load_dataset
from .io_utils import ensure_directory, sha256_file, write_json
from .persistence import write_sqlite
from .reports import canonical_report_hash, write_artifacts
from .sample_generator import DEFAULT_SEED, generate_sample_dataset


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEFAULT_DB_PATH = DEFAULT_OUTPUT_DIR / "ice_core_index.sqlite3"


def run_rebuild(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    db_path: Path | str | None = None,
    capacity: int = 4,
    initial_directory_depth: int = 2,
    seed: int = DEFAULT_SEED,
    generate_if_missing: bool = True,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    output_path = ensure_directory(Path(output_dir))
    db_file = Path(db_path) if db_path is not None else output_path / "ice_core_index.sqlite3"

    required = ("ice_core_samples.csv", "container_locations.csv", "handover_sequence.jsonl")
    if generate_if_missing and any(not (data_path / name).exists() for name in required):
        generate_sample_dataset(data_path, seed=seed)

    report = build_analysis(
        data_path,
        capacity=capacity,
        initial_directory_depth=initial_directory_depth,
        seed=seed,
    )
    report_hash = canonical_report_hash(report)

    artifact_paths = write_artifacts(report, output_path)
    dataset = load_dataset(data_path)
    write_sqlite(report, db_file, dataset=dataset, report_hash=report_hash)
    artifact_paths["sqlite_db"] = db_file

    output_hashes = {
        name: {"path": str(path), "sha256": sha256_file(path)}
        for name, path in artifact_paths.items()
        if path.is_file()
    }
    run_manifest = {
        "seed": seed,
        "capacity": capacity,
        "initial_directory_depth": initial_directory_depth,
        "data_dir": str(data_path.resolve()),
        "output_dir": str(output_path.resolve()),
        "sqlite_db": str(db_file.resolve()),
        "canonical_report_sha256": report_hash,
        "output_files": output_hashes,
        "summary": report["counts"],
        "stability_conclusion": report["stability"]["conclusion"],
        "invariant_issues": report["invariant_issues"],
    }
    write_json(output_path / "run_manifest.json", run_manifest)
    return {"report": report, "paths": artifact_paths, "manifest": run_manifest}


def canonical_analysis_hash(data_dir: Path | str, **kwargs: Any) -> str:
    report = build_analysis(data_dir, **kwargs)
    return canonical_report_hash(report)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

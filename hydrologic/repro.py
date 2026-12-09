"""第 7 条：相同种子与参数在不同输出目录重复运行，产物逐字节一致。"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from . import config
from .boundary_inputs import write_boundary_files
from .depth_sample import write_depth_sample
from .stream_gen import write_master


def hash_directory(root: str | Path) -> dict[str, str]:
    root = Path(root)
    hashes: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def build_deterministic_bundle(out_dir: str | Path) -> dict[str, str]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_master(out_dir)
    write_depth_sample(out_dir)
    write_boundary_files(out_dir / "boundary")
    return hash_directory(out_dir)


def run_repro_check(write_report: bool = True) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="hydro_repro_a_") as dir_a, \
            tempfile.TemporaryDirectory(prefix="hydro_repro_b_") as dir_b:
        hash_a = build_deterministic_bundle(dir_a)
        hash_b = build_deterministic_bundle(dir_b)

    identical = hash_a == hash_b
    common_files = sorted(set(hash_a) & set(hash_b))
    differing = [name for name in common_files if hash_a[name] != hash_b[name]]

    master_hash_repo = None
    if config.MASTER_STREAM_PATH.exists():
        master_hash_repo = hashlib.sha256(config.MASTER_STREAM_PATH.read_bytes()).hexdigest()
    master_hash_bundle = hash_a.get("observations.bin")
    repo_matches_bundle = master_hash_repo == master_hash_bundle

    report = {
        "criterion": "requirement_7_byte_identical_reruns",
        "generator_seed": config.GENERATOR_SEED,
        "files_compared": len(hash_a),
        "file_names": sorted(hash_a),
        "two_independent_output_dirs_identical": identical,
        "differing_files": differing,
        "repo_master_matches_fresh_bundle": repo_matches_bundle,
        "observations_sha256": master_hash_bundle,
        "pass": identical and not differing and repo_matches_bundle,
    }
    if write_report:
        config.REPORT_DIR.mkdir(parents=True, exist_ok=True)
        config.REPRO_REPORT_PATH.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return report

"""Built-in end-to-end acceptance smoke test."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from .generator import generate_presets
from .io import list_relative_files, read_json, sha256_file
from .pipeline import run_edit
from .verify import compare_runs, verify_run


def _compare_trees(a: Path, b: Path) -> dict[str, Any]:
    files_a = set(list_relative_files(a))
    files_b = set(list_relative_files(b))
    only_a = sorted(files_a - files_b)
    only_b = sorted(files_b - files_a)
    differing = [
        rel
        for rel in sorted(files_a & files_b)
        if sha256_file(a / rel) != sha256_file(b / rel)
    ]
    return {
        "identical": not only_a and not only_b and not differing,
        "only_in_a": only_a,
        "only_in_b": only_b,
        "differing": differing,
    }


def run_selftest(work: str | Path | None = None) -> dict[str, Any]:
    work_dir = (
        Path(work)
        if work is not None
        else Path(tempfile.mkdtemp(prefix="tomato_edit_selftest_"))
    )
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)
    data_root = work_dir / "data"
    repeat_root = work_dir / "data_repeat"
    errors: list[str] = []
    runs_report: dict[str, Any] = {}

    generate_presets(
        data_root,
        ["slow", "fast"],
        seed=20261208,
        overwrite=True,
    )
    generate_presets(
        repeat_root,
        ["slow"],
        seed=20261208,
        overwrite=True,
    )
    data_repeat = _compare_trees(data_root / "slow", repeat_root / "slow")
    if not data_repeat["identical"]:
        errors.append("generator rerun is not byte-identical")

    compare_repeat: dict[str, Any] = {}
    for name in ("slow", "fast"):
        run_dir = run_edit(
            data_root / name,
            work_dir / f"run_{name}",
            overwrite=True,
        )
        verification = verify_run(run_dir, data_root / name)
        ledger = read_json(run_dir / "ledger.json")
        drift_frames = ledger["drift_frames"]
        growth = ledger["run"]["growth"]["class"]
        thresholds = ledger["run"]["growth"]["thresholds"]
        if growth != name:
            errors.append(f"{name}: growth classified as {growth}")
        if not drift_frames:
            errors.append(f"{name}: no drift frames detected")
        if name == "slow" and thresholds["name"] != "slow":
            errors.append("slow run did not use slow thresholds")
        if name == "fast" and thresholds["name"] != "fast":
            errors.append("fast run did not use fast thresholds")
        if not verification["pass"]:
            errors.append(f"{name}: truth verification failed")

        repeat_run = run_edit(
            data_root / name,
            work_dir / f"run_{name}_repeat",
            overwrite=True,
        )
        comparison = compare_runs(run_dir, repeat_run)
        compare_repeat[name] = comparison
        if not comparison["identical"]:
            errors.append(
                f"{name}: edited video/ledger rerun is not byte-identical"
            )

        runs_report[name] = {
            "growth": growth,
            "thresholds": thresholds,
            "drift_frames": len(drift_frames),
            "drift_frame_ids": [d["frame_id"] for d in drift_frames],
            "drift_reasons": sorted(
                {reason for d in drift_frames for reason in d["reasons"]}
            ),
            "verify_pass": verification["pass"],
            "compare_identical": comparison["identical"],
            "mean_fidelity": ledger["summary"]["mean_fidelity"],
            "mean_flow_smoothness": ledger["summary"]["mean_flow_smoothness"],
        }
    return {
        "format": "tomato-timelapse-selftest-v1",
        "work_dir": str(work_dir),
        "pass": not errors,
        "errors": errors,
        "generator_repeat": data_repeat,
        "run_repeat": compare_repeat,
        "runs": runs_report,
    }

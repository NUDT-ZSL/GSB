"""Trigger the four required input-injection cases without touching source."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from . import (
    E_ANGULAR_SPEED,
    E_BASELINE_ORDER,
    E_BUFFER_MISSING,
    E_EXPOSURE_RANGE,
)
from .config import RunConfig
from .errors import RobotBlurError
from .generator import generate_bundle
from .pipeline import run_pipeline
from .schema import load_bundle

CASES = ("exposure", "angular", "missing_buffer", "baseline_order")
EXPECTED_CODE = {
    "exposure": E_EXPOSURE_RANGE,
    "angular": E_ANGULAR_SPEED,
    "missing_buffer": E_BUFFER_MISSING,
    "baseline_order": E_BASELINE_ORDER,
}


def _ensure_sample(work_shared: Path, samples_dir: str | Path | None) -> Path:
    if samples_dir is not None:
        candidate = Path(samples_dir)
        if (candidate / "manifest.json").is_file():
            return candidate
    work_shared.mkdir(parents=True, exist_ok=True)
    sample_dir = work_shared / "sample"
    if not (sample_dir / "manifest.json").is_file():
        generate_bundle(sample_dir)
    return sample_dir


def _matched(case: str, exc: RobotBlurError) -> dict[str, Any]:
    expected = EXPECTED_CODE[case]
    return {
        "case": case,
        "expected_code": expected,
        "observed_code": exc.code,
        "exit_code": exc.exit_code,
        "matched": exc.code == expected,
        "record": exc.to_dict(),
    }


def _unexpected(case: str, message: str) -> dict[str, Any]:
    return {
        "case": case,
        "expected_code": EXPECTED_CODE[case],
        "observed_code": None,
        "exit_code": 0,
        "matched": False,
        "record": {"code": "E_NO_ERROR", "message": message},
    }


def run_case(case: str, *, samples_dir: str | Path | None = None,
             work_root: str | Path) -> dict[str, Any]:
    if case not in EXPECTED_CODE:
        raise ValueError(f"unknown injection case {case!r}; choose from {CASES}")
    work = Path(work_root)
    work.mkdir(parents=True, exist_ok=True)
    shared = work / "shared"

    if case == "exposure":
        sample = _ensure_sample(shared, samples_dir)
        try:
            run_pipeline(sample, work / "exposure_out",
                         RunConfig(exposure=0.0), mode="full",
                         build_diagnostics_views=False, log=lambda _m: None)
        except RobotBlurError as exc:
            return _matched(case, exc)
        return _unexpected(case, "exposure=0 was not rejected")

    if case == "angular":
        bad_dir = work / "bad_angular_speed"
        try:
            generate_bundle(bad_dir, angular_speed=-1.5)
        except RobotBlurError as exc:
            return _matched(case, exc)
        return _unexpected(case, "angular_speed=-1.5 was not rejected")

    sample = _ensure_sample(shared, samples_dir)
    if case == "missing_buffer":
        copy_dir = work / "missing_buffer_copy"
        if copy_dir.exists():
            shutil.rmtree(copy_dir)
        shutil.copytree(sample, copy_dir)
        (copy_dir / "depth.npy").unlink()
        try:
            load_bundle(copy_dir)
        except RobotBlurError as exc:
            return _matched(case, exc)
        return _unexpected(case, "missing depth.npy was not detected")

    # baseline_order
    copy_dir = work / "baseline_order_copy"
    if copy_dir.exists():
        shutil.rmtree(copy_dir)
    shutil.copytree(sample, copy_dir)
    baseline_path = copy_dir / "baseline.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    baseline["frame_order"] = list(reversed(baseline["frame_order"]))
    baseline_path.write_text(json.dumps(baseline, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    try:
        load_bundle(copy_dir)
    except RobotBlurError as exc:
        return _matched(case, exc)
    return _unexpected(case, "reordered baseline was not detected")


def run_suite(work_dir: str | Path,
              samples_dir: str | Path | None = None) -> dict[str, Any]:
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    results = [run_case(case, samples_dir=samples_dir, work_root=work / "cases")
               for case in CASES]
    document = {
        "schema": "robotblur-injection-report/v1",
        "work_dir": str(work.resolve()),
        "cases": results,
        "all_codes_matched": all(item["matched"] for item in results),
        "passed": all(item["matched"] for item in results),
    }
    (work / "injection_report.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return document

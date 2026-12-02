from __future__ import annotations

import json
from pathlib import Path

from tunnel_qc.pipeline import run_inspection


def test_pipeline_acceptance_report(data_dir: Path, thresholds_path: Path, tmp_path: Path):
    out = tmp_path / "outputs"
    summary = run_inspection(data_dir, out, thresholds_path, True)
    assert summary["status"] == "ok"
    assert summary["acceptance_status"] == "pass"
    report = json.loads((out / "acceptance_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "pass"
    assert report["independent_window_ssim"]["windows_compared"] == summary["window_rows"]
    assert report["known_defect_ground_truth"]["seam_failures"] == []
    assert report["known_defect_ground_truth"]["attribution_failures"] == []

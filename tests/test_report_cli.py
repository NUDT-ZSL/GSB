from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from diveplan.generate import generate_project
from diveplan.report import build_route_map, build_route_svg, build_training_report
from diveplan.simulate import simulate_project


def test_report_and_route_map():
    project = generate_project()
    simulation = simulate_project(project)
    report = build_training_report(project, simulation)
    route_map = build_route_map(project, simulation, report)
    svg = build_route_svg(route_map)

    assert report["summary"]["fail_count"] == 5
    assert set(report["unmet_by_action_node"]) == {"A2", "A3", "A4", "A5", "A6"}
    assert report["cause_distribution"] == {"heading": 1, "turbidity": 4}
    assert len(report["training_hints"]) == 5
    assert len(route_map["segments"]) == 4
    assert len(route_map["actions"]) == 10
    assert len(route_map["turbidity_zones"]) == 4
    assert svg.startswith("<svg")
    assert svg.count("<circle") >= 10
    assert "A4" in svg


def test_demo_cli_end_to_end(tmp_path):
    out_dir = tmp_path / "outputs"
    result = subprocess.run(
        [sys.executable, "run.py", "demo", "--out-dir", str(out_dir)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["local_vs_full_matches"] is True
    assert payload["invalidation_verification_matches"] is True
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "ok"
    assert manifest["deterministic"] is True
    assert all((out_dir / relative).exists() for relative in manifest["files"])


def test_demo_is_byte_reproducible(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    root = Path(__file__).resolve().parents[1]
    for target in [first, second]:
        result = subprocess.run(
            [sys.executable, "run.py", "demo", "--out-dir", str(target)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr

    for relative in [
        "project.json",
        "revisions.json",
        "baseline/simulation.json",
        "baseline/report.json",
        "baseline/route_map.json",
        "baseline/route_map.svg",
        "revised/simulation.json",
        "revised/revision_report.json",
        "manifest.json",
    ]:
        assert (first / relative).read_bytes() == (second / relative).read_bytes(), relative


def test_cli_business_error_is_json(tmp_path):
    result = subprocess.run(
        [sys.executable, "run.py", "validate", "--project", str(tmp_path / "missing.json")],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    payload = json.loads(result.stderr)
    assert payload["error"]["code"] == "DIVE-E001"
    assert payload["error"]["name"] == "INPUT_UNREADABLE"

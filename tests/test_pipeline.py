import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import os

from battery_anomaly import config, pipeline
from battery_anomaly.features import build_feature_table
from battery_anomaly.synthetic import generate, load_waveforms

def test_end_to_end_determinism(tmp_path):
    raw_dir = tmp_path / "raw"
    gen1 = generate(out_dir=raw_dir)
    gen2 = generate(out_dir=raw_dir)
    pd.testing.assert_frame_equal(gen1["cells"], gen2["cells"])
    w1 = load_waveforms(raw_dir / "waveforms.npz")
    w2 = load_waveforms(raw_dir / "waveforms.npz")
    for cell_id in w1:
        for key in w1[cell_id]:
            np.testing.assert_array_equal(w1[cell_id][key], w2[cell_id][key])

    f1, flag1 = build_feature_table(w1, config.N_CYCLES)
    f2, flag2 = build_feature_table(w2, config.N_CYCLES)
    pd.testing.assert_frame_equal(f1, f2)
    pd.testing.assert_frame_equal(flag1, flag2)


def test_full_pipeline_outputs_and_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(config, "RESULT_DIR", tmp_path / "results")
    monkeypatch.setattr(config, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "results" / "db.sqlite")
    for name in ("CELLS_CSV", "SEGMENTS_CSV", "COST_CSV", "META_JSON"):
        monkeypatch.setattr(config, name, tmp_path / "raw" /
                            {"CELLS_CSV": "cells.csv", "SEGMENTS_CSV": "segments.csv",
                             "COST_CSV": "cost_table.csv",
                             "META_JSON": "meta.json"}[name])

    result = pipeline.run(n_cells=36, n_cycles=12)
    assert 0.5 < result["model_art"].test_auc <= 1.0
    assert result["calib"].calibrated_ece <= result["calib"].raw_ece + 1e-12

    probs = pd.read_csv(tmp_path / "results" / "probabilities.csv")
    assert len(probs) == 36
    conn = sqlite3.connect(tmp_path / "results" / "db.sqlite")
    n_dec = conn.execute(
        "SELECT COUNT(*) FROM decisions WHERE policy='cost_optimal'").fetchone()[0]
    n_feat = conn.execute("SELECT COUNT(*) FROM features").fetchone()[0]
    conn.close()
    assert n_dec == 36 and n_feat == 36 * len(config.FEATURE_NAMES)


def test_independent_check_runs_against_repo_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(config, "RESULT_DIR", tmp_path / "results")
    monkeypatch.setattr(config, "REPORT_DIR", tmp_path / "reports")
    db_path = tmp_path / "results" / "db.sqlite"
    monkeypatch.setattr(config, "DB_PATH", db_path)
    for name, fname in (("CELLS_CSV", "cells.csv"), ("SEGMENTS_CSV", "segments.csv"),
                        ("COST_CSV", "cost_table.csv"), ("META_JSON", "meta.json")):
        monkeypatch.setattr(config, name, tmp_path / "raw" / fname)
    pipeline.run(n_cells=36, n_cycles=12)
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ,
           "BATTERY_DB_PATH": str(db_path),
           "BATTERY_CHECK_OUT": str(tmp_path / "check.json")}
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "independent_check.py")],
        capture_output=True, text=True, cwd=root, env=env)
    assert proc.returncode == 0, proc.stderr
    import json
    data = json.loads((tmp_path / "check.json").read_text(encoding="utf-8"))
    assert data["n_pass"] == data["n_checks"]
    assert data["ranking_stable"] is True

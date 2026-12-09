import json

import numpy as np

from aging_trainer.ledger import (
    load_summary, load_trajectory, readback_page, reset_run_dir,
)
from aging_trainer.presets import MATRIX_PRESETS
from aging_trainer.rng import stable_fingerprint
from aging_trainer.runner import execute


def test_three_rounds_field_identical(tmp_path):
    cfg = MATRIX_PRESETS[0]
    digests = []
    for round_index in range(3):
        artifacts = execute(cfg, tmp_path / f"round{round_index}" / cfg.name)
        summary = load_summary(artifacts.run_dir)
        digests.append(stable_fingerprint(
            json.dumps(summary, sort_keys=True, ensure_ascii=False)
        ))
    assert len(set(digests)) == 1


def test_all_matrix_presets_deliver(tmp_path):
    for cfg in MATRIX_PRESETS:
        artifacts = execute(cfg, tmp_path / cfg.name)
        assert artifacts.verdict.deliverable is True, cfg.name


def test_ledger_readback_matches_run(tmp_path):
    cfg = MATRIX_PRESETS[3]
    artifacts = execute(cfg, tmp_path / cfg.name)
    page_id = 17
    record = readback_page(artifacts.run_dir, page_id)
    entry = next(
        e for e in artifacts.run.ledger
        if e.page_id == page_id and not e.is_duplicate
    )
    assert record["window_index"] == entry.window_index
    assert record["step_index"] == entry.step_index
    assert record["applied_weight"] == 1.0
    assert abs(record["page_loss"] - entry.page_loss) < 1e-12
    traj = load_trajectory(artifacts.run_dir)
    step = entry.step_index
    param_abs = np.abs(
        traj["micro_snapshots"][step] - traj["reference_snapshots"][step]
    ).max()
    assert abs(record["param_abs_at_step"] - float(param_abs)) < 1e-12


def test_rerun_clears_previous_records(tmp_path):
    cfg = MATRIX_PRESETS[0]
    run_dir = tmp_path / "same"
    execute(cfg, run_dir)
    first_files = sorted(p.name for p in run_dir.iterdir())
    reset = reset_run_dir(run_dir)
    second = execute(cfg, reset)
    second_files = sorted(p.name for p in run_dir.iterdir())
    assert first_files == second_files
    summary = load_summary(second.run_dir)
    assert summary["n_pages"] == cfg.n_pages

from __future__ import annotations

import filecmp
import shutil

import numpy as np

from coral_station.config import ProjectPaths
from coral_station.pipeline import run_pipeline
from coral_station.utils import dump_json, load_json, read_csv, write_csv


def _mutate_white_balance(root, quad_id: str):
    paths = ProjectPaths(root)
    rows = read_csv(paths.white_balance_csv)
    for row in rows:
        if row["quad_id"] == quad_id:
            row["wb_r"] = f"{float(row['wb_r']) * 0.92:.6f}"
    write_csv(paths.white_balance_csv, rows,
              ["quad_id", "wb_r", "wb_g", "wb_b"])


def test_report_aggregates_recompute_from_details(project, cfg):
    paths = ProjectPaths(project)
    report = load_json(paths.report_json)
    for bin_no, item in report["bin_summary"].items():
        gains = []
        for qid in item["quadrat_ids"]:
            row = next(r for r in read_csv(paths.params_csv) if r["quad_id"] == qid)
            gains.append([float(row[f"gain_{c}"]) for c in "rgb"])
        assert np.allclose(np.asarray(gains).mean(axis=0),
                           np.asarray(item["gain_mean"]), atol=1e-9)
    listed_pairs = {row["pair_id"] for row in read_csv(paths.seam_csv)}
    report_pairs = {s["pair_id"] for s in report["over_threshold_seams"]}
    assert report_pairs.issubset(listed_pairs)


def test_incremental_white_balance_matches_full_rebuild(project, cfg, tmp_path):
    work = tmp_path / "inc"
    full = tmp_path / "full"
    shutil.copytree(project, work)
    paths = ProjectPaths(work)
    valid = [f"Q{i:02d}" for i in range(cfg.quad_count - 1) if i != 5]
    before = {qid: np.load(paths.quad_cache_npy(qid)).tobytes() for qid in valid}

    _mutate_white_balance(work, "Q03")
    summary = run_pipeline(work, cfg)
    assert summary["directly_changed_quadrats"] == ["Q03"]
    assert set(summary["recomputed_seams"]) == {"Q02_Q03", "Q03_Q04"}
    for qid in valid:
        if qid not in summary["recomputed_quadrats"]:
            assert np.load(paths.quad_cache_npy(qid)).tobytes() == before[qid]

    shutil.copytree(work, full)
    run_pipeline(full, cfg, full_rebuild=True)
    full_paths = ProjectPaths(full)
    for qid in valid:
        assert np.array_equal(np.load(paths.quad_cache_npy(qid)),
                              np.load(full_paths.quad_cache_npy(qid)))
    for name in ("seam_list.json", "calibration_parameters.csv",
                 "transect_mosaic.png", "blend_weights.npz",
                 "transect_report.json"):
        assert filecmp.cmp(paths.output_dir / name,
                           full_paths.output_dir / name, shallow=False)


def test_bin_edge_change_only_rebuilds_affected_bins(project, cfg, tmp_path):
    work = tmp_path / "edge"
    full = tmp_path / "edge_full"
    shutil.copytree(project, work)
    paths = ProjectPaths(work)
    valid = [f"Q{i:02d}" for i in range(cfg.quad_count - 1) if i != 5]
    before = {qid: np.load(paths.quad_cache_npy(qid)).tobytes() for qid in valid}

    edges = load_json(paths.bin_edges_json)
    edges["depth_edges"] = [4.0, 10.0, 12.0]
    dump_json(paths.bin_edges_json, edges)
    summary = run_pipeline(work, cfg)
    assert set(summary["affected_bins"]) == {1, 2}
    assert set(summary["recomputed_quadrats"]) == {"Q01", "Q02", "Q03",
                                                   "Q04", "Q05", "Q06"}
    for qid in valid:
        if qid not in summary["recomputed_quadrats"]:
            assert np.load(paths.quad_cache_npy(qid)).tobytes() == before[qid]

    shutil.copytree(work, full)
    run_pipeline(full, cfg, full_rebuild=True)
    full_paths = ProjectPaths(full)
    for qid in valid:
        assert np.array_equal(np.load(paths.quad_cache_npy(qid)),
                              np.load(full_paths.quad_cache_npy(qid)))


def test_run_summary_records_recompute_reasons(project, cfg, tmp_path):
    work = tmp_path / "summary"
    shutil.copytree(project, work)
    _mutate_white_balance(work, "Q03")
    summary = run_pipeline(work, cfg)
    assert summary["recompute_reasons"]["Q03"]
    assert summary["validation_warnings"]

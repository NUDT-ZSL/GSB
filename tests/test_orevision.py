"""项目核心链路测试：固定种子确定性、E_INPUT 校验、校正/残差、事件一致性、GUI 冒烟。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from orevision.config import Config
from orevision.events import apply_event_to_table
from orevision.io_data import validate_and_load
from orevision.pipeline import run_dataset
from orevision.synth import generate_dataset


@pytest.fixture(scope="module")
def small_cfg() -> Config:
    cfg = Config.load()
    return cfg.with_overrides({
        "generator.width": 320,
        "generator.height": 240,
        "input.expected_width": 320,
        "input.expected_height": 240,
        "generator.cam_main_frames": 4,
        "generator.cam_side_frames": 2,
        "generator.particles_per_frame_min": 8,
        "generator.particles_per_frame_max": 11,
        "generator.ssaa": 1,
        "edge.edge_peak_strength_min": 0.0,
        "flat.grid_rows": 8,
        "flat.grid_cols": 10,
    })


def _file_tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


def test_generator_deterministic_same_seed(tmp_path: Path, small_cfg: Config) -> None:
    root_a = tmp_path / "ds_a"
    root_b = tmp_path / "ds_b"
    meta_a = generate_dataset(root_a, small_cfg, faulty=False)
    meta_b = generate_dataset(root_b, small_cfg, faulty=False)
    assert meta_a["seed"] == meta_b["seed"]
    files_a = _file_tree(root_a)
    files_b = _file_tree(root_b)
    assert set(files_a) == set(files_b)
    for name, bytes_a in files_a.items():
        assert bytes_a == files_b[name], f"非确定性产物: {name}"


def test_faulty_dataset_emits_all_input_error_kinds(tmp_path: Path, small_cfg: Config) -> None:
    root = tmp_path / "faulty"
    generate_dataset(root, small_cfg, faulty=True)
    frames, errors = validate_and_load(root, small_cfg, emit=lambda e: None)
    kinds = {e.kind for e in errors}
    assert {"missing_image", "size_mismatch", "frame_no_gap",
            "point_out_of_range"} <= kinds
    bad_point = [e for e in errors if e.kind == "point_out_of_range"][0]
    assert bad_point.point_id == "P_BAD"
    # 10 个清单帧：4 帧因输入问题跳过，其余 6 帧合法
    assert len(frames) == 6
    assert {f.frame_id for f in frames} == {
        "frame_0000", "frame_0001", "frame_0004", "frame_0007",
        "frame_0008", "frame_0009"}


def test_pipeline_small_clean_recovers_flatness_and_diameter(
        tmp_path: Path, small_cfg: Config) -> None:
    data = tmp_path / "sample"
    out = tmp_path / "out"
    generate_dataset(data, small_cfg, faulty=False)
    result = run_dataset(data, out, small_cfg)
    assert len(result.frames) == 6
    assert result.input_errors == []
    summary = result.summary
    assert summary["frames_processed"] == 6

    import csv
    region_rows = list(csv.DictReader(
        open(out / "reports" / "region_stats.csv", encoding="utf-8-sig")))
    final_dev = [abs(float(r["ratio_final"]) - 1.0)
                 for r in region_rows if r["region"] in ("TL", "TR", "BL", "BR")]
    assert max(final_dev) < 0.15

    bins = list(csv.DictReader(
        open(out / "reports" / "diameter_bias_by_size.csv", encoding="utf-8-sig")))
    assert bins, "应输出尺寸分档直径偏差"
    for row in bins:
        assert float(row["mean_abs_rel_bias"]) < 0.20

    frame_rows = list(csv.DictReader(
        open(out / "reports" / "frame_residual_stats.csv", encoding="utf-8-sig")))
    assert len(frame_rows) == 6
    for row in frame_rows:
        assert float(row["edge_final_rms"]) > 0
        assert Path(out / "mid" / f"{row['frame_id']}_mid.png").exists()
        assert Path(out / "final" / f"{row['frame_id']}_final.png").exists()
        assert Path(out / "gain" / f"{row['frame_id']}_gain.png").exists()
        assert Path(out / "gain_npy" / f"{row['frame_id']}_gain.npy").exists()


def test_event_local_vs_full_pixel_identical(tmp_path: Path, small_cfg: Config) -> None:
    from orevision.io_data import load_camera_table
    from orevision.events import _compare_arrays

    data = tmp_path / "sample"
    generate_dataset(data, small_cfg, faulty=False)
    table = load_camera_table(data)
    event = {"event_id": "test-event", "camera_id": "cam_main",
             "changes": {"cx_ratio": 0.63, "cy_ratio": 0.58, "p2": 0.25}}
    eff_table = apply_event_to_table(table, event)
    assert eff_table["cam_main"]["vignette_params"]["p2"] == 0.25

    local = run_dataset(data, tmp_path / "local", small_cfg, camera_table=eff_table,
                        scope_cameras=["cam_main"], keep_arrays=True, write_reports_flag=False)
    full = run_dataset(data, tmp_path / "full", small_cfg, camera_table=eff_table,
                       keep_arrays=True, write_reports_flag=False)
    full_by_id = {f.frame_id: f for f in full.frames}
    total_rows = 0
    for lf in local.frames:
        ff = full_by_id[lf.frame_id]
        rows = _compare_arrays(lf, ff)
        total_rows += len(rows)
        assert rows, "应逐数组比对"
        for row in rows:
            assert row["pixel_exact_equal"] is True
            assert row["max_abs_diff"] == 0.0
    assert total_rows >= len(local.frames) * 4


def test_acceptance_on_generated_default_dataset() -> None:
    """若工作区已生成默认数据并跑过批处理，验收报告必须 ACCEPTED。"""
    cfg = Config.load()
    sample_out = cfg.resolve_path("sample_out")
    if not (cfg.resolve_path("sample_data") / "dataset.json").exists():
        pytest.skip("默认数据集未生成")
    if not (sample_out / "reports" / "run_summary.json").exists():
        pytest.skip("默认批处理结果不存在")
    from orevision.acceptance import evaluate_acceptance
    report = evaluate_acceptance(cfg, run_event=False)
    failed = [c["name"] for c in report["checks"] if not c["passed"] and c["required"]]
    assert not failed, f"验收未通过: {failed}"


def test_gui_smoke() -> None:
    import tkinter as tk
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("无显示环境，跳过 GUI 冒烟")
    root.destroy()
    from orevision.gui import OreVisionGUI
    cfg = Config.load()
    if not (cfg.resolve_path("sample_out") / "reports" / "frame_residual_stats.csv").exists():
        pytest.skip("批处理结果不存在，跳过 GUI 构建")
    app = OreVisionGUI(cfg, dataset="sample", smoke=True)
    app.update_idletasks()
    app.update()
    app.after(100, app.destroy)
    app.mainloop()

"""固定种子生成器的成对产物、真值元数据与逐字节可复现测试（要求 7）。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from bee_bwe.gen import (
    DEFAULT_SEED,
    SCENES,
    dataset_file_bytes,
    generate_dataset,
    render_scene,
)
from bee_bwe.pcm import read_pcm_wav


def test_render_scene_deterministic() -> None:
    wb_a, nb_a, truth_a, gain_a = render_scene("swarm_pulse", DEFAULT_SEED, duration_s=2.0)
    wb_b, nb_b, truth_b, gain_b = render_scene("swarm_pulse", DEFAULT_SEED, duration_s=2.0)
    assert np.array_equal(wb_a, wb_b)
    assert np.array_equal(nb_a, nb_b)
    assert truth_a == truth_b
    assert gain_a == gain_b


def test_generate_dataset_byte_identical_rerun(tmp_path: Path) -> None:
    first = generate_dataset(tmp_path / "run1", seed=42, scenes=("stable_hum",), duration_s=1.0)
    second = generate_dataset(tmp_path / "run2", seed=42, scenes=("stable_hum",), duration_s=1.0)
    bytes_a = dataset_file_bytes(first.dataset_dir)
    bytes_b = dataset_file_bytes(second.dataset_dir)
    assert set(bytes_a) == set(bytes_b)
    for name in bytes_a:
        assert bytes_a[name] == bytes_b[name], f"重跑产物不一致: {name}"


def test_pair_lengths_and_truth(tmp_path: Path) -> None:
    dataset = generate_dataset(
        tmp_path / "ds", seed=DEFAULT_SEED, scenes=SCENES, duration_s=2.0
    )
    meta = json.loads(dataset.meta_path.read_text(encoding="utf-8"))
    assert len(meta["recordings"]) == 3
    for rec in meta["recordings"]:
        nb, header_nb = read_pcm_wav(dataset.dataset_dir / rec["nb_file"])
        wb, header_wb = read_pcm_wav(dataset.dataset_dir / rec["wb_reference_file"])
        assert header_nb.sample_rate == 8000
        assert header_nb.sample_width_bits == 16
        assert header_nb.channels == 1
        assert header_wb.sample_rate == 16000
        assert nb.shape[0] == 16000
        assert wb.shape[0] == 32000
        truth = json.loads((dataset.dataset_dir / rec["truth_file"]).read_text(encoding="utf-8"))
        assert truth["seed"] == DEFAULT_SEED
        assert "wing_pulse_intervals_s" in truth

    swarm_truth = json.loads(
        (dataset.dataset_dir / "truth" / "swarm_pulse.truth.json").read_text(encoding="utf-8")
    )
    assert len(swarm_truth["wing_pulse_intervals_s"]) >= 2
    assert all(ev["kind"] == "wing_pulse" for ev in swarm_truth["events"])
    stable_truth = json.loads(
        (dataset.dataset_dir / "truth" / "stable_hum.truth.json").read_text(encoding="utf-8")
    )
    assert stable_truth["wing_pulse_intervals_s"] == []


def test_manifest_references_exist(tmp_path: Path) -> None:
    dataset = generate_dataset(tmp_path / "ds", seed=7, scenes=SCENES, duration_s=1.0)
    manifest = json.loads(dataset.manifest_path.read_text(encoding="utf-8"))
    for rec in manifest["recordings"]:
        assert (dataset.dataset_dir / rec["source_path"]).exists()
        assert (dataset.dataset_dir / rec["reference_path"]).exists()
        assert (dataset.dataset_dir / rec["truth_metadata"]).exists()
    assert manifest["frame_config"]["frequency_scale_hz"] == 10

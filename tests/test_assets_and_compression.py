from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from imaging_federation.assets import load_task_assets
from imaging_federation.compression import compress_round
from imaging_federation.errors import ShardValidationError


ROOT = Path(__file__).resolve().parents[1]
MODEL_SPEC = ROOT / "assets" / "model_spec.json"
MANIFEST = ROOT / "assets" / "gradients_manifest.json"
DATASET = ROOT / "assets" / "dataset.npz"


def _copy_assets(tmp_path: Path) -> tuple[Path, Path]:
    shutil.copy(MODEL_SPEC, tmp_path / "model_spec.json")
    shutil.copy(DATASET, tmp_path / "dataset.npz")
    shutil.copy(MANIFEST, tmp_path / "gradients_manifest.json")
    with MANIFEST.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    for round_spec in manifest["rounds"]:
        shutil.copy(ROOT / "assets" / round_spec["file"], tmp_path / round_spec["file"])
    manifest_path = tmp_path / "gradients_manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path, tmp_path / "dataset.npz"


def _manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_manifest(path: Path, manifest: dict) -> None:
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_missing_shard_reports_parameter_and_nodes(tmp_path: Path) -> None:
    manifest_path, dataset_path = _copy_assets(tmp_path)
    manifest = _manifest(manifest_path)
    target_round = manifest["rounds"][0]
    removed = target_round["shards"].pop(1)
    _write_manifest(manifest_path, manifest)

    with pytest.raises(ShardValidationError) as error:
        load_task_assets(
            MODEL_SPEC,
            manifest_path,
            dataset_path,
            rounds=1,
        )
    rendered = json.dumps(error.value.to_dict(), ensure_ascii=False)
    assert "encoder1.weight" in rendered
    assert removed["node_id"] in rendered


def test_overlap_reports_both_node_ids(tmp_path: Path) -> None:
    manifest_path, dataset_path = _copy_assets(tmp_path)
    manifest = _manifest(manifest_path)
    shards = manifest["rounds"][0]["shards"]
    shards[1]["start"] = shards[0]["end"] - 2
    _write_manifest(manifest_path, manifest)

    with pytest.raises(ShardValidationError) as error:
        load_task_assets(
            MODEL_SPEC,
            manifest_path,
            dataset_path,
            rounds=1,
        )
    rendered = json.dumps(error.value.to_dict(), ensure_ascii=False)
    assert "encoder1.weight" in rendered
    assert shards[0]["node_id"] in rendered
    assert shards[1]["node_id"] in rendered


def test_declared_shape_mismatch_reports_parameter_and_node(tmp_path: Path) -> None:
    manifest_path, dataset_path = _copy_assets(tmp_path)
    manifest = _manifest(manifest_path)
    shard = manifest["rounds"][0]["shards"][0]
    shard["shape"] = [1, 1, 1]
    _write_manifest(manifest_path, manifest)

    with pytest.raises(ShardValidationError) as error:
        load_task_assets(
            MODEL_SPEC,
            manifest_path,
            dataset_path,
            rounds=1,
        )
    rendered = json.dumps(error.value.to_dict(), ensure_ascii=False)
    assert shard["parameter"] in rendered
    assert shard["node_id"] in rendered
    assert "shape" in rendered


def test_block_accounting_and_decompression_can_be_recomputed() -> None:
    assets = load_task_assets(MODEL_SPEC, MANIFEST, DATASET, rounds=1)
    gradient_round = assets.rounds[0]
    bitwidth = 4
    sparsity = 0.5
    compressed = compress_round(
        gradient_round.gradients,
        gradient_round.segments,
        bitwidth=bitwidth,
        sparsity_rate=sparsity,
        block_size=16,
        float_bytes=assets.float_bytes,
        include_block_values=True,
    )
    report = compressed.report
    levels = (1 << (bitwidth - 1)) - 1

    total_bytes = 0
    total_bits = 0
    total_retained = 0
    total_zeroed = 0
    for parameter, parameter_report in report["parameters"].items():
        parameter_bytes = 0
        parameter_bits = 0
        for block in parameter_report["blocks"]:
            values = block["values"]
            original = np.asarray(values["original"], dtype=np.float64)
            reconstructed = np.asarray(values["decompressed"], dtype=np.float64)
            codes = np.asarray(values["quantized_codes"], dtype=np.int64)
            mask = np.asarray(values["keep_mask"], dtype=bool)

            assert block["sparsification"]["retained_elements"] == int(mask.sum())
            assert block["sparsification"]["zeroed_elements"] == int((~mask).sum())
            kept_max = float(np.max(np.abs(original[mask]))) if mask.any() else 0.0
            expected_step = kept_max / levels if kept_max > 0.0 else 0.0
            assert block["quantization"]["step"] == pytest.approx(expected_step)
            if mask.any() and expected_step > 0.0:
                expected_codes = np.clip(
                    np.rint(original[mask] / expected_step), -levels, levels
                ).astype(np.int64)
                np.testing.assert_array_equal(codes[mask], expected_codes)
            expected_reconstructed = codes.astype(np.float64) * expected_step
            np.testing.assert_allclose(reconstructed, expected_reconstructed)

            node_bytes = sum(
                int(contribution["transmitted_bytes"])
                for contribution in block["node_contributions"]
            )
            assert node_bytes == block["transmitted_bytes"]
            assert block["transmitted_bits"] == int(mask.sum()) * bitwidth
            assert block["error"]["mse"] == pytest.approx(
                float(np.mean((reconstructed - original) ** 2))
            )
            assert block["error"]["max_abs_error"] == pytest.approx(
                float(np.max(np.abs(reconstructed - original)))
            )
            parameter_bytes += node_bytes
            parameter_bits += block["transmitted_bits"]
            total_zeroed += block["sparsification"]["zeroed_elements"]
            total_retained += block["sparsification"]["retained_elements"]

        assert parameter_bytes == parameter_report["transmitted_bytes"]
        assert parameter_bits == parameter_report["transmitted_bits"]
        total_bytes += parameter_bytes
        total_bits += parameter_bits

    totals = report["totals"]
    assert totals["transmitted_bytes"] == total_bytes
    assert totals["transmitted_bits"] == total_bits
    assert totals["retained_elements"] == total_retained
    assert totals["zeroed_elements"] == total_zeroed
    assert totals["compression_ratio"] == pytest.approx(
        totals["uncompressed_bytes"] / totals["transmitted_bytes"]
    )
    parameter_bytes = sum(
        item["transmitted_bytes"] for item in report["parameters"].values()
    )
    node_bytes = 0
    for node_account in report["node_accounts"].values():
        node_bytes += node_account["totals"]["transmitted_bytes"]
        assert node_account["totals"]["transmitted_bytes"] == sum(
            account["transmitted_bytes"]
            for account in node_account["parameters"].values()
        )
    assert node_bytes == parameter_bytes


def test_compressed_gradient_shapes_match_original() -> None:
    assets = load_task_assets(MODEL_SPEC, MANIFEST, DATASET, rounds=1)
    compressed = compress_round(
        assets.rounds[0].gradients,
        assets.rounds[0].segments,
        bitwidth=2,
        sparsity_rate=0.9,
        block_size=16,
        float_bytes=4,
        include_block_values=False,
    )
    for name, gradient in assets.rounds[0].gradients.items():
        assert compressed.dequantized_gradients[name].shape == gradient.shape
        assert np.all(np.isfinite(compressed.dequantized_gradients[name]))


def test_sparse_all_zero_block_transmits_no_values() -> None:
    assets = load_task_assets(MODEL_SPEC, MANIFEST, DATASET, rounds=1)
    gradient_round = assets.rounds[0]
    zeros = {
        name: np.zeros_like(value)
        for name, value in gradient_round.gradients.items()
    }
    compressed = compress_round(
        zeros,
        gradient_round.segments,
        bitwidth=4,
        sparsity_rate=0.5,
        block_size=16,
        float_bytes=4,
        include_block_values=False,
    )
    assert compressed.report["totals"]["retained_elements"] == 0
    assert compressed.report["totals"]["transmitted_bytes"] == 0
    assert compressed.report["totals"]["compression_ratio"] is None
    for gradient in compressed.dequantized_gradients.values():
        assert np.count_nonzero(gradient) == 0

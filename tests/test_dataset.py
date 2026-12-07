from __future__ import annotations

from pathlib import Path

from plankton_compression.config import DatasetConfig
from plankton_compression.dataset import (
    generate_dataset,
    load_image_array,
    read_png_label,
)


def test_dataset_is_byte_identical_for_same_seed_and_parameters(tmp_path: Path) -> None:
    config = DatasetConfig(
        seed=1234, num_classes=3, train_per_class=5, val_per_class=4, image_size=32
    )
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first = generate_dataset(config, first_root, force=True)
    second = generate_dataset(config, second_root, force=True)

    first_files = sorted(
        path.relative_to(first_root) for path in first_root.rglob("*") if path.is_file()
    )
    second_files = sorted(
        path.relative_to(second_root) for path in second_root.rglob("*") if path.is_file()
    )
    assert first_files == second_files
    for relative in first_files:
        assert (first_root / relative).read_bytes() == (second_root / relative).read_bytes()

    assert first["train"]["dataset_id"] == second["train"]["dataset_id"]
    assert first["val"]["dataset_id"] == second["val"]["dataset_id"]
    assert first["val"]["manifest_sha256"] == second["val"]["manifest_sha256"]
    assert first["val"]["num_samples"] == 12


def test_png_embeds_true_label_and_expected_image_size(tmp_path: Path) -> None:
    config = DatasetConfig(
        seed=99, num_classes=3, train_per_class=2, val_per_class=2, image_size=32
    )
    manifest = generate_dataset(config, tmp_path, force=True)["val"]
    sample = manifest["samples"][0]
    path = tmp_path / "val" / sample["path"]
    label = read_png_label(path)
    assert label["plankton_class_id"] == str(sample["class_id"])
    assert label["plankton_class_name"] == sample["class_name"]
    assert label["plankton_sample_id"] == sample["sample_id"]
    assert load_image_array(path).shape == (config.image_size, config.image_size)

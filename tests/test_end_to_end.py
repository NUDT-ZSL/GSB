from __future__ import annotations

from sft_conflict.manifest import verify_data_hashes
from sft_conflict.recompute import recompute_manifest


def test_manifest_recompute_conflict_and_weights(trainer_factory):
    trainer = trainer_factory(uniform=False)
    results = trainer.fit(validation_every=4)
    manifest = {
        "manifest_version": 1,
        "train_config": trainer.config.to_dict(),
        "results": results,
    }
    report = recompute_manifest(manifest)
    assert report["verified"] is True
    assert report["failures"] == []
    assert len(report["rounds"]) == 4


def test_manifest_records_freeze_status(trainer_factory):
    trainer = trainer_factory()
    results = trainer.fit(validation_every=4)
    assert trainer.config.freeze_base is True
    assert all(
        not param.requires_grad for param in trainer.model.base_parameters()
    )
    assert all(param.requires_grad for param in trainer.model.head_parameters())
    assert results["round_logs"]


def test_data_hash_verification(dataset_files, tmp_path):
    train, validation = dataset_files
    manifest = {
        "data_files": {
            "train": {"path": str(train), "sha256": "deadbeef"},
            "validation": {"path": str(validation), "sha256": "00"},
        }
    }
    from sft_conflict.errors import ManifestError

    import pytest

    with pytest.raises(ManifestError):
        verify_data_hashes(manifest)

from __future__ import annotations

from sft_conflict.manifest import file_sha256
from sft_conflict.replay import replay_manifest


def test_replay_reproduces_full_trajectory(trainer_factory, dataset_files):
    train, validation = dataset_files
    trainer = trainer_factory(uniform=False)
    results = trainer.fit(validation_every=4)
    manifest = {
        "manifest_version": 1,
        "seed": trainer.config.seed,
        "freeze_base": True,
        "trainable_parameters": trainer.model.trainable_parameter_names(),
        "model_config": {
            "hidden_size": 32,
            "bottleneck": 16,
            "max_length": 32,
            "dropout": 0.0,
        },
        "train_config": trainer.config.to_dict(),
        "data_files": {
            "train": {"path": str(train), "sha256": file_sha256(train)},
            "validation": {"path": str(validation), "sha256": file_sha256(validation)},
        },
        "results": results,
    }
    report = replay_manifest(manifest)
    assert report["replayed"] is True
    assert report["failures"] == []
    assert len(report["rounds"]) == 4

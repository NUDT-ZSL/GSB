from __future__ import annotations

import json

import pytest

from ecological_lm.batches import build_training_schedule
from ecological_lm.data_gen import generate_bundle
from ecological_lm.deterministic import configure_determinism
from ecological_lm.model import create_initial_snapshot
from ecological_lm.tokenizer import DomainTokenizer


@pytest.fixture(scope="session")
def experiment(tmp_path_factory: pytest.TempPathFactory) -> dict:
    root = tmp_path_factory.mktemp("ecological-lm")
    data_dir = root / "data"
    artifact_dir = root / "artifacts"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    seed = 424242
    configure_determinism(seed)
    summary = generate_bundle(
        data_dir,
        seed=seed,
        records_per_type=12,
        validation_per_type=4,
    )
    model_config = json.loads((data_dir / "configs" / "model_config.json").read_text())
    initial = create_initial_snapshot(model_config, data_dir / "snapshots", seed)
    tokenizer = DomainTokenizer.load(
        data_dir / "configs" / "tokenizer_vocab.json",
        model_config["architecture"]["max_seq_len"],
    )
    schedule = build_training_schedule(data_dir, artifact_dir, tokenizer, seed)
    return {
        "root": root,
        "data_dir": data_dir,
        "artifact_dir": artifact_dir,
        "seed": seed,
        "summary": summary,
        "initial": initial,
        "model_config": model_config,
        "tokenizer": tokenizer,
        "schedule": schedule,
    }

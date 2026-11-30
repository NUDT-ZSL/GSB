from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sft_conflict.model import SmallInstructionModel
from sft_conflict.schemas import load_dataset
from sft_conflict.synthdata import LABEL_TO_ID, generate_dataset, generate_validation, write_jsonl
from sft_conflict.tokenizer import CharTokenizer
from sft_conflict.trainer import TrainConfig, Trainer
from sft_conflict.synthdata import TASKS


@pytest.fixture(scope="session")
def dataset_files(tmp_path_factory):
    base = tmp_path_factory.mktemp("data")
    train = base / "train.jsonl"
    validation = base / "val.jsonl"
    write_jsonl(generate_dataset(seed=2026, per_difficulty=9), train)
    write_jsonl(generate_validation(seed=2026, per_task=9), validation)
    return train, validation


@pytest.fixture()
def trainer_factory(dataset_files):
    train, validation = dataset_files
    strata, _ = load_dataset(train)
    val_strata, _ = load_dataset(validation)
    texts = [
        sample.text()
        for stratum in strata.values()
        for sample in stratum.samples
    ] + [
        sample.output_text
        for stratum in strata.values()
        for sample in stratum.samples
    ]

    def _make(uniform: bool = False, **overrides):
        tokenizer = CharTokenizer.build(texts)
        model = SmallInstructionModel(
            vocab_size=tokenizer.vocab_size,
            hidden_size=32,
            bottleneck=16,
            max_length=32,
            num_classes=len(LABEL_TO_ID),
        )
        model.set_freeze(True)
        config = TrainConfig(
            rounds=4,
            batch_size=6,
            learning_rate=0.05,
            seed=2026,
            freeze_base=True,
            uniform=uniform,
            conflict_threshold=0.565,
            patience=2,
            warmstart_rounds=2,
            warmstart_learning_rate=0.1,
            anchor_weight=0.5,
            **overrides,
        )
        return Trainer(model, tokenizer, strata, val_strata, config, list(TASKS))

    return _make

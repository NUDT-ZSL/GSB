from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from haptic_train.audit import audit_result
from haptic_train.compare import compare_training_result
from haptic_train.errors import SampleFormatError
from haptic_train.generate import PADDING_INDEX, edge_rows, write_initial_checkpoint, write_samples
from haptic_train.kernel import run_training
from haptic_train.parameters import load_parameter_bundle
from haptic_train.reference import build_reference
from haptic_train.schedule import TrainConfig
from haptic_train.schema import parse_samples


def write_edge_dataset(directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    samples = directory / "samples.tsv"
    init = directory / "initial_parameters.pt"
    write_samples(edge_rows(), samples)
    write_initial_checkpoint(init, seed=77)
    build_reference(directory, init_path=init)
    return samples, init


def test_parser_reports_exact_line_and_reason(tmp_path: Path) -> None:
    cases = {
        "field_count": "0\t1\t0\t1\t0\t1\n",
        "declared_length": "0\t2\t1\t1,0\t0\t100\t1.0\n",
        "mask_length": "0\t2\t1,2\t1\t0\t100\t1.0\n",
        "tail_mask": "0\t2\t1,2\t1,1\t1\t100\t1.0\n",
        "padding_too_large": "0\t2\t1,2\t1,0\t3\t100\t1.0\n",
        "bad_weight": "0\t1\t1\t1\t0\t100\tnan\n",
    }
    for name, content in cases.items():
        path = tmp_path / f"{name}.tsv"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(SampleFormatError) as excinfo:
            parse_samples(path)
        assert excinfo.value.line_number >= 1
        assert "样本格式错误" in str(excinfo.value)

    out_of_range = tmp_path / "range.tsv"
    out_of_range.write_text("0\t1\t256\t1\t0\t1\t1.0\n", encoding="utf-8")
    with pytest.raises(SampleFormatError, match="超出嵌入表范围"):
        parse_samples(out_of_range, vocab_size=256, num_classes=8)

    bad_label = tmp_path / "label.tsv"
    bad_label.write_text("9\t1\t1\t1\t0\t1\t1.0\n", encoding="utf-8")
    with pytest.raises(SampleFormatError, match="标记类别 9 超出"):
        parse_samples(bad_label, vocab_size=256, num_classes=8)


def test_edge_dataset_matches_reference_and_is_order_invariant(tmp_path: Path) -> None:
    dataset = tmp_path / "edge"
    samples, init = write_edge_dataset(dataset)
    bundle = load_parameter_bundle(init)
    records = parse_samples(samples, vocab_size=bundle.vocab_size, num_classes=bundle.num_classes)
    reference_dir = dataset / "reference"

    configs = [
        TrainConfig(microbatch_size=4, accumulation_window_records=16, order="shuffle", seed=101),
        TrainConfig(microbatch_size=1, accumulation_window_records=1, order="source", seed=1),
        TrainConfig(microbatch_size=8, accumulation_window_records=32, order="reverse", seed=9),
    ]
    results = []
    for config in configs:
        result = run_training(records, bundle, config)
        comparison = compare_training_result(result, reference_dir)
        assert comparison["passed"], json.dumps(comparison, ensure_ascii=False, indent=2)
        checks = audit_result(records, bundle, result)
        assert checks["passed"], checks["violations"]
        assert checks["valid_contact_weight_relative_error"] <= 1e-6
        assert checks["tail_padding_gradient_contribution_all_zero"]
        assert checks["attribution_matches_own_record_and_mask"]
        assert checks["every_record_has_one_window"]
        assert checks["window_partition_covers_all_records"]
        results.append(result)

    first_hashes = results[0].tensor_hashes
    for result in results[1:]:
        assert result.tensor_hashes == first_hashes

    padding_gradient = results[0].gradients["embedding.weight"][PADDING_INDEX]
    assert np.all(padding_gradient == 0.0)
    reference = np.load(reference_dir / "reference_outputs.npz")
    assert np.all(reference["grad_embedding_weight"][PADDING_INDEX] == 0.0)

    dispositions = {row["disposition"] for row in results[0].accounting_rows}
    assert "EMPTY_SEQUENCE_CLASSIFIER_ONLY" in dispositions
    assert "WHOLE_PADDING_CLASSIFIER_ONLY" in dispositions
    assert "ACTIVE_EMBEDDING_AND_CLASSIFIER" in dispositions

    zero_valid_rows = [row for row in results[0].accounting_rows if row["mask_valid_count"] == 0]
    assert len(zero_valid_rows) >= 5
    assert all(row["disposition_reason"] for row in zero_valid_rows)


def test_repeated_index_merge_is_canonical_and_complete(tmp_path: Path) -> None:
    rows = [
        {
            "label": 0,
            "length": 4,
            "indices": [7, 7, 1, 7],
            "mask": [1, 1, 1, 1],
            "tail_padding": 0,
            "order_number": 1,
            "weight": 1.0,
        },
        {
            "label": 0,
            "length": 3,
            "indices": [7, 2, 7],
            "mask": [1, 1, 1],
            "tail_padding": 0,
            "order_number": 1,
            "weight": 2.0,
        },
        {
            "label": 1,
            "length": 2,
            "indices": [1, 7],
            "mask": [1, 1],
            "tail_padding": 0,
            "order_number": 2,
            "weight": 0.5,
        },
    ]
    samples = tmp_path / "repeats.tsv"
    init = tmp_path / "init.pt"
    write_samples(rows, samples)
    write_initial_checkpoint(init, seed=11)
    bundle = load_parameter_bundle(init)
    records = parse_samples(samples, vocab_size=bundle.vocab_size, num_classes=bundle.num_classes)

    source = run_training(records, bundle, TrainConfig(1, 1, "source", 1))
    shuffled = run_training(records, bundle, TrainConfig(1, 1, "shuffle", 999))
    assert source.tensor_hashes == shuffled.tensor_hashes
    assert np.array_equal(
        source.gradients["embedding.weight"],
        shuffled.gradients["embedding.weight"],
    )

    attribution_pairs = source.pair_index[source.pair_record >= 0]
    assert 7 in set(attribution_pairs.tolist())
    assert int(source.pair_count[source.pair_index == 7].sum()) == 6

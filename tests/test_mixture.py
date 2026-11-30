import numpy as np
import pytest

from domain_mixture.errors import ErrorCode, MixtureError
from domain_mixture.inventory import build_distribution_report, validate_inventory
from domain_mixture.mixture import build_curriculum, solve_source_weights
from domain_mixture.pipeline import run_full_pipeline, verify_outputs
from domain_mixture.sampling import empirical_source_frequency
from domain_mixture.synthesis import build_inventory, build_targets, generate_synthetic_corpus
from domain_mixture.training import build_training_data, run_training


@pytest.fixture(scope="module")
def corpus():
    return generate_synthetic_corpus(seed=20261201)


@pytest.fixture(scope="module")
def inventory(corpus):
    return build_inventory(corpus)


@pytest.fixture(scope="module")
def targets(corpus):
    return build_targets(corpus)


def test_validation_error_codes(inventory):
    import copy

    missing_domain = copy.deepcopy(inventory)
    missing_domain["sources"][0].pop("domain")
    with pytest.raises(MixtureError) as exc:
        validate_inventory(missing_domain)
    assert exc.value.code == ErrorCode.DOMAIN_MISSING

    zero_token = copy.deepcopy(inventory)
    zero_token["sources"][0]["token_count"] = 0
    with pytest.raises(MixtureError) as exc:
        validate_inventory(zero_token)
    assert exc.value.code == ErrorCode.ZERO_TOKEN_SOURCE

    bad_target = {"terminology": 0.5, "technical": 0.5, "general": 0.5}
    with pytest.raises(MixtureError) as exc:
        validate_inventory(inventory, bad_target)
    assert exc.value.code == ErrorCode.TARGET_NOT_NORMALIZED


def test_distribution_report_directions(inventory, targets):
    report = build_distribution_report(inventory, targets["adjusted"])
    rows = {row["domain"]: row for row in report["domain_report"]}
    assert rows["general"]["direction"] == "downsample"
    assert rows["terminology"]["direction"] == "upsample"
    assert sum(row["actual_share"] for row in report["domain_report"]) == pytest.approx(1.0)


def test_weights_normalized_and_frequency(inventory, targets):
    solution = solve_source_weights(inventory, targets["adjusted"], 9600)
    weights = np.array([row["sampling_weight"] for row in solution["source_weights"]])
    assert weights.sum() == pytest.approx(1.0)
    assert all(row["weight_cap"] >= 0 for row in solution["source_weights"])
    check = empirical_source_frequency(
        [row["source_id"] for row in solution["source_weights"]],
        weights,
        20000,
        seed=123,
    )
    assert check["max_abs_error"] < 0.02


def test_cap_binding_on_constrained_source():
    inventory = {
        "sources": [
            {"source_id": "tiny", "domain": "a", "doc_count": 1, "token_count": 100},
            {"source_id": "big", "domain": "b", "doc_count": 10, "token_count": 9900},
        ]
    }
    target = {"a": 0.8, "b": 0.2}
    solution = solve_source_weights(inventory, target, 10000, max_epochs=2.0)
    assert solution["any_cap_binding"] is True
    assert "tiny" in solution["binding_sources"]
    weights = sum(row["sampling_weight"] for row in solution["source_weights"])
    assert weights == pytest.approx(1.0)
    realized_a = solution["realized_domain_share"]["a"]
    assert realized_a < target["a"]


def test_curriculum_cumulative_steps(inventory, targets):
    curriculum = build_curriculum(
        inventory, targets["baseline"], targets["adjusted"], 3, 300
    )
    assert curriculum["cumulative_steps"] == [100, 200, 300]
    for stage in curriculum["stages"]:
        total = sum(row["sampling_weight"] for row in stage["source_weights"])
        assert total == pytest.approx(1.0)
    first = curriculum["stages"][0]["domain_target"]
    last = curriculum["stages"][-1]["domain_target"]
    assert first["general"] > last["general"]
    assert last["terminology"] > first["terminology"]


def test_training_reproducible(corpus, inventory, targets):
    curriculum = build_curriculum(
        inventory, targets["baseline"], targets["adjusted"], 2, 80
    )
    first = run_training(corpus, curriculum, seed=42)
    second = run_training(corpus, curriculum, seed=42)
    assert first["param_checksum"] == second["param_checksum"]
    assert len(first["stage_evidence"]) == 2
    for record in first["stage_evidence"]:
        for domain, metrics in record["validation"].items():
            assert metrics["val_loss"] is not None


def test_validation_docs_excluded_from_training(corpus):
    data = build_training_data(corpus)
    train_doc_ids = {
        doc["doc_id"]
        for source in corpus["sources"]
        for doc in source["docs"]
        if doc["split"] == "train"
    }
    val_doc_ids = {
        doc["doc_id"]
        for source in corpus["sources"]
        for doc in source["docs"]
        if doc["split"] == "val"
    }
    assert train_doc_ids and val_doc_ids
    assert train_doc_ids.isdisjoint(val_doc_ids)

    # 词表仅由 train 文档 token 构成。
    expected_vocab = {
        token
        for source in corpus["sources"]
        for doc in source["docs"]
        if doc["split"] == "train"
        for token in doc["tokens"]
    }
    assert set(data["vocab"]) == expected_vocab

    # 训练样本只来自 train 文档；验证样本按领域独立留存且非空。
    assert all(data["source_examples"][s["source_id"]] for s in corpus["sources"])
    assert all(examples for examples in data["val_examples_by_domain"].values())

    # 所有训练样本的 token id 都落在训练词表范围内。
    vocab_size = len(data["vocab"])
    for examples in data["source_examples"].values():
        for context, target in examples:
            assert all(0 <= index < vocab_size for index in context)
            assert 0 <= target < vocab_size


def test_full_pipeline_and_verify(tmp_path):
    output_dir = tmp_path / "run"
    run_full_pipeline(output_dir, seed=20261201, stages=2, total_steps=80)
    result = verify_outputs(output_dir)
    assert result["all_reproducible"] is True
